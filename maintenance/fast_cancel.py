"""Cooperative cancellation for the audited LUGOWARE M5P toolchange macros."""
import logging
from functools import wraps
import gc
import inspect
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
        override = self.printer.lookup_object('homing_override', None)
        if override is not None:
            self.original_home = override.prev_G28
            override.prev_G28 = self.home_motion
            self.original_probe = self.gcode.register_command('PROBE', None)
            self.gcode.register_command('PROBE', self.home_probe)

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

    def process_commands(self, commands, need_ack=True):
        def filtered():
            checkpoint = 0
            for line in commands:
                command = line.split(';', 1)[0].strip().upper().split()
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

    def reset_tool_state(self, cmd):
        # Never infer a successful park from loss of contact. An operator must
        # physically check the rack and mount. No travel, heater or motor commands.
        if cmd.get_int('CONFIRM_EMPTY', 0) != 1:
            raise cmd.error('Confirm empty mount and parked tools first.')
        expected = cmd.get_int('EXPECTED_TOOL', -2, minval=-2, maxval=3)
        snapshot = None
        for sample in range(7):
            now = self.reactor.monotonic()
            def status(name):
                obj = self.printer.lookup_object(name, None)
                return obj.get_status(now) if obj is not None else {}
            if (self.printer.is_shutdown() or self.requested or self.cleaning or self.critical
                    or self.mesh_active or self.homing_active or getattr(self, 'dock_abort', False)
                    or self.sd.work_timer is not None or self.sd.current_file is not None
                    or status('webhooks').get('state') != 'ready'
                    or status('print_stats').get('state') not in ('cancelled', 'standby', 'complete')
                    or status('pause_resume').get('is_paused') is not False
                    or status('idle_timeout').get('state') not in ('Ready', 'Idle')):
                raise cmd.error('Tool reset blocked. Wait for the printer to stop.')
            if (status('extruder').get('target') != 0
                    or status('heater_generic Toolhead').get('target', 0) != 0):
                raise cmd.error('Turn off nozzle and tool heating first.')
            if not self._empty_sensor(status('filament_switch_sensor toolhead_sensor')):
                raise cmd.error('Empty mount not confirmed. Check the tool and sensor.')
            tool = status('gcode_macro TOOL_STATE')
            prep = status('gcode_macro PREPARE_STATE')
            identity = (tool.get('active_tool'), tool.get('changing'), prep.get('busy'))
            if ((expected != -2 and identity[0] != expected)
                    or (snapshot is not None and snapshot != identity)):
                raise cmd.error('Tool state changed or reset unnecessary.')
            snapshot = identity
            if ('changing' not in tool or 'active_tool' not in tool or 'busy' not in prep
                    or not (tool['changing'] or prep['busy'] or tool['active_tool'] in range(4))):
                raise cmd.error('Tool state changed or reset unnecessary.')
            if sample < 6:
                self.reactor.pause(now + .05)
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
        logging.info('Operator confirmed empty mount. Tool state reset without motion.')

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
                # Finalize cancellation before SAVE_CONFIG can restart Klipper.
                try:
                    self.printer.lookup_object('pause_resume').cmd_CANCEL_PRINT(
                        self.gcode.create_gcode_command('CANCEL_PRINT', '', {}))
                    self.sd.do_cancel()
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
        inspection = ''
        if hold is not None and hold.locked() is True:
            record = getattr(getattr(self, 'dock_recovery', None), 'record', None)
            if hold.phase in ('stopping', 'observing'):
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
