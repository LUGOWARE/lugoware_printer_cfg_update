"""Cooperative cancellation for the audited LUGOWARE M5P toolchange macros."""
import logging
from functools import wraps
import gc
import inspect
import math
import re
import copy


class MeshCancelled(Exception):
    pass


class FastCancel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.reactor = self.printer.get_reactor()
        self.requested = False
        self.cleaning = False
        self.critical = False
        self.phase = 'normal'
        self.slot = -1
        self.message = ''
        self.mesh_active = False
        self.homing_active = False
        self.homing_motion = False
        self.prime_skipped = False
        self.inline_prime_skip = False
        self.command_depth = 0
        self.dock_abort = False
        self.printer.lookup_object('webhooks').register_endpoint('fast_cancel/request', self.request)
        self.gcode.register_command('FAST_CANCEL_PHASE', self.checkpoint)
        self.gcode.register_command('FAST_CANCEL_WAIT', self.dwell)
        self.gcode.register_command('FAST_CANCEL_WAIT_DETACH', self.wait_for_detachment)
        self.gcode.register_command('FAST_CANCEL', self.cmd_cancel)
        self.gcode.register_command('LUGO_RESET_TOOL_STATE', self.reset_tool_state)
        self.gcode.register_command('FAST_CANCEL_HOME', self.home_checkpoint)
        self.gcode.register_command('FAST_CANCEL_PRIME', self.inline_prime)
        self.gcode.register_command('FAST_CANCEL_DOCK_FAILURE', self.dock_failure)
        self.gcode.register_command('LUGO_EXIT_TRACE', self.exit_trace)
        self.gcode.register_command('FAST_CANCEL_SAVE_PRINT_OFFSET', self.save_print_offset)
        self.printer.register_event_handler('klippy:ready', self.connect)
        self.printer.register_event_handler('klippy:shutdown', self.shutdown)

    def shutdown(self):
        # Emergency shutdown wins over graceful cancellation. Never schedule
        # recovery travel or leave the command filter blocking a restart.
        self.requested = False
        self.critical = False
        self.inline_prime_skip = False
        if getattr(self, 'prime_window', None):
            self.prime_window.finish(self.reactor.monotonic())
        self.phase = 'shutdown'
        self.message = 'Emergency shutdown; graceful cancellation abandoned'

    def connect(self):
        self.sd = self.printer.lookup_object('virtual_sdcard')
        self.heaters = self.printer.lookup_object('heaters')
        self.process = self.gcode._process_commands
        self.gcode._process_commands = self.process_commands
        self.old_wait = self.heaters._wait_for_temperature
        self.heaters._wait_for_temperature = self.wait_heater
        self.wait_command = self.gcode.register_command('TEMPERATURE_WAIT', None)
        self.gcode.register_command('TEMPERATURE_WAIT', self.wait_temperature)
        self.dwell_command = self.gcode.ready_gcode_handlers['G4']
        logging.info('Fast cancel: G4 left unchanged (%s); docking uses FAST_CANCEL_WAIT', self.dwell_command)
        self.connect_mesh()
        self.prime_pose = None
        self.motion_handlers = {}
        self.exit_veto = False
        if not hasattr(self, 'dock_recovery'):
            self.resume_sd = self.sd.do_resume
            self.sd.do_resume = self.checked_sd_resume
        for name in ('PREPARE_ACTION', 'PREPARE_RECOVER', 'CHANGE_TOOL', 'PAUSE', 'RESUME', 'BASE_RESUME', 'G28',
                     'PARK_0', 'PARK_1', 'PARK_2', 'PARK_3'):
            if name in self.gcode.ready_gcode_handlers:
                self.motion_handlers[name] = self.gcode.register_command(name, None)
                self.gcode.register_command(name, lambda cmd, n=name: self.motion_command(n, cmd))
        override = self.printer.lookup_object('homing_override', None)
        if override is not None:
            self.original_home = override.prev_G28
            override.prev_G28 = self.home_motion
            self.original_probe = self.gcode.register_command('PROBE', None)
            self.gcode.register_command('PROBE', self.home_probe)

    def checked_sd_resume(self):
        if self.exit_veto:
            raise self.gcode.error('Dock exit position could not be verified. Check the tool and carriage.')
        return self.resume_sd()

    def _pose(self):
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        if set('xyz') - set(head['homed_axes']):
            return None
        return tuple(head['position'][:3]) + tuple(move['gcode_position'][:3]) + tuple(move['homing_origin'][:3])

    def _check_prime(self, cmd, slot):
        pose = self._pose()
        if pose is None or self.prime_pose != (slot, pose):
            raise cmd.error('Dock exit position could not be verified. Check the tool and carriage.')

    def _normal_park_path(self, slot, now, lo, hi, x):
        rack = self.printer.lookup_object('lugo_motion')
        cfg = self.printer.lookup_object('configfile').get_status(now)['config']
        name = 'gcode_macro PARK_%d' % slot
        for key in (name, 'gcode_macro PREPARE_ACTION'):
            if cfg[key]['gcode'] != rack.manual_routes[key]:
                return False
        home = cfg['gcode_macro HOME_CHECK']['gcode'].split()
        if home != ('{% if "z" not in printer.toolhead.homed_axes %} G28 '
                    '{% elif "x" not in printer.toolhead.homed_axes or "y" not in '
                    'printer.toolhead.homed_axes %} G28 X Y {% endif %}').split():
            return False
        lines = [line.strip() for line in rack.manual_routes[name].splitlines() if line.strip()]
        start = lines.index('{% else %}') + 1
        if (lines[0] == 'TOOLHEAD_PARK_OFF') != rack.auxiliary or lines[start:start+5] != [
                'RESPOND MSG="PARKING T%d."' % (slot + 1), 'HOME_CHECK',
                '{% if "x" not in printer.toolhead.homed_axes or "y" not in printer.toolhead.homed_axes or "z" not in printer.toolhead.homed_axes %}',
                'G1 Z20 F1000', '{% endif %}']:
            return False
        path = lines[start+5:]
        if path[8:] != ['{% endif %}', 'M204 S{old_accel}']:
            return False
        xs = []
        for axes, line in zip(('XY','XY','X','X','Y','X','X','XY'), path):
            fields = line.split()
            if (fields[0] != 'G1' or ''.join(v[0] for v in fields[1:]) != axes+'F'
                    or not re.fullmatch(r'F[1-9][0-9]*', fields[-1])):
                return False
            for field in fields[1:-1]:
                idx = 'XY'.index(field[0])
                value = float(field[1:])
                if not lo[idx] <= value <= hi[idx]:
                    return False
                if not idx:
                    xs.append(value)
        return (x < xs[0] < xs[1] < xs[2] < xs[3] and xs[3] > xs[4] > xs[5] > xs[6])

    def _manual_park_snapshot(self, slot, inside):
        now = self.reactor.monotonic()
        obj = self.printer.lookup_object
        def status(key):
            return obj(key).get_status(now)
        prep, tool = status('gcode_macro PREPARE_STATE'), status('gcode_macro TOOL_STATE')
        if (self.printer.is_shutdown() or self.requested or self.cleaning or self.critical
                or self.homing_active or self.mesh_active or self.exit_veto or self.dock_abort
                or self.sd.current_file is not None or self.sd.is_active()
                or status('pause_resume')['is_paused'] or status('extruder')['target']
                or status('print_stats')['state'] not in ('standby','complete','cancelled')
                or status('idle_timeout')['state'] not in ('Ready','Idle')
                or prep['busy'] != int(inside) or prep['error'] or prep['motor_released']
                or prep['prime_tool'] != slot or tool['active_tool'] != slot or tool['changing']
                or tool['is_parked'] or tool['idle_paused']):
            return None
        sensor = status('filament_switch_sensor toolhead_sensor')
        if sensor['filament_detected'] is not True or sensor.get('diagnostic_only'):
            return None
        if obj('lugo_motion').auxiliary:
            hold = self.toolhead_adapter.drop_hold
            if (sensor['state'] != 'connected' or sensor['sensor_connected'] is not True
                    or status('heater_generic Toolhead')['target'] or hold.locked()
                    or self.dock_recovery.record is not None or self.dock_recovery.recovering):
                return None
        end, estimated, empty = obj('toolhead').check_busy(now)
        if not empty or not end <= estimated or not all(map(math.isfinite,(end,estimated))):
            return None
        head, move = status('toolhead'), status('gcode_move')
        pos, logical, code, origin, lo, hi = [tuple(v[:3]) for v in (
            head['position'], move['position'], move['gcode_position'], move['homing_origin'],
            head['axis_minimum'], head['axis_maximum'])]
        if (not set('xyz').issubset(head['homed_axes']) or not self.prime_pose
                or self.prime_pose[0] != slot or not self.prime_pose[1]
                or self.prime_pose[1][6:] != origin or origin != (0,0,0)
                or logical != code or pos[:2] != logical[:2]
                or (inside and (not move['absolute_coordinates']
                                or not math.isclose(move['speed_factor'], .8)))
                or not all(map(math.isfinite,pos+logical+lo+hi))
                or any(p[2] < 20 or any(not lo[i] <= p[i] <= hi[i] for i in range(3))
                       for p in (pos,logical))
                or not self._normal_park_path(slot, now, lo, hi, pos[0])):
            return None
        return slot, pos, logical, origin, self.prime_pose

    def _verified_park(self, cmd, slot, expected=None):
        try:
            current = self._manual_park_snapshot(slot, expected is not None)
            if current and (expected is None or current == expected):
                return current
        except Exception:
            logging.exception('Manual parking preflight unavailable')
        raise cmd.error('Dock exit position could not be verified. Check the tool and carriage.')

    def motion_command(self, name, cmd):
        run = self.motion_handlers[name]
        if name in ('RESUME', 'BASE_RESUME') and self.exit_veto:
            raise cmd.error('Dock exit position could not be verified. Check the tool and carriage.')
        if name == 'BASE_RESUME':
            return run(cmd)
        if name == 'G28':
            self.prime_pose = None
            try:
                return run(cmd)
            except Exception:
                if self.homing_active and not self.homing_motion and not self.printer.is_shutdown():
                    # The override may have assigned a provisional Z. Invalidate
                    # all axes before releasing its software checkpoint.
                    self.printer.lookup_object('toolhead').get_kinematics().clear_homing_state('xyz')
                    self.homing_active = False
                raise
        if name.startswith('PARK_'):
            pending = getattr(self, '_manual_park', None)
            if pending is not None:
                self._manual_park = None
                slot = int(name[-1])
                if pending[0] != slot or cmd.get_int('FROM_PRIME', 0) != 1:
                    raise cmd.error('Dock exit position could not be verified. Check the tool and carriage.')
                self._verified_park(cmd, slot, pending)
                cmd = self.gcode.create_gcode_command(name, name+' FROM_PRIME=0', {'FROM_PRIME':'0'})
                logging.info('Manual T%d parking via validated normal approach', slot + 1)
            elif cmd.get_int('FROM_PRIME', 0):
                self._check_prime(cmd, int(name[-1]))
            self.prime_pose = None
            return run(cmd)
        now = self.reactor.monotonic()
        def status(key):
            return self.printer.lookup_object(key).get_status(now)
        if name == 'PREPARE_RECOVER':
            if (self.requested or self.cleaning or self.critical or self.homing_active
                    or self.mesh_active or self.sd.current_file is not None or self.sd.is_active()
                    or status('pause_resume')['is_paused'] or status('extruder')['target']
                    or self.exit_veto or status('idle_timeout')['state'] not in ('Ready', 'Idle')):
                raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
            aux = self.printer.lookup_object('heater_generic Toolhead', None)
            if aux and aux.get_status(now)['target']:
                raise cmd.error('Turn off nozzle and tool heating first.')
            sensor = status('filament_switch_sensor toolhead_sensor')
            if cmd.get_int('TOOL', -2) == -1:
                if not self._empty_sensor(sensor):
                    raise cmd.error('Empty mount not confirmed. Check the tool and sensor.')
            elif (sensor.get('filament_detected') is not True
                  or sensor.get('state', 'connected') != 'connected' or sensor.get('diagnostic_only')):
                raise cmd.error('Tool state and head sensor disagree. Inspect tool attachment first.')
            self.prime_pose = None
            return run(cmd)
        if name == 'RESUME' and not hasattr(self, 'dock_recovery') and status('pause_resume')['is_paused']:
            if status('gcode_macro TOOL_STATE')['active_tool'] not in range(4):
                raise cmd.error('Tool state and head sensor disagree. Inspect tool attachment first.')
            if not self._empty_sensor(status('filament_switch_sensor toolhead_sensor')):
                raise cmd.error('Park the service tool before resuming.')
        head = self.printer.lookup_object('toolhead')
        before = dict(head.get_status(now))
        prepare = name == 'PREPARE_ACTION'
        fallback = None
        if prepare:
            if getattr(self, '_manual_park', None) is not None:
                raise cmd.error('Dock exit position could not be verified. Check the tool and carriage.')
            action, slot = cmd.get('ACTION', '').upper(), cmd.get_int('TOOL', -1)
            if action == 'MOTOR_OFF':
                return self._release_prepare(cmd)
            state = status('gcode_macro PREPARE_STATE')
            active = status('gcode_macro TOOL_STATE')['active_tool']
            if (cmd.get_int('CONFIRM_TOOL', 0) == 1 and (active != -1 or action not in ('PARK','PRIME')
                    or status('filament_switch_sensor toolhead_sensor').get('filament_detected') is not True)):
                raise cmd.error('Tool state and head sensor disagree. Inspect tool attachment first.')
            if action in ('PARK','PRIME') and active == -1:
                if (status('filament_switch_sensor toolhead_sensor')['filament_detected']
                        and cmd.get_int('CONFIRM_TOOL', 0) != 1):
                    raise cmd.error('Tool state and head sensor disagree. Inspect tool attachment first.')
            if (action == 'PARK' and slot in range(4) and state.get('prime_tool') == slot
                    and not state.get('motor_released')):
                pose = self._pose()
                if pose is None or self.prime_pose != (slot, pose):
                    fallback = self._verified_park(cmd, slot)
            move = self.printer.lookup_object('gcode_move')
            key = 'PREPARE_ACTION_STATE'
            prior = move.saved_states.get(key)
        try:
            if fallback:
                self._manual_park = fallback
            result = run(cmd)
            if prepare and action == 'PRIME':
                state = self.printer.lookup_object('gcode_macro PREPARE_STATE').get_status(self.reactor.monotonic())
                if not state.get('busy') and state.get('prime_tool') == slot:
                    self.prime_pose = (slot, self._pose())
            return result
        except Exception:
            if (prepare and not self.printer.is_shutdown() and not self.requested
                    and move.saved_states.get(key) is not prior and key in move.saved_states):
                # Only restore this invocation's modes. No travel or automatic unlock.
                if list(move.homing_position) != list(move.saved_states[key]['homing_position']):
                    # An intervening home/probe may legitimately reset an offset.
                    state = move.saved_states[key]
                    move.absolute_coord = state['absolute_coord']
                    move.allow_absolute_extrude = state['allow_absolute_extrude']
                    move.speed_factor, move.speed = state['speed_factor'], state['speed']
                    move.cmd_M221(self.gcode.create_gcode_command(
                        'M221', '', {'S': str(100 * state['extrude_factor'])}))
                    raise
                move.cmd_RESTORE_GCODE_STATE(self.gcode.create_gcode_command(
                    'RESTORE_GCODE_STATE', '', {'NAME': key, 'MOVE': '0'}))
            raise
        finally:
            if fallback:
                self._manual_park = None
            if not self.printer.is_shutdown() and hasattr(head, 'set_max_velocities'):
                current = head.get_status(self.reactor.monotonic())
                accel = before['max_accel'] if current['max_accel'] == 10000 else None
                cruise = before.get('minimum_cruise_ratio') if current.get('minimum_cruise_ratio') == 0 else None
                if accel is not None or cruise is not None:
                    head.set_max_velocities(None, accel, None, cruise)

    def home_probe(self, cmd):
        if not self.homing_active:
            return self.original_probe(cmd)
        self.homing_motion = True
        try:
            return self.original_probe(cmd)
        finally:
            self.homing_motion = False

    def home_checkpoint(self, cmd):
        state = cmd.get('STATE')
        if state not in ('begin', 'end'):
            raise cmd.error('Unknown home checkpoint')
        self.homing_active = state == 'begin'

    def home_motion(self, cmd):
        # Finish the current axis and its probe cleanup, then let the outer
        # homing macro stop before the next axis/movement command.
        self.homing_motion = True
        try:
            return self.original_home(cmd)
        finally:
            self.homing_motion = False

    def connect_mesh(self):
        mesh = self.printer.lookup_object('bed_mesh')
        self.mesh_helper = mesh.bmc.probe_mgr.probe_helper
        self.mesh_probe = self.printer.lookup_object('probe').probe_session
        self.mesh_start = self.mesh_helper.start_probe
        self.mesh_sample = self.mesh_probe._probe
        self.mesh_next = self.mesh_helper._move_next
        self.mesh_finalize = self.mesh_helper._invoke_callback
        self.mesh_helper.start_probe = self.start_mesh
        self.mesh_probe._probe = self.probe_sample
        self.mesh_helper._move_next = self.mesh_move_next
        self.mesh_helper._invoke_callback = self.finalize_mesh

    def check_mesh_cancel(self):
        if self.mesh_active and self.stop_wait() and not self.printer.is_shutdown():
            raise MeshCancelled()

    def probe_sample(self, cmd):
        self.check_mesh_cancel()
        result = self.mesh_sample(cmd)
        # The MCU homing/probe move and probe deactivation have finished.
        self.check_mesh_cancel()
        return result

    def mesh_move_next(self, point):
        self.check_mesh_cancel()
        return self.mesh_next(point)

    def finalize_mesh(self, results):
        self.check_mesh_cancel()
        return self.mesh_finalize(results)

    def start_mesh(self, cmd):
        if not self.printing() or self.cleaning or cmd.get('METHOD', 'automatic').lower() == 'manual':
            return self.mesh_start(cmd)
        self.mesh_active = True
        try:
            self.check_mesh_cancel()
            return self.mesh_start(cmd)
        except MeshCancelled:
            # Keep probe cleanup scripts enabled until the session is closed.
            try:
                if self.mesh_probe.hw_probe_session is not None and not self.printer.is_shutdown():
                    self.mesh_helper._raise_tool()
                    self.printer.lookup_object('toolhead').wait_moves()
            finally:
                if self.mesh_probe.hw_probe_session is not None:
                    self.mesh_probe.end_probe_session()
            logging.info('Fast cancel: bed mesh stopped; partial results discarded')
        finally:
            self.mesh_active = False

    def printing(self):
        return self.printer.lookup_object('print_stats').get_status(self.reactor.monotonic())['state'] in ('printing', 'paused')

    def checkpoint(self, cmd):
        phase = cmd.get('PHASE')
        slot = cmd.get_int('TOOL', -1, minval=-1, maxval=3)
        if phase not in ('normal', 'docking', 'priming', 'prime_skipped', 'docked', 'parking', 'empty'):
            raise cmd.error('Unknown cancellation phase')
        if phase in ('normal', 'docking'):
            self.prime_skipped = False
        elif phase == 'prime_skipped':
            self.prime_skipped = True
        # Keep normal docking continuous with the following print move.
        # A later cancellation still drains queued moves in finish() before
        # inspecting attachment or issuing recovery travel. Keep the parking
        # boundary and pending-cancel/cleanup docking boundaries synchronous.
        if phase == 'empty' or (phase == 'docked' and (self.requested or self.cleaning)):
            self.printer.lookup_object('toolhead').wait_moves()
        self.phase, self.slot = phase, slot
        self.critical = phase in ('docking', 'priming', 'prime_skipped', 'parking')

    def inline_prime(self, cmd):
        state = cmd.get('STATE')
        slot = cmd.get_int('TOOL', minval=0, maxval=3)
        if state == 'begin':
            self.inline_prime_skip = self.requested and not self.cleaning
            self.prime_skipped = self.inline_prime_skip
            self.phase = 'prime_skipped' if self.inline_prime_skip else 'priming'
            self.slot, self.critical = slot, True
        elif state == 'end':
            skipped = self.inline_prime_skip
            self.inline_prime_skip = False
            if skipped:
                # Rejoin the original exit path without extrusion/retraction.
                x = cmd.get_float('EXIT_X')
                self.gcode.run_script_from_command('G1 X%.4f F3000' % x)
        else:
            raise cmd.error('Unknown inline prime checkpoint')

    def exit_trace(self, cmd):
        # Called only after heater cut and BASE_PAUSE. Never authorize travel.
        if (not hasattr(self, 'dock_recovery') and getattr(self, 'sd', None) is not None
                and self.sd.current_file is not None
                and self.printer.lookup_object('pause_resume').is_paused):
            self.exit_veto = True
            self.sd.must_pause_work = True
            self.dock_abort = True
            self.message = 'Dock exit position could not be verified. Check the tool and carriage.'
            self.gcode.respond_info(self.message)
        try:
            slot = cmd.get_int('TOOL', minval=0, maxval=3)
            logging.warning('Dock exit veto T%d sensor=0 expected=(%s,%s) commanded=(%s,%s) '
                            'homed=%s origin=(%s,%s)', slot + 1,
                            *(cmd.get(k) for k in ('EX','EY','PX','PY','AXES','OX','OY')))
            switch = self.printer.lookup_object('filament_switch_sensor toolhead_sensor')
            def sample(now):
                try:
                    logging.warning('Dock exit T%d switch recheck=%s', slot + 1,
                                    switch.get_status(now).get('filament_detected'))
                except Exception:
                    logging.exception('Dock switch trace unavailable')
            self.reactor.register_callback(sample, self.reactor.monotonic() + .35)
        except Exception:
            logging.exception('Dock exit trace unavailable')

    def dock_failure(self, cmd):
        # Pause without raising a G-code error (which ends virtual SD prints).
        now = self.reactor.monotonic()
        pause = self.printer.lookup_object('pause_resume')
        move = self.printer.lookup_object('gcode_move')
        state = self.printer.lookup_object('gcode_macro CHANGE_TOOL_STATE').get_status(now)
        position = {key: float(state[key]) for key in ('last_x', 'last_y', 'last_z')}
        slot = self.slot
        already_paused = pause.get_status(now)['is_paused']
        # CHANGE_TOOL saved this before changing modes or priming. On a retry,
        # retain the original PAUSE_STATE instead of capturing the dock position.
        saved = copy.deepcopy(move.saved_states.get('FAST_CANCEL_CHANGE_TOOL_STATE'))
        if not already_paused:
            self.gcode.run_script_from_command('PAUSE')
            if saved is not None:
                move.saved_states['PAUSE_STATE'] = saved
            for key, value in position.items():
                self.gcode.run_script_from_command(
                    'SET_GCODE_VARIABLE MACRO=CHANGE_TOOL_STATE VARIABLE=%s VALUE=%.9f'
                    % (key, value))
        if slot in range(4):
            self.align_standard_dock_pause(slot, move)
            self.gcode.run_script_from_command(
                'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=%d\n'
                'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked VALUE=1' % slot)
        self.phase, self.critical = 'empty', False
        self.inline_prime_skip = False
        self.dock_abort = True
        self.message = 'Tool attachment failed; print paused'
        self.gcode.respond_info('FAST_CANCEL_DOCK_FAILED_PAUSED')

    def align_standard_dock_pause(self, slot, mover):
        if getattr(self, 'toolhead_adapter', None) is not None or self.printer.is_shutdown() or self.requested:
            return
        route = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1), None)
        if route is None:
            return
        now = self.reactor.monotonic()
        target_y = route.get_status(now)['retry_y']
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = mover.get_status(now)
        x, y = head['position'][:2]
        if (set(head['homed_axes']) == set('xyz') and abs(x) <= .1
                and abs(y - target_y) > .1
                and head['axis_minimum'][1] <= target_y <= head['axis_maximum'][1]
                and all(abs(head['position'][i] - move['gcode_position'][i]) <= .1 for i in (0, 1))):
            try:
                self.gcode.run_script_from_command('G90\nG1 X0 Y%g F30000\nM400' % target_y)
            except self.gcode.error:
                logging.exception('Standard tool pause could not reach the rack Y wait position')

    @staticmethod
    def _rack_caller(host, method):
        # The reactor can switch to another caller while a move is waiting.
        # A shared mutex flag alone does not identify the calling stack.
        if host is None:
            return False
        code = getattr(getattr(host, method, None), '__code__', None)
        frame = inspect.currentframe()
        try:
            while frame:
                if frame.f_code is code and frame.f_locals.get('self') is host:
                    return True
                frame = frame.f_back
            return False
        finally:
            del frame

    def _rack_timer(self, text):
        # Match the installed timer and its limited bookkeeping, never a
        # generic SET_GCODE_VARIABLE or arbitrary delayed command.
        if (text == 'UPDATE_DELAYED_GCODE ID=DUTY_GUARD_CHECK DURATION=10'
                or re.fullmatch(r'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=(HIGH_COUNT|LAST_TEMP) VALUE=-?[0-9]+(?:\.[0-9]+)?', text)):
            name = 'duty_guard_check'
        elif re.fullmatch(r'UPDATE_DELAYED_GCODE ID=TURN_OFF_BED DURATION=(3600|172800)', text):
            name = 'turn_off_bed'
        elif re.fullmatch(r'UPDATE_DELAYED_GCODE ID=TURN_OFF_(EXTRUDER|TOOLHEAD) DURATION=60', text):
            name = 'turn_off_toolhead' if 'TOOLHEAD' in text else 'turn_off_extruder'
        elif re.fullmatch(r'SET_GCODE_VARIABLE MACRO=(EXT|TOOLHEAD)_IDLE_STATE VARIABLE=(IDLE_COUNT|LAST_TARGET) VALUE=[0-9]+(?:\.[0-9]+)?', text):
            name = 'turn_off_toolhead' if 'TOOLHEAD' in text else 'turn_off_extruder'
        elif text == 'SET_FILAMENT_SENSOR SENSOR=TOOLHEAD_SENSOR ENABLE=0':
            name = 'disable_toolhead_sensor_on_boot'
        elif text == 'SET_FAN_SPEED FAN=CHAMBER_FAN SPEED=1.0':
            name = 'chamber_fan_auto_on'
        else:
            return False
        timer = self.printer.lookup_object('delayed_gcode ' + name, None)
        if (getattr(timer, 'inside_timer', False) is True
                and self._rack_caller(timer, '_gcode_timer_event')):
            return True
        if text in ('UPDATE_DELAYED_GCODE ID=TURN_OFF_EXTRUDER DURATION=60',
                    'UPDATE_DELAYED_GCODE ID=TURN_OFF_BED DURATION=3600'):
            idle = self.printer.lookup_object('idle_timeout', None)
            return getattr(idle, 'state', None) == 'Printing' and self._rack_caller(idle, 'transition_idle_state')
        return False

    def _rack_external(self, rack, command, line):
        text = ' '.join(command)
        if (text in ('M105', 'M114', 'M115', 'M119', 'M27', 'GET_POSITION',
                     'QUERY_ENDSTOPS', 'QUERY_PROBE', 'QUERY_ADC', 'STATUS', 'HELP',
                     'QUERY_TOOLHEAD_TEMP', 'M117', 'M117 HEATER DUTY WARNING',
                     'RESPOND TYPE=ERROR MSG="WARNING: HEATER DUTY >85% WITHOUT TEMP RISE (1 MIN)"')
                or re.fullmatch(r'QUERY_ADC NAME=[A-Z0-9_]+', text)
                or re.fullmatch(r'QUERY_FILAMENT_SENSOR SENSOR=[A-Z0-9_]+', text)
                or re.fullmatch(r'DUMP_TMC STEPPER=[A-Z0-9_]+(?: REGISTER=[A-Z0-9_]+)?', text)
                or self._rack_timer(text)):
            return line
        rack.h.stop(None)
        if command[0] in ('CANCEL_PRINT', 'FAST_CANCEL'):
            # No print is active. Never run the print-cancel parking macro.
            return 'LUGO_DIAGNOSTICS_STOP'
        if (command[0] in ('TURN_OFF_HEATERS', 'M18', 'M84', 'M112', 'FIRMWARE_RESTART',
                           'RESTART', 'LUGO_DIAGNOSTICS_STOP', 'HEATER_TEST_OFF')
                or re.fullmatch(r'M(?:104|109|140|190) ?(?:T[0-3] ?)?S0+(?:\.0+)?(?: ?T[0-3])?', text)
                or re.fullmatch(r'SET_HEATER_TEMPERATURE (?:HEATER=[A-Z0-9_]+ TARGET=0+(?:\.0+)?|TARGET=0+(?:\.0+)? HEATER=[A-Z0-9_]+)', text)):
            return line
        raise self.gcode.error('Stop diagnostics before starting a print')


    def process_commands(self, commands, need_ack=True):
        def filtered():
            checkpoint = 0
            for line in commands:
                command = line.split(';', 1)[0].strip().upper().split()
                rack = getattr(self, 'rack_test', None)
                if rack is not None and command and not (
                        rack.h._owns_mutex and self._rack_caller(rack.h, 'script')):
                    line = self._rack_external(rack, command, line)
                recovery = command and command[0] in ('M112', 'RESTART', 'FIRMWARE_RESTART')
                if getattr(self, 'dock_abort', False) and not recovery:
                    break
                if (getattr(self, 'inline_prime_skip', False) and not recovery
                        and not self.printer.is_shutdown()
                        and (not command or command[0] != 'FAST_CANCEL_PRIME')):
                    continue
                if (self.requested and not self.cleaning and not self.critical
                        and not getattr(self, 'mesh_active', False)
                        and not getattr(self, 'homing_motion', False)
                        and not recovery and not self.printer.is_shutdown()):
                    break
                yield line
                # Enter only after the same macro has completed its existing
                # barrier and the variant-specific attachment check.
                if not command:
                    continue
                if command[0] == 'FAST_CANCEL_PRIME' and 'STATE=END' in command:
                    checkpoint = 1
                elif checkpoint == 1 and command[0] == 'M400':
                    checkpoint = 2
                elif checkpoint:
                    if checkpoint == 2 and command[0] in (
                            '_DOCK_CHECK_BEFORE_EXIT', 'TOOLHEAD_PRIME_COMPLETE'):
                        PrimeWindow.arm(self)
                    checkpoint = 0
        self.command_depth = getattr(self, 'command_depth', 0) + 1
        try:
            return self.process(filtered(), need_ack)
        finally:
            self.command_depth -= 1
            if self.command_depth == 0:
                self.dock_abort = False

    def stop_wait(self):
        # Once priming has begun, preserve all of its heat/time waits.
        return self.requested and not self.cleaning and self.phase != 'priming'

    def dwell(self, cmd):
        if not self.printing() or self.cleaning:
            return self.dwell_command(cmd)
        duration = cmd.get_float('P', 0., minval=0.) / 1000.
        toolhead = self.printer.lookup_object('toolhead')
        if self.stop_wait() or self.printer.is_shutdown():
            return
        toolhead.wait_moves()
        deadline = self.reactor.monotonic() + duration
        now = self.reactor.monotonic()
        while now < deadline and not self.stop_wait() and not self.printer.is_shutdown():
            now = self.reactor.pause(min(now + 0.1, deadline))

    def wait_heater(self, heater):
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        when = self.reactor.monotonic()
        while not self.printer.is_shutdown() and heater.check_busy(when):
            if self.stop_wait():
                return
            self.printer.lookup_object('toolhead').get_last_move_time()
            when = self.reactor.pause(when + 0.1)

    def wait_temperature(self, cmd):
        if not self.printing() or self.cleaning:
            return self.wait_command(cmd)
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        name = cmd.get('SENSOR')
        low = cmd.get_float('MINIMUM', float('-inf'))
        high = cmd.get_float('MAXIMUM', float('inf'), above=low)
        if low == float('-inf') and high == float('inf'):
            raise cmd.error('TEMPERATURE_WAIT requires MINIMUM or MAXIMUM')
        sensor = self.heaters.heaters.get(name) or self.printer.lookup_object(name)
        temperatures = self.printer.lookup_object('lugo_tool_temperature', None)
        when = self.reactor.monotonic()
        while not self.printer.is_shutdown() and not self.stop_wait():
            shift = 0
            if name == 'heater_bed' and temperatures:
                shift = temperatures.wait_shift(name)
            if name == 'extruder' and temperatures and temperatures.start_tool is not None and not temperatures.changing:
                tool = temperatures.start_tool
                base, override = temperatures.base[tool], temperatures.overrides[tool]
                if base is not None and override is not None:
                    shift = override - base
            value, target = sensor.get_temp(when)
            if low + shift <= value <= high + shift:
                return
            self.printer.lookup_object('toolhead').get_last_move_time()
            when = self.reactor.pause(when + 0.1)

    def request(self, request):
        if self.printer.is_shutdown():
            raise request.error('Printer is shutdown')
        if self.requested:
            request.send({'accepted': True, 'phase': self.phase})
            return
        if not self.printing():
            raise request.error('No active print to cancel')
        self.queue_cancel()
        request.send({'accepted': True, 'phase': self.phase})

    def cmd_cancel(self, cmd):
        if self.printer.is_shutdown():
            raise cmd.error('Printer is shutdown')
        if self.requested:
            return
        self.queue_cancel()

    def queue_cancel(self):
        logging.info('Fast cancel requested: phase=%s slot=%s critical=%s',
                     self.phase, self.slot, self.critical)
        self.requested = True
        self.message = 'Cancelling at the next mechanical safe point'
        self.sd.must_pause_work = True
        self.reactor.register_callback(self.finish)

    def wait_for_detachment(self, cmd):
        if not self.cleaning:
            raise cmd.error('Cancel cleanup is not active')
        sensor = self.printer.lookup_object('filament_switch_sensor toolhead_sensor')
        now = self.reactor.monotonic()
        deadline = now + 1.2
        clear_since = None
        while not self.printer.is_shutdown():
            status = sensor.get_status(now)
            if status.get('source') != 'PA2 thermistor':
                return  # Standard switch uses the existing return guard.
            if status.get('state') == 'disconnected' and status.get('filament_detected') is False:
                if clear_since is None:
                    clear_since = now
                elif now - clear_since >= .15:
                    return
            else:
                clear_since = None
            if now >= deadline:
                raise cmd.error('Tool still detected after parking; inspect the head')
            now = self.reactor.pause(min(deadline, now + .05))
        raise cmd.error('Printer shut down during cancel parking')

    def save_print_offset(self, cmd=None, cancelled_file=None):
        # Save and request a single MCU restart after end/cancel cleanup.
        if self.printer.is_shutdown():
            return
        tracker = self.printer.lookup_object('gcode_macro Z_OFFSET_TRACKER', None)
        if tracker is None:
            return
        now = self.reactor.monotonic()
        initial = float(tracker.get_status(now)['initial_z_offset'])
        offset = float(self.printer.lookup_object('gcode_move').get_status(now)['homing_origin'][2])
        if abs(offset - initial) < 0.000001 or abs(offset) < 0.000001:
            return
        self.printer.lookup_object('toolhead').wait_moves()
        if self.printer.is_shutdown():
            return
        logging.info('Saving print Z offset: initial=%s final=%s', initial, offset)
        mesh = self.printer.lookup_object('screen_mesh', None)
        if cancelled_file is not None and hasattr(mesh, 'auto_save'):
            mesh.auto_save(cancelled_file=cancelled_file)
            return
        self.gcode.run_script_from_command('Z_OFFSET_APPLY_PROBE')
        self.gcode.run_script_from_command('SAVE_CONFIG LUGO_FIRMWARE_RESTART=1')

    @staticmethod
    def _empty_sensor(sensor):
        return (sensor.get('filament_detected') is False
                and not sensor.get('sensor_connected', False)
                and not sensor.get('diagnostic_only', False)
                and sensor.get('state', None if sensor.get('source') == 'PA2 thermistor'
                               else 'disconnected') == 'disconnected')

    def _reset_preheat(self, now, target, sensor, expected):
        obj = self.printer.lookup_object
        nozzle = obj('extruder').get_heater()
        end, estimated, empty = obj('toolhead').check_busy(now)
        diag = obj('lugo_diagnostics', None)
        temps = obj('lugo_tool_temperature', None)
        if (not empty or not end <= estimated or not all(map(math.isfinite, (end, estimated, target)))
                or target != nozzle.target_temp or target < 0 or (diag and diag.active)
                or (temps and (temps.depth or temps.changing or temps.start_tool is not None))
                or (target and (expected not in range(-1, 4)
                                or not nozzle.min_temp <= target <= nozzle.max_temp
                                or type(nozzle.control).__name__ not in ('ControlPID', 'ControlBangBang')))):
            return False
        adapter = getattr(self, 'toolhead_adapter', None)
        heater = obj('heater_generic Toolhead', None)
        if not obj('lugo_motion', None).auxiliary:
            return (adapter is None and heater is None and sensor.get('source') != 'PA2 thermistor'
                    and not hasattr(self, 'dock_recovery'))
        return (adapter is not None and heater is not None and adapter.heater is heater
                and adapter.nozzle_heater is nozzle and adapter.source.heater_adapter is adapter
                and sensor.get('state') == 'disconnected' and sensor.get('sensor_connected') is False
                and sensor.get('source') == 'PA2 thermistor' and sensor.get('diagnostic_only') is False
                and 0 <= now - adapter.source.last <= .35
                and heater.target_temp == heater.last_pwm_value == 0
                and not adapter.failed and adapter.manual_detach is None
                and adapter.manual_inspection is None and not adapter.drop_hold.locked()
                and adapter.pending_print_fault is None and adapter.dock_exit is None
                and self.dock_recovery.record is None and not self.dock_recovery.recovering
                and adapter.manual_removal_allowed(adapter.context(now)))

    def _release_prepare(self, cmd):
        # Only the explicit preparation button. Idle-timeout M84 must never reset tools.
        now = self.reactor.monotonic()
        obj = self.printer.lookup_object
        def status(name):
            return obj(name).get_status(now)
        if (self.printer.is_shutdown() or self.requested or self.cleaning or self.critical
                or self.homing_active or self.mesh_active or self.exit_veto or self.dock_abort
                or self.sd.current_file is not None or self.sd.work_timer is not None
                or status('webhooks')['state'] != 'ready' or status('pause_resume')['is_paused']
                or status('print_stats')['state'] not in ('standby', 'complete', 'cancelled')
                or status('idle_timeout')['state'] not in ('Ready', 'Idle')):
            raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
        tool = status('gcode_macro TOOL_STATE')
        adapter = getattr(self, 'toolhead_adapter', None)
        if adapter and (adapter.drop_hold.locked() or adapter.pending_print_fault is not None
                        or self.dock_recovery.record is not None or self.dock_recovery.recovering):
            raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
        end, estimated, empty = obj('toolhead').check_busy(now)
        if not empty or not end <= estimated or not all(map(math.isfinite, (end, estimated))):
            raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
        self.prime_pose = None
        self.gcode.run_script_from_command(
            'M84\nSET_GCODE_VARIABLE MACRO=PREPARE_STATE VARIABLE=motor_released VALUE=1\n'
            'SET_GCODE_VARIABLE MACRO=PREPARE_STATE VARIABLE=prime_tool VALUE=-1\nM400')
        # A recorded tool requires explicit confirmation, even with an open switch.
        if tool['active_tool'] == -1 and self._empty_sensor(
                obj('filament_switch_sensor toolhead_sensor').get_status(self.reactor.monotonic())):
            # M84 queues a short dwell. Allow idle_timeout to return to Ready.
            for _ in range(24):
                now = self.reactor.monotonic()
                if (status('idle_timeout')['state'] != 'Printing' or self.printer.is_shutdown()
                        or self.requested or self.sd.current_file is not None):
                    break
                self.reactor.pause(now + .05)
            self._clear_empty_state(cmd, -1, released=True)

    def reset_tool_state(self, cmd):
        # Never infer a successful park from loss of contact. An operator must
        # physically check the rack and mount. No travel, heater or motor commands.
        if cmd.get_int('CONFIRM_EMPTY', 0) != 1:
            raise cmd.error('Confirm empty mount and parked tools first.')
        expected = cmd.get_int('EXPECTED_TOOL', -2, minval=-2, maxval=3)
        self._clear_empty_state(cmd, expected, released=False)

    def _clear_empty_state(self, cmd, expected, released):
        snapshot = None
        for sample in range(7):
            now = self.reactor.monotonic()
            def status(name):
                obj = self.printer.lookup_object(name, None)
                return obj.get_status(now) if obj is not None else {}
            if (self.printer.is_shutdown() or self.requested or self.cleaning or self.critical
                    or self.mesh_active or self.homing_active or getattr(self, 'exit_veto', False) or getattr(self, 'dock_abort', False)
                    or self.sd.work_timer is not None or self.sd.current_file is not None
                    or status('webhooks').get('state') != 'ready'
                    or status('print_stats').get('state') not in ('cancelled', 'standby', 'complete')
                    or status('pause_resume').get('is_paused') is not False
                    or status('idle_timeout').get('state') not in ('Ready', 'Idle')):
                raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
            sensor = status('filament_switch_sensor toolhead_sensor')
            if not self._empty_sensor(sensor):
                raise cmd.error('Empty mount not confirmed. Check the tool and sensor.')
            target = status('extruder').get('target')
            if status('heater_generic Toolhead').get('target', 0) != 0:
                raise cmd.error('Turn off auxiliary heating first.')
            if (target != 0 or released or getattr(self, 'toolhead_adapter', None) is not None
                    or hasattr(self, 'dock_recovery')):
                try:
                    valid = self._reset_preheat(now, target, sensor, expected)
                except (AttributeError, KeyError, TypeError, ValueError):
                    valid = False
                if not valid:
                    raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
            tool = status('gcode_macro TOOL_STATE')
            prep = status('gcode_macro PREPARE_STATE')
            identity = (tool.get('active_tool'), tool.get('changing'), prep.get('busy'), target)
            if ((expected != -2 and identity[0] != expected)
                    or (snapshot is not None and snapshot != identity)):
                raise cmd.error('Tool state changed or reset unnecessary.')
            snapshot = identity
            if ('changing' not in tool or 'active_tool' not in tool or 'busy' not in prep
                    or not (released or tool['changing'] or prep['busy'] or tool['active_tool'] in range(4))):
                raise cmd.error('Tool state changed or reset unnecessary.')
            if sample < 6:
                self.reactor.pause(now + .05)
        adapter = getattr(self, 'toolhead_adapter', None)
        if adapter is not None and target:
            adapter.reset_nozzle_target = target
        self.prime_pose = None
        lines = []
        for macro, values, fields in (
                ('TOOL_STATE', tool, [('active_tool', -1), ('is_parked', 0), ('parked_tool', -1)]),
                ('PREPARE_STATE', prep, [('prime_tool', -1), ('last_tool', -1), ('error', 0), ('busy', 0)]),
                ('TOOL_STATE', tool, [('changing', 0)])):
            for field, value in fields:
                if field in values:
                    lines.append('SET_GCODE_VARIABLE MACRO=%s VARIABLE=%s VALUE=%d' % (macro, field, value))
        self.gcode.run_script_from_command('\n'.join(lines))
        if getattr(self, 'toolhead_adapter', None) is None and self.phase in ('normal', 'empty', 'docked'):
            self.phase, self.slot = 'empty', -1
        logging.info('Empty tool state reset without motion (motor release=%s)', released)

    def _clear_finished_change(self):
        now = self.reactor.monotonic()
        tool = self.printer.lookup_object('gcode_macro TOOL_STATE').get_status(now)
        if not tool.get('changing') or tool.get('active_tool') != -1 or self.printer.is_shutdown():
            return
        sensor = self.printer.lookup_object('filament_switch_sensor toolhead_sensor').get_status(now)
        if self._empty_sensor(sensor):
            self.gcode.run_script_from_command('SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=changing VALUE=0')

    def finish(self, eventtime):
        # Wait for the executing macro stack to unwind before recovery moves.
        with self.gcode.get_mutex():
            if not self.requested or self.printer.is_shutdown():
                return
            while self.sd.work_timer is not None:
                if not self.requested or self.printer.is_shutdown():
                    return
                self.reactor.pause(self.reactor.monotonic() + .01)
            self.cleaning = True
            cancelled_file = getattr(self.sd, "current_file", None)
            cleanup_complete = False
            verified_return = False
            try:
                if self.printer.is_shutdown():
                    return
                toolhead = self.printer.lookup_object('toolhead')
                toolhead.wait_moves()
                held = getattr(getattr(self,'toolhead_adapter',None),'drop_hold',None)
                if getattr(held,'locked',lambda:False)() is True:
                    self.message = 'Print cancelled without parking. Inspect tool and rack.'
                    self.gcode.respond_info(self.message)
                    return
                if getattr(self, 'exit_veto', False):
                    self.message = 'Dock exit position could not be verified. Check the tool and carriage.'
                    return
                status = toolhead.get_status(self.reactor.monotonic())
                if getattr(self, 'homing_active', False):
                    # homing_override sets a provisional Z=0 before probing;
                    # it must not be treated as a physically homed position.
                    toolhead.get_kinematics().clear_homing_state('xyz')
                    self.homing_active = False
                    raise self.gcode.error('Homing cancelled; position not established, return skipped.')
                sense = self.printer.lookup_object('filament_switch_sensor toolhead_sensor').get_status(
                    self.reactor.monotonic())
                mounted = sense['filament_detected']
                state = self.printer.lookup_object('gcode_macro TOOL_STATE').get_status(self.reactor.monotonic())
                tool = self.slot if self.phase == 'docked' else int(state['active_tool'])
                adapter = getattr(self, 'toolhead_adapter', None)
                uncertain = self.critical or (mounted and (self.phase == 'empty' or tool not in range(4)))
                if adapter is None and uncertain:
                    raise self.gcode.error('Tool attachment is uncertain; automatic parking skipped. Inspect the head.')
                if set('xyz') - set(status['homed_axes']):
                    raise self.gcode.error('Axes are not homed; automatic parking and return skipped.')
                if adapter is not None:
                    uncertain = (uncertain or (not mounted and tool in range(4) and self.phase != 'empty')
                                 or sense.get('state', 'connected' if mounted else 'disconnected')
                                 not in ('connected', 'disconnected'))
                try:
                    if uncertain:
                        raise self.gcode.error('Tool attachment is uncertain; cancel return requires a verified path.')
                    self.gcode.run_script_from_command(
                        '_FAST_CANCEL_MOTION TOOL=%d SKIP_EXTRUDE=%d'
                        % (tool, int(getattr(self, 'prime_skipped', False))))
                except self.gcode.error:
                    if adapter is None or self.printer.is_shutdown():
                        raise
                    self.heaters.turn_off_all_heaters()
                    recovery = getattr(self, 'dock_recovery', None)
                    record = recovery.record if recovery is not None else None
                    parked = False
                    if (self.phase == 'dock_sensor_hold' and record is not None
                            and record['file'] is self.sd.current_file and record['slot'] == self.slot):
                        try:
                            parked = adapter.park_attached_hold(None, self, allow_rack=False)
                        except self.gcode.error:
                            logging.exception('Cancel parking failed; checking the return path')
                    returned = (adapter.fault_wait_position(self, lower_bed=True, parked=True) if parked
                                else adapter.fault_wait_position(self, lower_bed=True))
                    if not returned:
                        raise
                    self.gcode.respond_info('Cancelled at X0 Y125. Check that the tool is parked.')
                else:
                    verified_return = True
                self.message = 'Print cancelled'
                cleanup_complete = True
            except Exception as exc:
                logging.exception('Fast cancel parking failed')
                self.message = str(exc)
                self.gcode.respond_info('Cancellation: ' + self.message)
            finally:
                try:
                    held = getattr(getattr(self,'toolhead_adapter',None),'drop_hold',None)
                    if getattr(held,'locked',lambda:False)() is not True:
                        self.gcode.run_script_from_command('_FAST_CANCEL_FINALIZE')
                except Exception:
                    cleanup_complete = False
                    logging.exception('CFG cancel finalization failed; applying heater fallback')
                finally:
                    # Safety fallback even if a user-edited CFG macro fails.
                    self.heaters.turn_off_all_heaters()
                temperatures = self.printer.lookup_object('lugo_tool_temperature', None)
                if temperatures:
                    temperatures.reset()
                    if hasattr(temperatures, '_factor') and not self.printer.is_shutdown():
                        try:
                            temperatures._factor(100)
                        except Exception:
                            logging.exception('Flow restore after cancel')
                # Finalize cancellation before SAVE_CONFIG can restart Klipper.
                try:
                    self.printer.lookup_object('pause_resume').cmd_CANCEL_PRINT(
                        self.gcode.create_gcode_command('CANCEL_PRINT', '', {}))
                    self.sd.do_cancel()
                    if getattr(self, 'exit_veto', False) and self.sd.current_file is None:
                        self.exit_veto = False
                        self.prime_pose = None
                    if getattr(held,'locked',lambda:False)() is True:
                        held.cancel_done()
                    if cleanup_complete and verified_return:
                        try:
                            self._clear_finished_change()
                        except Exception:
                            logging.exception('Keeping tool interlock after cancel')
                finally:
                    self.requested = self.cleaning = self.critical = False
                    self.phase, self.slot = 'normal', -1
                    self.inline_prime_skip = False
            if cleanup_complete:
                try:
                    self.save_print_offset(cancelled_file=cancelled_file)
                except Exception as exc:
                    logging.exception('Print Z offset auto-save failed')
                    self.gcode.respond_info('Z offset auto-save failed: ' + str(exc))

    def get_status(self, eventtime):
        hold = getattr(getattr(self, 'toolhead_adapter', None), 'drop_hold', None)
        inspection = 'blocked' if getattr(self, 'exit_veto', False) else ''
        if hold is not None and hold.locked() is True:
            record = getattr(getattr(self, 'dock_recovery', None), 'record', None)
            if (hold.phase == 'preprime' and record and record.get('preprime')
                    and self.dock_recovery.available()):
                inspection = 'confirm' if hold.pre_empty else 'inspect'
            elif hold.phase in ('stopping', 'observing', 'preprime_cut'):
                inspection = 'waiting'
            elif (hold.phase in ('inspection', 'contact_inspection') and not hold.service_required
                  and record and record.get('contact') and not record.get('unsafe_replay')
                  and record.get('sealed') and not record.get('home_unverified')):
                inspection = 'inspect' if hold.phase == 'inspection' or hold.contact_returned else 'confirm'
            else:
                inspection = 'blocked'
        return {'aux_inspection': inspection, 'cleaning': self.cleaning, 'requested': self.requested, 'phase': self.phase, 'tool': self.slot, 'message': self.message}


class PrimeWindow:
    """Short, one-shot scheduling window after the existing physical dock check."""
    TIMERS = {
        ('webhooks', 'QueryStatusHelper._do_query'),
        ('lugo_motor_monitor', 'MotorMonitor.tick'),
        ('lugo_recovery', 'Recovery.cleanup_missing_sources'),
        ('lugo_recovery', 'Recovery.tick'),
        ('exclude_tool_guard', 'ExcludeToolGuard.flush_pending'),
        ('flex_xy_guard', 'Guard.tick'),
        ('paused_tool_service', 'PausedToolService.watchdog'),
        ('detachable_heater_sensor', 'DetachableHeaterSensor.watchdog'),
        ('temperature_toolhead_sensor', 'TemperatureToolheadSensor.poll'),
        ('print_sensor', 'PrintSensor.tick'),
        ('tmc', 'TMCErrorCheck._do_periodic_check'),
        ('virtual_sdcard', 'VirtualSD.work_handler'),
        ('clocksync', 'ClockSync._get_clock_event'),
        ('motion_queuing', 'PrinterMotionQueuing._flush_handler'),
    }
    # Never defer a safety, print, exclusion, recovery checkpoint or motion timer.
    OPTIONAL = {'MotorMonitor.tick': .12,
                'Recovery.cleanup_missing_sources': .18,
                'QueryStatusHelper._do_query': .04}

    @staticmethod
    def prefill(head):
        # Use only the committed trapq prefix, strictly inside Klipper's normal
        # aggressive flush horizon. No flush_all_steps, dwell or lookahead drain.
        mq = head.motion_queuing
        if (not mq.can_pause or getattr(getattr(mq, 'flush_timer', None),
                                        'timer_is_running', False) is True):
            return
        est = head.mcu.estimated_print_time(head.reactor.monotonic())
        target = min(min(head.print_time, mq.need_step_gen_time)
                     - 2. * mq.kin_flush_delay - .002, est + .450)
        if target > max(mq.last_step_gen_time, est + .055):
            mq._advance_flush_time(0., target)
            return target - est

    @staticmethod
    def key(cb):
        return ((getattr(cb, '__module__', '') or '').rsplit('.', 1)[-1],
                getattr(cb, '__qualname__', ''))

    def __init__(self, fast, head):
        self.fast, self.head, self.r = fast, head, fast.reactor
        self.start = self.r.monotonic()
        self.rows = {}
        self.patches = []
        self.done = False
        self.lead = None

    def active(self, now):
        return (not self.done and now < self.start + .85
                and not self.fast.requested and not self.fast.cleaning
                and not self.fast.dock_abort and not self.fast.printer.is_shutdown())

    def low(self, now):
        if now >= self.start + .35:
            return False
        mq = self.head.motion_queuing
        return mq.last_step_gen_time - self.head.mcu.estimated_print_time(now) < .25

    def install(self, obj, attr, wrapper):
        orig = getattr(obj, attr)
        setattr(obj, attr, wrapper)
        self.patches.append((obj, attr, orig, wrapper))

    def profile(self, cb, name, idle=False):
        row = self.rows.setdefault(name, [0, 0, 0., 0.])
        @wraps(cb)
        def measured(eventtime, *args):
            start = self.r.monotonic()
            if not self.active(start):
                return cb(eventtime, *args)
            if idle and gc.get_count()[0] < 700:
                return cb(eventtime, *args)
            if idle and self.low(start):
                row[1] += 1
                return False
            delay = self.OPTIONAL.get(name)
            if delay and not row[1] and self.low(start):
                # Only postpone periodic display refresh, never a pending query.
                if name != 'QueryStatusHelper._do_query' or not getattr(
                        getattr(cb, '__self__', None), 'pending_queries', True):
                    row[1] += 1
                    return start + delay
            row[0] += 1
            row[3] = max(row[3], round((start - eventtime) * 1000., 3))
            try:
                return cb(eventtime, *args)
            finally:
                row[2] = max(row[2], round((self.r.monotonic() - start) * 1000., 3))
        return measured

    def begin(self):
        mq = self.head.motion_queuing
        original = mq.note_mcu_movequeue_activity
        @wraps(original)
        def notify(mq_time, is_step_gen=True):
            result = original(mq_time, is_step_gen)
            if (is_step_gen and self.lead is None and mq_time == self.head.print_time
                    and self.active(self.r.monotonic())):
                # Klipper has finished appending moves and their timing callbacks.
                # Step generation errors must retain Klipper's shutdown behavior.
                self.lead = self.prefill(self.head)
            return result
        self.timer = self.r.register_timer(self.finish, self.start + .85)
        self.install(mq, 'note_mcu_movequeue_activity', notify)
        for timer in getattr(self.r, '_timers', ()):
            cb = getattr(timer, 'callback', None)
            key = self.key(cb)
            if key in self.TIMERS:
                self.install(timer, 'callback', self.profile(cb, key[1]))
        idle = getattr(self.r, '_idle_callback', None)
        if self.key(idle) == ('garbage_collection', 'GarbageCollection._handle_idle'):
            self.install(self.r, '_idle_callback', self.profile(idle, 'GC.idle', True))

    def finish(self, eventtime):
        if not self.done:
            self.done = True
            for obj, attr, orig, wrapper in reversed(self.patches):
                if getattr(obj, attr, None) is wrapper:
                    setattr(obj, attr, orig)
            self.patches.clear()
            if getattr(self, 'timer', None) is not None:
                self.r.unregister_timer(self.timer)
            self.fast.prime_window = None
            logging.info('Prime exit step generation lead=%s s, callbacks '
                         '[calls, deferrals, max_ms, dispatch_ms]=%s',
                         self.lead, {k:v for k,v in self.rows.items() if v[0] or v[1]})
        return self.r.NEVER

    @classmethod
    def arm(cls, fast):
        if (fast.requested or fast.cleaning or fast.dock_abort
                or fast.printer.is_shutdown() or getattr(fast, 'prime_window', None)):
            return
        head = fast.printer.lookup_object('toolhead')
        mq = getattr(head, 'motion_queuing', None)
        if not (mq and all(hasattr(mq, k) for k in (
                'need_step_gen_time', 'last_step_gen_time', 'kin_flush_delay',
                'can_pause', 'note_mcu_movequeue_activity', '_advance_flush_time'))
                and fast.printer.lookup_object('print_stats').get_status(
                    fast.reactor.monotonic())['state'] == 'printing'):
            return
        try:
            inspect.signature(mq.note_mcu_movequeue_activity).bind(0., True)
            inspect.signature(mq._advance_flush_time).bind(0., 0.)
        except (TypeError, ValueError):
            return
        win = fast.prime_window = cls(fast, head)
        try:
            win.begin()
        except Exception:
            win.finish(fast.reactor.monotonic())
            logging.exception('Prime timing instrumentation unavailable')


def load_config(config):
    return FastCancel(config)
