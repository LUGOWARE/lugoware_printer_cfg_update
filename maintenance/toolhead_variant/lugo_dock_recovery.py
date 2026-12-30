"""Operator-confirmed recovery from an interrupted, preheat dock check."""
import logging
import math
import re
from copy import deepcopy
from functools import wraps


DOCK = re.compile(r'^DOCK_TOOL_([0-3])(?:\s|$)', re.I)
FILE_COMMANDS = {'START_PRINT', 'CHANGE_TOOL'}

def rack_exit_steps(route):
    # The defaults match the original print macros on already installed routes.
    return tuple(zip(route['retry_exit'], route.get('retry_exit_feeds', (3000, 700, 30000))))


class DockRecovery:
    def __init__(self, fast):
        self.fast = fast
        self.printer = fast.printer
        self.gcode = fast.gcode
        self.reactor = fast.reactor
        self.outer_command = None
        self.park_target = None
        self.candidate = None
        self.record = None
        self.recovering = False
        self.sequence = 0
        self.gcode.register_command('TOOLHEAD_RESUME_DOCK', self.resume)
        self.gcode.register_command('TOOLHEAD_RESUME_HOME_XY', self.resume_home_xy)
        self.gcode.register_command('TOOLHEAD_START_HOME', self.start_home)

    def timer_line(self, line):
        # DelayedGcode sets inside_timer only for the timer callback.
        if (line in ('UPDATE_DELAYED_GCODE ID=duty_guard_check DURATION=10',
                     'M117 HEATER DUTY WARNING',
                     'RESPOND TYPE=error MSG="WARNING: heater duty >85% without temp rise (1 min)"')
                or re.fullmatch(r'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=(?:high_count VALUE=[0-9]{1,2}|last_temp VALUE=-?[0-9]{1,3}(?:\.[0-9]+)?)', line)):
            name = 'duty_guard_check'
        elif (line == 'UPDATE_DELAYED_GCODE ID=turn_off_toolhead DURATION=60'
              or re.fullmatch(r'SET_GCODE_VARIABLE MACRO=TOOLHEAD_IDLE_STATE VARIABLE=(?:last_target VALUE=[0-9]{1,3}(?:\.[0-9]+)?|idle_count VALUE=[0-9])',line)):
            name = 'turn_off_toolhead'
        else:
            return False
        timer = self.printer.lookup_object('delayed_gcode ' + name, None)
        return getattr(timer, 'inside_timer', False) is True

    def before_line(self, line, command, depth):
        hold = getattr(getattr(self.fast,'toolhead_adapter',None),'drop_hold',None)
        if depth == 1:
            self._cancel_frame = command == 'CANCEL_PRINT'
        if hold is not None and hold.locked() is True:
            permitted = command in ('M112','CANCEL_PRINT','FAST_CANCEL','TURN_OFF_HEATERS',
                                    'M105','M114','STATUS','GET_POSITION','QUERY_ENDSTOPS',
                                    'RESTART','FIRMWARE_RESTART')
            if (hold.phase == 'preprime' and depth == 1 and command == 'TOOLHEAD_RESUME_DOCK'
                    and self.record and self.record.get('preprime') and self.available()):
                permitted = True
            if (hold.phase == 'preprime_cut' and depth > 1
                    and line == 'SAVE_GCODE_STATE NAME=PAUSE_STATE'
                    and hold.internal_lines == [line]):
                hold.internal_lines.pop()
                permitted = True
            if (hold.phase == 'contact_inspection' and depth == 1
                    and command == 'TOOLHEAD_RESUME_DOCK' and getattr(self,'record',None) and self.available()
                    and self.record.get('contact') is True):
                permitted = True
            # Only nested commands of the confirmed, mutex-owned recovery.
            if (hold.phase == 'manual_dock' and self.recovering and depth > 1
                    and self.record and self.record.get('contact') is True
                    and command in ('G1','G90','G92','M83','M104','M204','M400','RESPOND',
                        'PRINT_SENSOR_GATE','SET_GCODE_VARIABLE','FAST_CANCEL_PHASE',
                        'FAST_CANCEL_PRIME','TOOLHEAD_CHECK_DOCK_READY','TOOLHEAD_DOCK_HEAT',
                        'TOOLHEAD_WAIT_FOR_PRIME','TOOLHEAD_PRIME_COMPLETE','TOOLHEAD_VERIFY_DOCK_EXIT',
                        'RESUME_ACTION_T%d' % hold.slot,'DOCK_TOOL_%d' % hold.slot,'G28')
                    and hold.manual_checkpoint(self.reactor.monotonic())):
                if command == 'G28' and line.strip().upper() != 'G28 X Y':
                    raise self.gcode.error('Only XY homing is allowed')
                if (command == 'G1' and 'E' in line.upper()
                        and (not hold.checked_contact or not hold.a.nozzle_heater.can_extrude
                             or not (hold.a.dock_stage == 'prime' or hold.prime_verified))):
                    raise self.gcode.error('Extrusion before verified prime')
                permitted = True
            if (depth == 2 and command == 'PRINT_SENSOR_END' and line.upper() == command
                    and getattr(self, '_cancel_frame', False)):
                self._cancel_frame = False
                permitted = True
            if re.fullmatch(r'(?i)SET_HEATER_TEMPERATURE\s+HEATER=Toolhead\s+TARGET=0+(?:\.0*)?',line):
                permitted = True
            if depth == 1 and not permitted:
                if self.timer_line(line):
                    permitted = True
            if re.fullmatch(r'(?i)M(?:104|140)\s+S0+(?:\.0*)?',line):
                permitted = True
            if re.fullmatch(r'UPDATE_DELAYED_GCODE\s+ID=(?:turn_off_bed\s+DURATION=(?:3600|172800)|turn_off_extruder\s+DURATION=60)',line):
                permitted = True
            if re.fullmatch(r'SET_GCODE_VARIABLE\s+MACRO=EXT_IDLE_STATE\s+VARIABLE=(?:last_target\s+VALUE=[0-9]{1,3}(?:\.[0-9]+)?|idle_count\s+VALUE=[0-9])',line):
                permitted = True
            if hold.phase == 'resuming' and hold.resume_permit and command == 'RESTORE_GCODE_STATE':
                permitted = True
            if (hold.internal_lines and line == hold.internal_lines[0]
                    and not self.fast.requested and hold.active
                    and hold.phase == 'stopping'):
                hold.internal_lines.pop(0)
                permitted = True
            if not permitted:
                raise self.gcode.error('Tool inspection in progress')
        if depth == 1:
            self.outer_command = command if command in FILE_COMMANDS and self.fast.sd.is_cmd_from_sd() else None
            self.park_target = None
            if self.outer_command == 'CHANGE_TOOL':
                target = re.findall(r'(?i)(?:^|\s)NEXT_TOOL=([0-3])(?=\s|$)', line)
                if len(target) == 1:
                    self.park_target = int(target[0])
            if self.outer_command:
                self.record = None
        if not self.outer_command:
            return
        dock = DOCK.match(line.strip())
        if dock and self.fast.sd.current_file is not None:
            self.candidate = (depth, int(dock[1]), line)

    def begin_hold(self, slot, returned=False):
        if self.recovering_print():
            return
        now = self.reactor.monotonic()
        position = tuple(self.printer.lookup_object('toolhead').get_status(now)['position'][:3])
        move = self.printer.lookup_object('gcode_move').get_status(now)
        recovery_z = (move['position'][2], move['gcode_position'][2])
        route = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1), None)
        settings = route.get_status(now) if route is not None else {}
        loaded = self.printer.lookup_object('configfile').get_status(now)['settings']
        if (not {'retry_x', 'retry_y', 'retry_exit'} <= settings.keys()
                or loaded.get('homing_override', {}).get('axes') != 'z'
                or not loaded['stepper_x']['position_min'] <= 0 <= loaded['stepper_x']['position_max']):
            self.record = None
            return
        self.sequence += 1
        if self.recovering:
            if self.record is not None:
                self.record['position'] = position
                self.record['recovery_z'] = recovery_z
                self.record['id'] = self.sequence
                self.record['returned'] = returned
                self.record.pop('parked_clear', None)
                if self.record.get('kind') == 'pause_ready':
                    self.record['parked_clear'] = False
                    self.record['unsafe_replay'] = True
            return
        dock = self.candidate
        self.record = None
        sd = self.fast.sd
        if (dock is None or dock[1] != slot or self.fast.command_depth != dock[0] + 1
                or not sd.is_cmd_from_sd() or sd.current_file is None):
            return
        self.record = {'dock': dock[2], 'depth': dock[0], 'slot': slot, 'id': self.sequence,
                       'file': sd.current_file, 'offset': sd.get_file_position(),
                       'position': position, 'recovery_z': recovery_z, 'route': settings, 'returned': returned,
                       'continuation': [], 'sealed': False}

    def begin_park_hold(self, slot, pause_slot):
        # Only the final M400 barrier of a normal pause or an SD tool change.
        # Never replay the retract or rack travel.
        sd = self.fast.sd
        ordinary = pause_slot == slot and not sd.is_cmd_from_sd() and not sd.is_active()
        target = slot if ordinary else self.park_target
        if self.recovering or slot not in range(4) or sd.current_file is None:
            return
        if not ordinary and (target is None or slot == target
                or self.fast.command_depth != 4 or self.outer_command != 'CHANGE_TOOL'
                or not sd.is_cmd_from_sd()):
            return
        now = self.reactor.monotonic()
        def status(name):
            return self.printer.lookup_object(name).get_status(now)
        park = status('gcode_macro _TOOL_RETRY_PARK_XY_T%d' % (slot + 1))['park_exit']
        route = status('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (target + 1))
        settings = status('configfile')['settings']
        position = tuple(status('toolhead')['position'][:3])
        move = status('gcode_move')
        states = self.printer.lookup_object('gcode_move').saved_states
        if (len(park) != 4 or abs(position[0] - park[-1][0]) > .1
                or abs(position[1] - park[1][0]) > .1
                or position[0] > route['retry_exit'][2] + .1
                or settings.get('homing_override', {}).get('axes') != 'z'
                or not settings['stepper_x']['position_min'] <= 0 <= settings['stepper_x']['position_max']):
            return
        pause_context = {}
        if ordinary:
            pause_context = {k: deepcopy(status(k)) for k in (
                'gcode_macro PRINT_STATE', 'gcode_macro CHANGE_TOOL_STATE')}
            if pause_context['gcode_macro PRINT_STATE']['extruder_target'] <= 0:
                return
        keys = ('PAUSE_STATE',) if ordinary else ('S_PARK_CUR', 'PAUSE_STATE')
        self.sequence += 1
        self.record = dict(kind='pause_park' if ordinary else 'park', slot=slot, target=target,
                           id=self.sequence, file=sd.current_file, pause_context=pause_context,
                           offset=sd.file_position if ordinary else sd.get_file_position(), depth=4,
                           position=position, route=route, parked_clear=True,
                           recovery_z=(move['position'][2], move['gcode_position'][2]),
                           states=deepcopy({k: states[k] for k in keys}),
                           continuation=[], sealed=ordinary)

    def split_park_tail(self, record):
        frames = [[s.strip() for s in frame.splitlines() if s.strip() and not s.lstrip().startswith(';')]
                  for frame in record['continuation']]
        if (len(frames) != 3 or frames[0] != [
                'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked VALUE=1',
                'FAST_CANCEL_PHASE PHASE=empty TOOL=%d' % record['slot']]
                or frames[1] != ['RESTORE_GCODE_STATE NAME=S_PARK_CUR']):
            return False
        tail = frames[2]
        docks = [i for i, line in enumerate(tail) if DOCK.match(line)]
        if (len(docks) != 1 or not tail[docks[0]].startswith(
                'DOCK_TOOL_%d EXTRUDER_TEMP=' % record['target'])
                or tail[:1] != ['SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=changing VALUE=0']
                or docks[0] == len(tail) - 1):
            return False
        i = docks[0]
        record.update(prefix='\n'.join(frames[0] + frames[1] + tail[:i]), dock=tail[i],
                      continuation=['\n'.join(tail[i+1:])])
        return True

    def check_park_state(self, gcmd, record):
        tool = self.printer.lookup_object('gcode_macro TOOL_STATE').get_status(self.reactor.monotonic())
        states = self.printer.lookup_object('gcode_move').saved_states
        now = self.reactor.monotonic()
        if (not self.printer.lookup_object('pause_resume').sd_paused
                or tool['active_tool'] != record['slot']
                or bool(tool['is_parked']) != (record['kind'] in ('park_ready', 'pause_ready'))
                or tool['changing'] != int(record['kind'] == 'park')
                or any(self.printer.lookup_object(k).get_status(now) != v
                       for k, v in record['pause_context'].items())
                or any(states.get(k) != v for k, v in record['states'].items())):
            raise gcmd.error('Paused tool change state changed. Print remains paused.')

    def capture_contact(self, hold):
        # Do not destroy a sealed continuation from another recovery.
        if self.recovering or self.record or not all(
                math.isfinite(t) and t > 30. for t in hold.targets):
            return
        try:
            self.begin_print_hold(hold.slot, hold.targets)
        except Exception:
            logging.exception('Cannot certify dock route. Keeping original pause.')
            return
        if self.record is not None:
            self.record['contact'] = True
            self.fast.phase = 'dock_sensor_hold'
            self.fast.critical = True
            self.fast.message = 'Inspect contacts and park all tools before resuming'

    def confirm_contact(self, gcmd, record):
        a = self.fast.toolhead_adapter
        h = a.drop_hold
        confirmed = gcmd.get_int('CONFIRMED',0)
        opens = h.opens
        def verify():
            now = self.reactor.monotonic()
            if (record['id'] != confirmed or h.opens != opens
                    or h.phase != 'contact_inspection' or h.service_required or not h.manual_checkpoint(now)
                    or not h.eligible(now) or not h.unchanged() or h.pose != h.locked_pose(now)
                    or record['pause_state'] != h.pose[1] or record['targets'] != h.targets
                    or record['slot'] != h.slot or not self.available()
                    or self.record is not record or h.contact_returned
                    or gcmd.get_int('PARK_ATTACHED',0) or self.fast.dock_abort):
                raise gcmd.error('Contact recovery changed. Print remains paused.')
            self.require_empty(gcmd, record)
            self.check_print_pose(gcmd, record['xyz'], record['position'])
            head = h.status('toolhead',now)
            if (not all(math.isfinite(x) for x in (*record['xyz'],*record['position'],
                    head['axis_maximum'][2])) or max(record['xyz'][2],record['position'][2])+5.
                    > head['axis_maximum'][2] or head['print_time'] > head['estimated_print_time']
                    or not h.obj('toolhead').lookahead.is_empty()):
                raise gcmd.error('Unsafe recovery height or motion pending')
        verify()
        a.source.begin_link_check()
        if not a.wait_dock_link(self.fast,'disconnected',self.reactor.monotonic()+2.):
            raise gcmd.error('Park all tools and verify empty carriage')
        verify()
        h.checked_contact = h.prime_verified = h.setting = False
        h.confirmed_id = confirmed
        h.phase = 'manual_dock'
        try:
            return self.resume_print(gcmd, record)
        finally:
            h.confirmed_id = None
            h.setting = False
            if h.phase in ('manual_dock','resuming'):
                # An incomplete physical recovery is never replayable.
                h.service_required = True
                h.resume_permit = False
                h.phase = 'manual_failed'
                record['unsafe_replay'] = True
                h.cut()

    def begin_print_hold(self, slot, targets):
        sd = self.fast.sd
        pause = self.printer.lookup_object('pause_resume')
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        mover = self.printer.lookup_object('gcode_move')
        move = mover.get_status(now)
        settings = self.printer.lookup_object('configfile').get_status(now)['settings']
        state = mover.saved_states.get('PAUSE_STATE')
        if (not state or not pause.is_paused or not pause.sd_paused
                or sd.current_file is None or sd.is_active() or sd.is_cmd_from_sd()
                or slot not in range(4) or min(targets) <= 0.
                or not move['absolute_coordinates'] or set(head['homed_axes']) != set('xyz')
                or max(head['position'][2], move['position'][2]) + 5. > head['axis_maximum'][2]
                or any(abs(head['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))
                or settings.get('homing_override', {}).get('axes') != 'z'
                or 'gcode_macro resume_action_t%d' % slot not in settings):
            return
        self.sequence += 1
        self.record = {'kind': 'print', 'id': self.sequence, 'slot': slot,
                       'file': sd.current_file, 'offset': sd.file_position, 'sealed': True,
                       'position': tuple(head['position'][:3]), 'xyz': tuple(move['gcode_position'][:3]),
                       'targets': targets, 'pause_state': deepcopy(state)}
        logging.info('Toolhead print recovery saved: slot=%s offset=%s xyz=%s',
                     slot, sd.file_position, self.record['xyz'])

    def capture_tail(self, depth, line, lines):
        record = self.record
        if not self.recovering and record and not record['sealed'] and depth <= record['depth']:
            record['continuation'].append('\n'.join([line, *lines]))

    def end_frame(self):
        record = self.record
        if record and not record['sealed']:
            if (self.fast.phase == 'dock_sensor_hold' and self.fast.dock_abort
                    and (record.get('kind') != 'park' or self.split_park_tail(record))):
                record['sealed'] = True
            else:
                self.record = None
        self.candidate = None
        self.outer_command = None
        self.park_target = None

    def available(self):
        record = self.record
        if not record:
            return False
        if record.get('contact'):
            h = self.fast.toolhead_adapter.drop_hold
            if (h.phase != 'contact_inspection' or h.service_required or h.contact_returned):
                return False
        sd = self.fast.sd
        return bool(record and record['sealed'] and not record.get('unsafe_replay')
                    and not record.get('home_unverified') and not self.recovering
                    and self.fast.phase == 'dock_sensor_hold'
                    and self.fast.slot == record['slot']
                    and sd.current_file is record['file']
                    and sd.file_position == record['offset'] and not sd.is_active())

    def recovering_print(self):
        return (self.recovering and self.record is not None
                and self.record.get('kind') == 'print')

    def heaters(self):
        return (self.printer.lookup_object('extruder').get_heater(),
                self.printer.lookup_object('heater_generic Toolhead'))

    def require_hold(self, gcmd, record):
        fast = self.fast
        if (self.printer.is_shutdown() or fast.requested or fast.cleaning
                or not self.printer.lookup_object('pause_resume').is_paused
                or fast.sd.current_file is not record['file']
                or fast.sd.file_position != record['offset'] or fast.sd.is_active()):
            raise gcmd.error('Held print changed. Dock recovery stopped.')

    def require_empty(self, gcmd, record):
        self.require_hold(gcmd, record)
        if self.fast.phase != 'dock_sensor_hold':
            raise gcmd.error('Dock recovery is no longer waiting for tool confirmation.')
        now = self.reactor.monotonic()
        source = self.printer.lookup_object('toolhead_auxiliary')
        if source.get_status(now)['state'] != 'disconnected':
            raise gcmd.error('Confirm the carriage is empty and the tool is seated in its rack.')
        for heater in self.heaters():
            if heater.target_temp or heater.last_pwm_value:
                raise gcmd.error('Wait for both heater outputs to turn off before dock recovery.')

    def require_safe(self, gcmd, record, at_dock):
        self.require_empty(gcmd, record)
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        mover = self.printer.lookup_object('gcode_move')
        move = mover.get_status(now)
        # Bed mesh can change physical Z during an XY move at constant G-code Z.
        # Verify the actual position through the active transform as well.
        actual_z = mover.position_with_transform()[2]
        if record.get('home_unverified'):
            raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        if 'home_mesh' in record and record['home_mesh'] != self.mesh_state():
            raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        expected_z, expected_gcode_z = record['recovery_z']
        if (set(head['homed_axes']) != set('xyz') or not move['absolute_coordinates']
                or any(abs(head['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))
                or abs(actual_z - expected_z) > .1
                or abs(move['position'][2] - expected_z) > .1
                or abs(move['gcode_position'][2] - expected_gcode_z) > .1):
            logging.warning('Dock recovery pose check failed: axes=%s head=%s gcode=%s '
                            'untransformed_z=%s expected_z=%s expected_gcode_z=%s',
                            head['homed_axes'], head['position'][:3], move['gcode_position'][:3],
                            actual_z, expected_z, expected_gcode_z)
            raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        if not at_dock:
            return False
        x, y = record['route']['retry_x'], record['route']['retry_y']
        saved_x, saved_y, _ = record['position']
        if record.get('parked_clear'):
            if all(abs(a - b) <= .1 for a, b in zip(head['position'], record['position'])):
                return True
            raise gcmd.error('Carriage position changed after verified parking.')
        if record.get('returned'):
            if (min(abs(saved_x), abs(saved_x - 10.)) <= .1
                    and min(abs(saved_y - y), abs(saved_y - 125.)) <= .1
                    and all(abs(a - b) <= .1 for a, b in zip(head['position'], record['position']))):
                return True
            raise gcmd.error('Carriage position changed from the verified wait position.')
        if (saved_x <= record['route']['retry_exit'][2] + .1
                and all(abs(a - b) <= .1 for a, b in zip(head['position'], record['position']))):
            return True
        if abs(saved_x - x) > .1 or abs(saved_y - y) > .1:
            raise gcmd.error('The saved tool position is outside the verified dock exit.')
        current_x, current_y = head['position'][:2]
        if abs(current_x) <= .1 and abs(current_y - saved_y) <= .1:
            # The empty carriage is already clear of the rack, e.g. after G28 X.
            return True
        if any(abs(a - b) > .1 for a, b in zip(head['position'], record['position'])):
            raise gcmd.error('Carriage position changed outside the verified dock or its X0 exit. Print remains paused.')
        return False

    def mesh_state(self):
        bed = self.printer.lookup_object('bed_mesh', None)
        if bed is None or bed.z_mesh is None:
            return None
        return (bed.z_mesh, bed.fade_target, getattr(bed, 'tool_offset', 0.),
                getattr(bed, 'fade_start', None), getattr(bed, 'fade_end', None))

    def home_checkpoint(self, gcmd, record):
        # G28 X Y resets gcode_move at the new XY without moving physical Z.
        # Only our completed, synchronous home can create this checkpoint.
        state = self.mesh_state()
        head = self.printer.lookup_object('toolhead')
        mover = self.printer.lookup_object('gcode_move')
        now = self.reactor.monotonic()
        before = tuple(head.get_status(now)['position'][:3])
        old_z, old_gz = record['recovery_z']
        record['home_unverified'] = True
        self.home_xy()
        self.require_hold(gcmd, record)
        now = self.reactor.monotonic()
        status = head.get_status(now)
        pos = tuple(status['position'][:3])
        move = mover.get_status(now)
        z, gz = move['position'][2], move['gcode_position'][2]
        if (state != self.mesh_state() or set(status['homed_axes']) != set('xyz')
                or not move['absolute_coordinates']
                or abs(pos[2] - before[2]) > .01
                or abs(z - mover.position_with_transform()[2]) > .01
                or abs((z - gz) - (old_z - old_gz)) > .01
                or any(abs(pos[i] - move['gcode_position'][i]) > .1 for i in (0, 1))):
            raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        settings = self.printer.lookup_object('configfile').get_status(now)['settings']
        for axis, value in zip(('stepper_x', 'stepper_y'), pos):
            endstop = settings.get(axis, {}).get('position_endstop')
            if endstop is not None and not abs(value - endstop) <= .1:
                raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        if state is not None:
            bed = self.printer.lookup_object('bed_mesh')
            def physical(xy, logical):
                return logical + bed.fade_target + bed.get_z_factor(logical) * (
                    bed.z_mesh.calc_z(*xy[:2]) - bed.fade_target)
            target = record.get('home_target', record['recovery_z'])
            dest = physical(pos, target[0])
            if (abs(physical(before, old_z) - before[2]) > .01
                    or abs(physical(pos, z) - pos[2]) > .01
                    or not abs(dest - pos[2]) <= .5
                    or not abs(gz - target[1]) <= .5):
                raise gcmd.error('Homing or position changed. Dock recovery stopped.')
            if abs(gz - target[1]) > .00001:
                if (abs(pos[0]) > .1 or 'position_endstop' not in settings.get('stepper_y', {})
                        or not head.get_status(now)['axis_minimum'][2] <= dest <= status['axis_maximum'][2]):
                    raise gcmd.error('Homing or position changed. Dock recovery stopped.')
                record.update(home_target=target, recovery_z=(z, gz))
        elif abs(z - old_z) > .1 or abs(gz - old_gz) > .1:
            raise gcmd.error('Homing or position changed. Dock recovery stopped.')
        # Keep the verified wait point even if contact flickers after G28.
        if pos[0] <= record['route']['retry_exit'][2] + .1:
            record.update(position=pos, returned=False, parked_clear=True, home_mesh=state)
        record.pop('home_unverified')
        self.require_safe(gcmd, record, at_dock=False)
        if 'home_target' in record:
            target = record['home_target']
            if pos[0] > record['route']['retry_exit'][2] + .1:
                raise gcmd.error('Carriage position changed after verified parking.')
            logging.info('Dock recovery restoring mesh Z after XY home: %.6f -> %.6f', gz, target[1])
            record['home_unverified'] = True
            self.gcode.run_script_from_command('G1 Z%.8f F120\nM400' % target[1])
            self.require_hold(gcmd, record)
            end = tuple(head.get_status(self.reactor.monotonic())['position'][:3])
            if (state != self.mesh_state() or abs(end[2] - dest) > .01
                    or any(abs(pos[i] - end[i]) > .01 for i in (0, 1))):
                raise gcmd.error('Homing or position changed. Dock recovery stopped.')
            record.update(position=end, recovery_z=record.pop('home_target'))
            record.pop('home_unverified')
            self.require_safe(gcmd, record, at_dock=True)

    def resume_home_xy(self, gcmd):
        if (self.printer.is_shutdown() or self.fast.requested or self.fast.cleaning
                or not self.printer.lookup_object('pause_resume').is_paused):
            raise gcmd.error('The printer is not ready for resume homing.')
        source = self.printer.lookup_object('toolhead_auxiliary')
        now = self.reactor.monotonic()
        state = source.get_status(now)['state']
        if self.recovering and self.record and self.record.get('kind') == 'pause_ready':
            if state != 'disconnected':
                raise gcmd.error('Park all tools before resuming.')
            self.require_hold(gcmd, self.record)
            self.record['home_started'] = True
        if state != 'disconnected':
            tool = self.printer.lookup_object('gcode_macro TOOL_STATE').get_status(now)
            fast = self.fast
            if (state != 'connected' or fast.slot not in range(4)
                    or fast.slot != tool['active_tool']
                    or fast.phase not in ('docked', 'parking', 'empty')
                    or not fast.toolhead_adapter.park_attached_hold(gcmd, fast, allow_rack=False)):
                raise gcmd.error('Park the attached tool and verify the carriage before resuming.')
            self.gcode.run_script_from_command(
                'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked VALUE=1')
        self.home_xy()
        if self.printer.is_shutdown() or self.fast.requested or self.fast.cleaning:
            raise gcmd.error('Resume homing was interrupted.')

    def start_home(self, gcmd):
        if self.printer.is_shutdown():
            raise gcmd.error('The printer is shut down.')
        if self.fast.requested and not self.fast.cleaning:
            return  # FastCancel owns the remainder of the print-start macro.
        self.run_guarded(lambda: self.gcode.run_script_from_command('G28'), 'Print start XYZ homing')
        if self.printer.is_shutdown():
            raise gcmd.error('Print-start homing was interrupted.')

    def home_xy(self):
        self.run_guarded(lambda: self.gcode.run_script_from_command('G28 X Y\nM400'),
                         'Resume/retry XY homing')

    def run_guarded(self, action, label, *, keep_checkpoint=False):
        # Sensor, heater, motion and cancel callbacks keep running.
        deferred = {
            ('exclude_tool_guard', 'ExcludeToolGuard.flush_pending'),
            ('lugo_recovery', 'Recovery.cleanup_missing_sources'),
        }
        checkpoint = ('lugo_recovery', 'Recovery.tick')
        if not keep_checkpoint:
            deferred.add(checkpoint)
        monitored = deferred | {
            checkpoint,
            ('paused_tool_service', 'PausedToolService.watchdog'),
            ('webhooks', 'QueryStatusHelper._do_query'),
            ('print_sensor', 'PrintSensor.tick'),
            ('detachable_heater_sensor', 'DetachableHeaterSensor.watchdog'),
            ('temperature_toolhead_sensor', 'TemperatureToolheadSensor.poll'),
        }
        samples = {}
        wrapped = []
        active = True

        def profile(callback, key):
            name = key[1]
            row = samples[name] = dict(calls=0, deferred=0, max_ms=0., max_dispatch_ms=0.)

            @wraps(callback)  # A nested retry home must still recognize the original timer.
            def measured(eventtime):
                if not active:
                    return callback(eventtime)
                start = self.reactor.monotonic()
                row['max_dispatch_ms'] = max(row['max_dispatch_ms'], (start - eventtime) * 1000.)
                if key in deferred:
                    row['deferred'] += 1
                    return start + .25
                row['calls'] += 1
                try:
                    return callback(eventtime)
                finally:
                    row['max_ms'] = max(row['max_ms'], (self.reactor.monotonic() - start) * 1000.)

            return measured

        try:
            for timer in getattr(self.reactor, '_timers', ()):
                callback = getattr(timer, 'callback', None)
                module = getattr(callback, '__module__', None)
                name = getattr(callback, '__qualname__', None)
                if not isinstance(module, str) or not isinstance(name, str):
                    continue
                key = (module.rsplit('.', 1)[-1], name)
                if key in monitored:
                    wrapper = profile(callback, key)
                    timer.callback = wrapper
                    wrapped.append((timer, callback, wrapper))
            return action()
        finally:
            active = False
            for timer, callback, wrapper in wrapped:
                if timer.callback is wrapper:
                    timer.callback = callback
            if samples:
                logging.info('%s callback timing: %s', label, samples)

    def resume(self, gcmd):
        record = self.record
        if not record or not record.get('preprime'):
            return self._resume(gcmd)
        fast = self.fast
        a = fast.toolhead_adapter
        h = a.drop_hold
        token = gcmd.get_int('CONFIRMED', 0)

        def verify():
            now = self.reactor.monotonic()
            if (not self.available() or token != record['id'] or self.record is not record
                    or h.phase != 'preprime' or not h.pre_empty or a.failed or a.dock_pending
                    or gcmd.get_int('PARK_ATTACHED', 0) or fast.slot != h.slot
                    or not h.outputs_off() or h.pre_pose != h.preprime_pose(now)
                    or fast.sd.next_file_position != h.pre_offset
                    or not self.printer.lookup_object('pause_resume').sd_paused
                    or a.context(now)[1:] != ('paused', h.name, False)
                    or not 0 <= now-a.source.last <= .35):
                raise gcmd.error('No recoverable dock pause. Confirm the tool is parked before retrying.')
            self.require_safe(gcmd, record, at_dock=True)

        verify()
        a.source.begin_link_check()
        if not a.wait_dock_link(fast, 'disconnected', self.reactor.monotonic() + 2.):
            raise gcmd.error('Empty carriage could not be verified. Print remains paused.')
        verify()
        # Only the already-confirmed, mutex-owned command can run the route.
        h.phase = 'preprime_retry'
        h.prime_verified = h.resume_permit = False
        try:
            self._resume(gcmd)
            if (h.resume_permit or self.record is not None or not fast.sd.is_active()
                    or self.printer.lookup_object('pause_resume').is_paused):
                raise gcmd.error('Dock recovery did not finish. Inspect the tool before retrying.')
            h.phase = 'idle'
        finally:
            h.resume_permit = False
            if h.phase == 'preprime_retry':
                fast.sd.must_pause_work = True
                h.phase = 'preprime'
                record['unsafe_replay'] = True
                fast.phase, fast.critical = 'dock_sensor_hold', True
                try:
                    h.cut()
                    if not h.outputs_off():
                        h.stop('verification failed')
                except Exception:
                    a.fault('Tool contact inspection stopped: verification failed')
                    raise

    def _resume(self, gcmd):
        if not self.available() or gcmd.get_int('CONFIRMED', 0) != self.record['id']:
            raise gcmd.error('No recoverable dock pause. Confirm the tool is parked before retrying.')
        record = self.record
        service = self.printer.lookup_object('paused_tool_service', None)
        if service and service.get_status(self.reactor.monotonic())['blocks_resume']:
            raise gcmd.error('Park the service tool before resuming.')
        if record.get('contact'):
            return self.confirm_contact(gcmd,record)
        if record.get('kind') in ('park', 'pause_park', 'park_ready', 'pause_ready'):
            self.check_park_state(gcmd, record)
            if gcmd.get_int('PARK_ATTACHED', 0):
                raise gcmd.error('Park all tools manually before resuming this tool change.')
            self.require_safe(gcmd, record, at_dock=True)
            adapter = self.fast.toolhead_adapter
            adapter.source.begin_link_check()
            if not adapter.wait_dock_link(self.fast, 'disconnected', self.reactor.monotonic() + 2.):
                raise gcmd.error('Empty carriage could not be verified. Print remains paused.')
            self.check_park_state(gcmd, record)
        if gcmd.get_int('PARK_ATTACHED', 0) == 1:
            if record.get('kind') == 'print':
                if not self.park_print_hold(gcmd):
                    raise gcmd.error('Parking could not be verified. Check the tool and keep the print paused.')
            else:
                self.park_dock_hold(gcmd, record)
        if record.get('kind') == 'print':
            return self.resume_print(gcmd, record)
        already_clear = self.require_safe(gcmd, record, at_dock=True)
        fast = self.fast
        run = self.gcode.run_script_from_command
        if record.get('kind') in ('pause_park', 'pause_ready'):
            # The original PAUSE_STATE points to the part, not the rack.
            # Let the normal RESUME macro perform its own XY home and reheat.
            self.recovering = True
            try:
                run('SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked VALUE=1\n'
                    'FAST_CANCEL_PHASE PHASE=empty TOOL=%d' % record['slot'])
                record['kind'] = 'pause_ready'
                self.require_hold(gcmd, record)
                if fast.phase != 'empty' or fast.dock_abort:
                    raise gcmd.error('Parking did not complete.')
                if self.printer.lookup_object('toolhead_auxiliary').get_status(
                        self.reactor.monotonic())['state'] != 'disconnected':
                    raise gcmd.error('Park all tools before resuming.')
                run('RESUME')
                if not self.printer.lookup_object('pause_resume').is_paused:
                    self.record = None
            except Exception:
                record['unsafe_replay'] = bool(record.get('unsafe_replay') or record.get('home_started'))
                self.sequence += 1
                record['id'] = self.sequence
                if not (fast.requested or fast.cleaning or self.printer.is_shutdown()):
                    fast.phase, fast.critical = 'dock_sensor_hold', True
                    for heater in self.heaters():
                        heater.set_temp(0.)
                raise
            finally:
                self.recovering = False
            return
        temps = self.printer.lookup_object('lugo_tool_temperature')
        self.recovering = True
        temps.depth += 1
        temps.changing += 1
        started_dock = False
        try:
            run('SAVE_GCODE_STATE NAME=LUGO_DOCK_RECOVERY')
            retreat = () if already_clear else tuple(
                'G1 X%g F%d' % step for step in rack_exit_steps(record['route']))
            for command in retreat:
                self.require_safe(gcmd, record, at_dock=False)
                run(command + '\nM400')
            self.require_safe(gcmd, record, at_dock=False)
            self.home_checkpoint(gcmd, record)
            run('RESTORE_GCODE_STATE NAME=LUGO_DOCK_RECOVERY MOVE=0')
            if record.get('kind') == 'park':
                self.check_park_state(gcmd, record)
                self.require_safe(gcmd, record, at_dock=False)
                started_dock = True
                run(record['prefix'])
                if fast.dock_abort or fast.requested or self.printer.is_shutdown():
                    return
                if fast.phase != 'empty':
                    raise gcmd.error('Parking did not complete.')
                record['kind'] = 'park_ready'
                started_dock = False
            if record.get('kind') == 'park_ready':
                self.require_hold(gcmd, record)
                if self.printer.lookup_object('toolhead_auxiliary').get_status(
                        self.reactor.monotonic())['state'] != 'disconnected':
                    raise gcmd.error('Check the empty carriage before docking.')
                record.update(kind='park_dock', slot=record['target'], parked_clear=False)
            started_dock = True
            # The original dock already performed its E0.2 nudge.
            run(record['dock'] + (' CONTACT_REDOCK=1' if record.get('preprime') else ''))
            if fast.dock_abort or fast.requested or self.printer.is_shutdown():
                return
            if fast.phase != 'docked' or fast.slot != record['slot']:
                raise gcmd.error('The tool did not finish docking.')
            if record.get('kind') == 'park_dock' or record.get('preprime'):
                self.require_redocked(gcmd, record)
            for script in record['continuation']:
                run(script)
                if fast.dock_abort or fast.requested or self.printer.is_shutdown():
                    return
            run('M400')
            if fast.requested or self.printer.is_shutdown():
                return
            # Resume the SD file after the interrupted command without moving
            # back to the original pause point, which is inside the dock.
            if record.get('kind') == 'park_dock' or record.get('preprime'):
                self.require_redocked(gcmd, record)
            if record.get('preprime'):
                fast.toolhead_adapter.drop_hold.resume_permit = True
            run('SAVE_GCODE_STATE NAME=PAUSE_STATE\nBASE_RESUME')
        except Exception:
            if started_dock:
                # Retain the evidence, but never blindly repeat a partial prime.
                record['unsafe_replay'] = True
            if not self.printer.is_shutdown():
                fast.phase = 'dock_sensor_hold'
                fast.critical = True
                fast.message = 'Dock recovery did not finish. Inspect the tool before retrying.'
                for heater in self.heaters():
                    heater.set_temp(0.)
                if not started_dock:
                    try:
                        self.require_safe(gcmd, record, at_dock=False)
                        now = self.reactor.monotonic()
                        position = self.printer.lookup_object('toolhead').get_status(now)['position'][:3]
                        if position[0] > record['route']['retry_exit'][2] + .1:
                            self.require_safe(gcmd, record, at_dock=True)
                        else:
                            record.update(position=tuple(position), returned=False, parked_clear=True)
                        self.sequence += 1
                        record['id'] = self.sequence
                    except self.gcode.error:
                        # A temporary contact or heater veto may clear. Every
                        # retry revalidates file, pose, sensor and both outputs.
                        self.sequence += 1
                        record['id'] = self.sequence
            logging.exception('Dock recovery did not finish')
            raise
        else:
            if fast.phase != 'dock_sensor_hold' and not fast.dock_abort:
                self.record = None
        finally:
            temps.depth -= 1
            temps.changing -= 1
            self.recovering = False

    def park_dock_hold(self, gcmd, record):
        self.require_hold(gcmd, record)
        self.check_print_pose(gcmd, physical=record['position'])
        if self.heaters()[0].target_temp or self.heaters()[1].target_temp:
            raise gcmd.error('Turn off the nozzle and toolhead heaters before parking.')
        adapter = self.fast.toolhead_adapter
        parked = False
        try:
            parked = adapter.park_attached_hold(gcmd, self.fast)
        except self.gcode.error:
            logging.exception('Dock recovery parking failed; checking the return path')
        record['returned'] = adapter.fault_wait_position(self.fast, parked=parked)
        if not parked and not record['returned']:
            raise gcmd.error('Parking could not be verified. Check the tool and keep the print paused.')
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        record['parked_clear'] = parked
        record['position'] = tuple(head['position'][:3])
        record['recovery_z'] = (move['position'][2], move['gcode_position'][2])
        if not parked:
            raise gcmd.error('Parking could not be verified. Check the tool and keep the print paused.')

    def park_print_hold(self, gcmd, return_on_failure=False):
        record = self.record
        if not record or record.get('kind') != 'print':
            return False
        adapter = self.fast.toolhead_adapter
        attached = adapter.wait_dock_link(self.fast, 'connected')
        if (any(heater.target_temp for heater in self.heaters())
                or (not attached and not return_on_failure)):
            return False
        safe_z = record['xyz'][2] + 5.
        xyz, position = record.get('retry_pose', (record['xyz'], record['position']))
        self.require_hold(gcmd, record)
        self.check_print_pose(gcmd, xyz, position)
        if abs(xyz[2] - safe_z) > .1:
            self.gcode.run_script_from_command('G1 Z%.9f F3000\nM400' % safe_z)
        try:
            self.require_hold(gcmd, record)
            self.check_print_pose(gcmd, (*xyz[:2], safe_z))
            parked = False
            try:
                parked = attached and adapter.park_attached_hold(gcmd, self.fast)
            except self.gcode.error:
                logging.exception('Print recovery parking failed; checking the return path')
            if parked or attached or return_on_failure:
                adapter.fault_wait_position(self.fast, parked=parked)
        finally:
            self.save_print_retry_pose(gcmd, record, safe_z)
        return parked

    def check_print_pose(self, gcmd, xyz=None, physical=None):
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        mover = self.printer.lookup_object('gcode_move')
        move = mover.get_status(now)
        if (set(head['homed_axes']) != set('xyz') or not move['absolute_coordinates']
                or any(abs(head['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))
                or abs(mover.position_with_transform()[2] - move['position'][2]) > .1
                or (xyz is not None and any(abs(a - b) > .1 for a, b in
                                            zip(xyz, move['gcode_position'])))
                or (physical is not None and any(abs(a - b) > .1 for a, b in
                                                 zip(physical, head['position'])))):
            raise gcmd.error('Homing or position changed. Print recovery stopped.')

    def require_redocked(self, gcmd, record):
        self.require_hold(gcmd, record)
        now = self.reactor.monotonic()
        source = self.printer.lookup_object('toolhead_auxiliary')
        tool = self.printer.lookup_object('gcode_macro TOOL_STATE').get_status(now)
        if (self.fast.dock_abort or self.fast.phase != 'docked' or self.fast.slot != record['slot']
                or tool['active_tool'] != record['slot'] or tool['is_parked']
                or source.get_status(now)['state'] != 'connected'):
            raise gcmd.error('The tool did not finish docking. Print recovery stopped.')
        if record.get('preprime'):
            a = self.fast.toolhead_adapter
            n, aux = self.heaters()
            if (not a.drop_hold.prime_verified or a.failed or not n.can_extrude
                    or a.dock_stage is not None or a.dock_open_until is not None
                    or not n.target_temp > 0 or not aux.target_temp > 0
                    or not 0 <= now-source.last <= .35 or not a.wait_dock_link(self.fast, 'connected')
                    or not abs(n.get_temp(now)[0]-n.target_temp) <= 5.
                    or not abs(source.get_status(now)['temperature']-aux.target_temp) <= source.prime_temperature_margin):
                raise gcmd.error('Recovered tool or prime not ready')
        if record.get('contact'):
            h = self.fast.toolhead_adapter.drop_hold
            n, aux = self.heaters()
            t = source.get_status(now)['temperature']
            if (not h.manual_checkpoint(now) or not h.checked_contact or not h.prime_verified
                    or not n.can_extrude or h.a.valid_samples < 9 or not math.isfinite(t)
                    or abs(n.get_temp(now)[0]-h.targets[0]) > 5.
                    or not math.isfinite(n.get_temp(now)[0])
                    or abs(t-h.targets[1]) > h.a.source.prime_temperature_margin
                    or abs(n.target_temp-h.targets[0]) > .01
                    or abs(aux.target_temp-h.targets[1]) > .51):
                raise gcmd.error('Recovered tool or prime not ready')
        return tool

    def resume_print(self, gcmd, record):
        self.require_empty(gcmd, record)
        start_xyz, start_position = record.get('retry_pose', (record['xyz'], record['position']))
        self.check_print_pose(gcmd, start_xyz, start_position)
        run = self.gcode.run_script_from_command
        temps = self.printer.lookup_object('lugo_tool_temperature')
        mover = self.printer.lookup_object('gcode_move')
        nozzle, auxiliary = self.heaters()
        nozzle_target, auxiliary_target = record['targets']
        x, y, z = record['xyz']
        safe_z = z + 5.
        manual = record.get('contact', False)
        can_retry = not manual
        self.recovering = True
        temps.depth += 1
        temps.changing += 1
        try:
            if abs(start_xyz[2] - safe_z) > .1:
                run('G1 Z%.9f F1000\nM400' % safe_z)
            self.require_empty(gcmd, record)
            self.check_print_pose(gcmd, (*start_xyz[:2], safe_z))
            for retreat in record.get('retry_retreat', ()):
                run(retreat + '\nM400')
                self.require_empty(gcmd, record)
                self.check_print_pose(gcmd)
                if abs(mover.get_status(self.reactor.monotonic())['gcode_position'][2] - safe_z) > .1:
                    raise gcmd.error('Safe Z height changed during dock retreat.')
            self.home_xy()
            self.require_empty(gcmd, record)
            self.check_print_pose(gcmd)
            now = self.reactor.monotonic()
            if abs(mover.get_status(now)['gcode_position'][2] - safe_z) > .1:
                raise gcmd.error('Safe Z height changed during XY homing.')
            if not manual:
                nozzle.set_temp(nozzle_target)
            run(('RESUME_ACTION_T%d TEMP=%d PRIME=0 RECOVERY_NOZZLE_TARGET=%.3f RECOVERY_TRAVEL=1'
                % (record['slot'], round(auxiliary_target), nozzle_target))
                + (' CONTACT_REDOCK=1' if manual else ''))
            tool = self.require_redocked(gcmd, record)
            nozzle.set_temp(nozzle_target)
            auxiliary.set_temp(auxiliary_target)
            now = self.reactor.monotonic()
            settings = self.printer.lookup_object('configfile').get_status(now)['settings']
            old_accel = self.printer.lookup_object('toolhead').get_status(now)['max_accel']
            run('M204 S%g' % min(10000., settings['printer']['max_accel']))
            try:
                run('G90\nG1 X%.9f Y%.9f F60000\nM400' % (x, y))
            finally:
                if not self.printer.is_shutdown():
                    run('M204 S%g' % old_accel)
            run('TOOLHEAD_VERIFY_DOCK_EXIT RECOVERY_RETURN=1')
            self.require_redocked(gcmd, record)
            self.check_print_pose(gcmd, (x, y, safe_z))
            run('G1 Z%.9f F3000\nM400' % z)
            self.require_redocked(gcmd, record)
            self.check_print_pose(gcmd, record['xyz'], record['position'])
            speed = tool['tc_deretract_speed'] or tool['toolchange_retract_speed']
            length = tool['toolchange_retract'] + tool['tc_deretract_extra']
            # Never repeat extrusion when we cannot tell whether it completed.
            can_retry = False
            run('M83\nG1 E%.9f F%.9f\nM400' % (length, speed * 60.))
            self.require_redocked(gcmd, record)
            mover.saved_states['PAUSE_STATE'] = record['pause_state']
            if manual:
                h = self.fast.toolhead_adapter.drop_hold
                run('PRINT_SENSOR_GATE ENABLE=1')
                self.require_redocked(gcmd, record)
                self.check_print_pose(gcmd, record['xyz'], record['position'])
                h.setting = False
                h.phase = 'resuming'
                h.resume_once(self.gcode.create_gcode_command('RESUME','RESUME',{}))
                if h.pause.is_paused or not h.sd.is_active():
                    raise gcmd.error('Resume not confirmed')
                h.phase = 'resumed'
                h.active = False
            else:
                run('PRINT_SENSOR_GATE ENABLE=1\nBASE_RESUME')
            self.record = None
        except Exception:
            record['unsafe_replay'] = True
            if not self.printer.is_shutdown():
                nozzle.set_temp(0.)
                auxiliary.set_temp(0.)
                self.fast.phase = 'dock_sensor_hold'
                self.fast.critical = True
                if can_retry:
                    adapter = self.fast.toolhead_adapter
                    try:
                        self.check_print_pose(gcmd)
                        now = self.reactor.monotonic()
                        xyz = mover.get_status(now)['gcode_position']
                        if abs(xyz[2] - safe_z) <= .1:
                            adapter.fault_wait_position(self.fast)
                    except self.gcode.error:
                        logging.exception('Recovery could not return to the wait position')
                    if self.save_print_retry_pose(gcmd, record, safe_z):
                        record.pop('unsafe_replay', None)
                        self.record = record
            logging.exception('Toolhead print recovery stopped')
            raise
        finally:
            temps.depth -= 1
            temps.changing -= 1
            self.recovering = False

    def save_print_retry_pose(self, gcmd, record, safe_z):
        try:
            self.require_hold(gcmd, record)
            self.gcode.run_script_from_command('M400')
            self.require_hold(gcmd, record)
            self.check_print_pose(gcmd)
        except self.gcode.error:
            return False
        now = self.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        xyz = tuple(move['gcode_position'][:3])
        if (abs(xyz[2] - safe_z) > .1 and
                any(abs(a - b) > .1 for a, b in zip(xyz, record['xyz']))):
            return False
        route = self.printer.lookup_object(
            'gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (record['slot'] + 1), None)
        if route is None:
            return False
        route = route.get_status(now)
        clear_x = route['retry_exit'][2]
        retreat = ()
        if xyz[0] > clear_x + .1:
            if abs(xyz[0] - route['retry_x']) > .1 or abs(xyz[1] - route['retry_y']) > .1:
                return False
            retreat = tuple('G1 X%g F%d' % step for step in rack_exit_steps(route))
        record['retry_pose'] = (xyz, tuple(head['position'][:3]))
        record['retry_retreat'] = retreat
        self.sequence += 1
        record['id'] = self.sequence
        self.fast.slot = record['slot']
        logging.info('Toolhead print recovery paused again: offset=%s print_xyz=%s retry_xyz=%s',
                     record['offset'], record['xyz'], xyz)
        return True

    def require_empty_carriage_for_dock(self, gcmd, record):
        self.require_hold(gcmd, record)
        source = self.printer.lookup_object('toolhead_auxiliary')
        if (self.fast.phase != 'dock_sensor_hold'
                or self.fast.dock_abort
                or source.get_status(self.reactor.monotonic())['state'] != 'disconnected'
                or self.heaters()[1].target_temp or self.heaters()[1].last_pwm_value):
            raise gcmd.error('Empty carriage or auxiliary heater state changed before docking.')
