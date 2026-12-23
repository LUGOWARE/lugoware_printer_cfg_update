import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'maintenance'))
sys.path.insert(0, str(ROOT/'maintenance/toolhead_variant'))
from install_toolhead_variant import patch_ui
from lugo_dock_recovery import DockRecovery


def fast_class():
    import json
    source = ROOT/'maintenance/fast_cancel.py'
    ui = ROOT/'maintenance/toolhead_variant/ui_patches.json'
    edits = json.loads(ui.read_text(encoding='utf8'))['klipper/klippy/extras/fast_cancel.py']
    code = patch_ui(source.read_text(encoding='utf8'), edits, 'toolhead')
    scope = {'DockRecovery': DockRecovery}
    exec(compile(code.replace('from .lugo_dock_recovery import DockRecovery\n', ''),
                 str(source), 'exec'), scope)
    return scope['FastCancel']


class DockRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.pose = [367.5, 178.5, 4., 100.]
        self.mesh_z = 0.
        self.route = {'retry_x': 367.5, 'retry_y': 178.5, 'retry_exit': (366., 361., 334.5)}
        self.settings = {'printer': {'max_accel': 8500}, 'homing_override': {'axes': 'z'},
                         'stepper_x': {'position_min': 0, 'position_max': 381}}
        self.sensor = 'disconnected'
        self.trace = []
        self.heater = NS(target_temp=0., last_pwm_value=0.)
        self.temps = NS(depth=0, changing=0)
        self.file = object()
        self.sd = NS(current_file=self.file, file_position=10, get_file_position=lambda: 20,
                     is_active=lambda: self.from_sd, is_cmd_from_sd=lambda: self.from_sd)
        self.from_sd = True
        self.registered = {}
        self.gcode = NS(register_command=self.registered.__setitem__,
                        run_script_from_command=self.execute, error=ValueError)
        self.pause = NS(is_paused=True)
        objs = {
            'toolhead': NS(get_status=lambda t: {
                'position': [*self.pose[:2], self.pose[2] + self.mesh_z, self.pose[3]],
                'homed_axes': 'xyz', 'axis_maximum': (381, 260, 370), 'max_accel': 2000}),
            'gcode_move': NS(get_status=lambda t: {'absolute_coordinates': True,
                                                  'gcode_position': self.pose, 'position': self.pose},
                             position_with_transform=lambda: self.pose,
                             saved_states={'PAUSE_STATE': {'last_position': self.pose.copy()}}),
            'toolhead_auxiliary': NS(get_status=lambda t: {'state': self.sensor}),
            'pause_resume': self.pause,
            'configfile': NS(get_status=lambda t: {'settings': self.settings}),
            'gcode_macro _TOOL_RETRY_DOCK_XY_T2': NS(get_status=lambda t: self.route),
            'lugo_tool_temperature': self.temps,
            'heater_generic Toolhead': self.heater,
            'extruder': NS(get_heater=lambda: self.heater),
        }
        self.printer = NS(lookup_object=objs.get, is_shutdown=lambda: False)
        cls = fast_class()
        self.fast = cls.__new__(cls)
        self.fast.__dict__.update(sd=self.sd, printer=self.printer, gcode=self.gcode,
                                  reactor=NS(monotonic=lambda: 0.), command_depth=0,
                                  dock_abort=False, requested=False, cleaning=False,
                                  phase='docking', slot=1, critical=True, inline_prime_skip=False)
        self.rec = self.fast.dock_recovery = DockRecovery(self.fast)
        self.fast.process = self.process
        self.command = NS(get_int=lambda name, default: 1 if name == 'CONFIRMED' else default,
                          error=ValueError)
        self.fail_again = False

    def process(self, commands, need_ack):
        for line in commands:
            self.trace.append(line)
            if line == 'CHANGE_TOOL NEXT_TOOL=1':
                self.fast.process_commands(['DOCK_TOOL_1 EXTRUDER_TEMP=225', 'RESTORE_SPEED', 'ENABLE_SENSOR'])
            elif line == 'START_PRINT':
                self.fast.process_commands(['CHANGE_TOOL NEXT_TOOL=1', 'MESH_AUDIT'])
            elif line.startswith('DOCK_TOOL_1 '):
                self.fast.phase = 'docking'
                self.fast.process_commands(['PRE_DOCK', 'CHECK', 'HEAT', 'PRIME'])
            elif line == 'CHECK':
                if self.from_sd or self.fail_again:
                    self.pose[:3] = [self.route.get('retry_x', 367.5), 178.5, 4.]
                    self.rec.begin_hold(1)
                    self.fast.phase = 'dock_sensor_hold'
                    self.fast.dock_abort = True
                else:
                    self.fast.phase = 'docked'

    def execute(self, script):
        self.fast.process_commands(script.splitlines())

    def hold(self, line='CHANGE_TOOL NEXT_TOOL=1'):
        self.fast.process_commands([line])
        self.assertNotIn('HEAT', self.trace)
        self.assertNotIn('RESTORE_SPEED', self.trace)
        self.from_sd = False
        self.sd.file_position = 20
        self.assertTrue(self.rec.available())
        self.trace.clear()

    def paused_park(self, old=3, target=1, exit_x=334., corrupt=False):
        from detachable_heater_sensor import DetachableHeaterSensor
        self.pause.sd_paused = True
        self.pause.cmd_PAUSE = lambda cmd: None
        park_y = 236.5 - 70 * old
        self.route.update(retry_y=248.5 - 70 * target, retry_x=exit_x + 33.5,
                          retry_exit=(exit_x+32., exit_x+27., exit_x+.5))
        self.pose[:3] = [exit_x, park_y, 96.485]
        self.tool = dict(active_tool=old, changing=1, is_parked=0)
        mover = self.printer.lookup_object('gcode_move')
        mover.saved_states.update(S_PARK_CUR={'last_position': self.pose.copy()},
                                  PAUSE_STATE={'last_position': self.pose.copy()})
        route = dict(park_exit=((exit_x+39.5,3000),(park_y,3000),(exit_x+28.,5000),(exit_x,10000)))
        objects = {'fast_cancel': self.fast, 'gcode_macro TOOL_STATE': NS(get_status=lambda t: self.tool),
                   'gcode_macro _TOOL_RETRY_PARK_XY_T%d' % (old+1): NS(get_status=lambda t: route),
                   'gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (target+1): NS(get_status=lambda t: self.route)}
        lookup = self.printer.lookup_object
        self.printer.lookup_object = lambda key, default=None: objects.get(key, lookup(key, default))
        adapter = DetachableHeaterSensor.__new__(DetachableHeaterSensor)
        adapter.printer = self.printer
        adapter.heater = NS(set_temp=lambda t: None)
        self.heater.set_temp = lambda t: None
        adapter.source = NS(begin_link_check=lambda: None, reactor=self.fast.reactor)
        adapter.wait_dock_link = lambda *args: False
        adapter.show_tool_fault = lambda *args: None
        self.fast.toolhead_adapter = adapter
        def process(commands, ack):
            for line in commands:
                self.trace.append(line)
                if line == 'YES':
                    self.rec.resume(self.command)
                elif line.startswith('CHANGE_TOOL '):
                    self.fast.process_commands(['PARK_CURRENT NEXT_TEMP=250',
                        'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=changing VALUE=0',
                        'DOCK_TOOL_%d EXTRUDER_TEMP=250' % (0 if corrupt else target), 'RETURN_TO_PART'])
                elif line.startswith('PARK_CURRENT '):
                    self.fast.process_commands(['PARK_TOOL_%d NEXT_TEMP=250' % old,
                                                'RESTORE_GCODE_STATE NAME=S_PARK_CUR'])
                elif line.startswith('PARK_TOOL_'):
                    self.fast.phase, self.fast.slot = 'parking', old
                    self.fast.process_commands(['M400','TOOLHEAD_CHECK_PARKED',
                        'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked VALUE=1',
                        'FAST_CANCEL_PHASE PHASE=empty TOOL=%d' % old])
                elif line == 'TOOLHEAD_CHECK_PARKED':
                    adapter.check_park_complete(self.command)
                elif line.startswith('FAST_CANCEL_PHASE'):
                    self.fast.phase = 'empty'
                elif line.startswith('DOCK_TOOL_'):
                    self.fast.phase, self.fast.slot = 'docked', target
                    self.tool.update(active_tool=target, changing=0, is_parked=0)
                    self.sensor = 'connected'
                    if self.fail_again:
                        self.rec.begin_hold(target)
                        self.fast.phase, self.fast.dock_abort = 'dock_sensor_hold', True
        self.fast.process = process
        self.execute('CHANGE_TOOL NEXT_TOOL=%d TEMP=250' % target)
        adapter.wait_dock_link = lambda fast, expected, deadline: self.sensor == expected
        self.assertNotIn('RETURN_TO_PART', self.trace)
        self.from_sd = False
        self.sd.file_position = 20
        self.trace.clear()

    def test_park_failure_resumes_only_unfinished_toolchange(self):
        for old in range(4):
            for target in range(4):
                if old == target:
                    continue
                with self.subTest(old=old, target=target):
                    self.setUp()
                    self.paused_park(old, target, 334. if old == 3 else 230.)
                    self.assertTrue(self.rec.available())
                    self.rec.resume(self.command)
                    dock = 'DOCK_TOOL_%d EXTRUDER_TEMP=250' % target
                    self.assertLess(self.trace.index('G28 X Y'), self.trace.index(dock))
                    self.assertLess(self.trace.index(dock), self.trace.index('RETURN_TO_PART'))
                    self.assertEqual(self.trace.count('BASE_RESUME'), 1)
                    self.assertFalse(any(s.startswith('PARK_') for s in self.trace))
                    with self.assertRaises(ValueError):
                        self.rec.resume(self.command)

    def test_park_hold_blocks_stale_or_unsafe_resume(self):
        for fault in ('file','position','heater','sensor','cancel','slot','state','corrupt','sd'):
            with self.subTest(fault=fault):
                self.setUp()
                self.paused_park(corrupt=fault == 'corrupt')
                if fault == 'file': self.sd.current_file = object()
                if fault == 'position': self.pose[2] += 1
                if fault == 'heater': self.heater.last_pwm_value = .1
                if fault == 'sensor': self.sensor = 'checking'
                if fault == 'cancel': self.fast.requested = True
                if fault == 'slot': self.tool['active_tool'] = 0
                if fault == 'state': self.printer.lookup_object('gcode_move').saved_states.clear()
                if fault == 'sd': self.pause.sd_paused = False
                with self.assertRaises(ValueError):
                    self.rec.resume(self.command)
                self.assertFalse(self.trace)

    def test_manual_pause_failed_park_preserves_original_pause_state(self):
        self.paused_park()
        adapter = self.fast.toolhead_adapter
        self.fast.slot, self.fast.phase = 3, 'parking'
        self.rec.record = None
        self.tool['changing'] = 0
        self.printer.lookup_object('gcode_move').saved_states.pop('S_PARK_CUR')
        lookup = self.printer.lookup_object
        extra = {'gcode_macro PRINT_STATE': NS(get_status=lambda t: dict(extruder_target=220)),
                 'gcode_macro _TOOL_RETRY_DOCK_XY_T4': NS(get_status=lambda t: self.route),
                 'gcode_macro CHANGE_TOOL_STATE': NS(get_status=lambda t: dict(last_z=91.485))}
        self.printer.lookup_object = lambda k, default=None: extra.get(k, lookup(k, default))
        adapter.source.gcode = self.gcode
        adapter.wait_dock_link = lambda *args: False
        cmd = NS(get_int=lambda *a, **kw: 3)
        adapter.pause_park(cmd)
        adapter.wait_dock_link = lambda *args: True
        self.assertTrue(self.rec.available())
        self.command.get_int = lambda k, default: self.rec.sequence if k == 'CONFIRMED' else default
        self.trace.clear()
        self.rec.resume(self.command)
        self.assertEqual(self.trace[-1], 'RESUME')
        self.assertNotIn('BASE_RESUME', self.trace)

    def test_fresh_carriage_check_can_veto_resume(self):
        self.paused_park()
        self.fast.toolhead_adapter.wait_dock_link = lambda *args: False
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.assertFalse(self.trace)

    def test_park_contact_returns_after_home_and_prefix(self):
        for moment in ('home', 'prefix'):
            with self.subTest(moment=moment):
                self.setUp()
                self.paused_park()
                original = self.gcode.run_script_from_command
                def run(script):
                    original(script)
                    if script.startswith('G28'):
                        self.pose[:2] = [0., 0.]
                        if moment == 'home':
                            self.sensor = 'connected'
                    if 'S_PARK_CUR' in script:
                        self.tool.update(is_parked=1, changing=0)
                        if moment == 'prefix':
                            self.sensor = 'checking'
                self.gcode.run_script_from_command = run
                with self.assertRaises(ValueError):
                    self.rec.resume(self.command)
                self.assertTrue(self.rec.available())
                self.assertNotIn('BASE_RESUME', self.trace)
                self.sensor = 'disconnected'
                self.gcode.run_script_from_command = original
                self.command.get_int = lambda k,d: self.rec.sequence if k == 'CONFIRMED' else d
                self.rec.resume(self.command)
                self.assertEqual(self.trace.count('RESTORE_GCODE_STATE NAME=S_PARK_CUR'), 1)
                self.assertEqual(self.trace.count('BASE_RESUME'), 1)

    def test_park_then_failed_dock_never_returns_to_print(self):
        self.paused_park()
        self.fail_again = True
        self.execute('YES')
        self.assertNotIn('BASE_RESUME', self.trace)
        self.assertNotIn('RETURN_TO_PART', self.trace)
        self.assertTrue(self.rec.available())
        self.assertEqual(self.rec.record['slot'], 1)

    def test_print_retry_reuses_clearance_and_restores_original_z(self):
        from unittest.mock import Mock

        self.from_sd = False
        self.pause.sd_paused = True
        self.pose[:3] = [25., 120., 4.]
        self.settings['gcode_macro resume_action_t1'] = {}
        self.heater.set_temp = lambda target: setattr(self.heater, 'target_temp', target)
        self.rec.begin_print_hold(1, (250., 250.))
        record = self.rec.record
        self.fast.phase = 'dock_sensor_hold'
        self.rec.home_xy = Mock()
        self.fast.toolhead_adapter = NS(fault_wait_position=Mock(return_value=True))
        self.rec.require_redocked = Mock(return_value={
            'tc_deretract_speed': 10., 'toolchange_retract': 1., 'tc_deretract_extra': 0.,
        })
        interrupt = Mock(side_effect=ValueError('redock interrupted'))

        def run(script):
            self.trace.append(script)
            if script.startswith('RESUME_ACTION_T'):
                interrupt()
                self.assertIn('RECOVERY_NOZZLE_TARGET=250.000', script)
            if script.startswith('G1 Z'):
                self.pose[2] = float(script.split()[1][1:])

        self.gcode.run_script_from_command = run
        with self.assertLogs(level='ERROR'):
            with self.assertRaisesRegex(ValueError, 'redock interrupted'):
                self.rec.resume_print(self.command, record)
        self.assertIs(self.rec.record, record)
        self.assertEqual(record['xyz'][2], 4.)
        self.assertEqual(record['retry_pose'][0][2], 9.)
        self.assertTrue(self.rec.available())
        interrupt.side_effect = None
        self.rec.resume_print(self.command, record)
        self.assertEqual(self.trace.count('G1 Z9.000000000 F1000\nM400'), 1)
        self.assertEqual(self.pose[2], 4.)
        self.assertIsNone(self.rec.record)

    def test_start_home_runs_original_g28_and_keeps_probe_heater_and_cancel_live(self):
        seen = []
        def timer(module, name):
            def callback(eventtime):
                seen.append(name)
                return eventtime + 1.
            callback.__module__, callback.__qualname__ = module, name
            return NS(callback=callback)

        timers = [
            timer('extras.lugo_recovery', 'Recovery.cleanup_missing_sources'),
            timer('extras.probe', 'ProbeSessionHelper._probe'),
            timer('extras.verify_heater', 'HeaterCheck.check_event'),
            timer('extras.fast_cancel', 'FastCancel.request'),
        ]
        original = [timer.callback for timer in timers]
        self.rec.reactor._timers = timers
        self.pause.is_paused = False

        def run(script):
            self.assertEqual(script, 'G28')
            for timer in timers:
                timer.callback(0.)
            self.fast.requested = True  # Outer FastCancel must handle this normally.

        self.gcode.run_script_from_command = run
        home = self.registered['TOOLHEAD_START_HOME']
        home(self.command)
        self.assertEqual(seen, [fn.__qualname__ for fn in original[1:]])
        self.assertEqual([timer.callback for timer in timers], original)
        home(self.command)  # Already cancelled; cannot start any more motion.
        self.assertEqual(len(seen), 3)

        self.fast.requested = False
        def fail_probe(_script):
            raise ValueError('probe failed')

        self.gcode.run_script_from_command = fail_probe
        with self.assertRaisesRegex(ValueError, 'probe failed'):
            home(self.command)
        self.assertEqual([timer.callback for timer in timers], original)

    def test_home_defers_only_background_work_and_restores_timers_on_failure(self):
        now = [10.]
        seen = []

        def timer(module, name):
            def callback(eventtime):
                seen.append(name)
                now[0] += .010
                return eventtime + .25
            callback.__module__ = module
            callback.__qualname__ = name
            return NS(callback=callback)

        timers = [
            timer('extras.lugo_recovery', 'Recovery.tick'),
            timer('extras.exclude_tool_guard', 'ExcludeToolGuard.flush_pending'),
            timer('extras.lugo_recovery', 'Recovery.cleanup_missing_sources'),
            timer('extras.paused_tool_service', 'PausedToolService.watchdog'),
            timer('webhooks', 'QueryStatusHelper._do_query'),
            timer('extras.verify_heater', 'HeaterCheck.check_event'),
            timer('extras.fast_cancel', 'FastCancel.request'),
            timer('extras.detachable_heater_sensor', 'DetachableHeaterSensor.watchdog'),
        ]
        original = [t.callback for t in timers]
        self.rec.reactor._timers = timers
        self.rec.reactor.monotonic = lambda: now[0]

        def run(script):
            self.assertEqual(script, 'G28 X Y\nM400')
            for t in timers:
                self.assertGreater(t.callback(10.), 10.)
            raise ValueError('home failed')

        self.gcode.run_script_from_command = run
        with self.assertLogs(level='INFO') as logs:
            with self.assertRaisesRegex(ValueError, 'home failed'):
                self.registered['TOOLHEAD_RESUME_HOME_XY'](self.command)
        self.assertTrue(self.pause.is_paused)
        self.assertEqual(seen, [fn.__qualname__ for fn in original[3:]])
        self.assertEqual([t.callback for t in timers], original)
        self.assertIn("'deferred': 1", logs.output[0])
        self.assertIn("'calls': 1", logs.output[0])
        self.assertIn('Recovery.cleanup_missing_sources', logs.output[0])
        for t in timers[:3]:
            t.callback(now[0])
        self.assertEqual(seen[-3:], [fn.__qualname__ for fn in original[:3]])

    def test_prime_wait_keeps_checkpoints_and_nested_home_can_defer_them(self):
        calls = []
        def timer(module, name):
            def callback(eventtime):
                calls.append(name)
                return eventtime + 1.
            callback.__module__, callback.__qualname__ = module, name
            return NS(callback=callback)

        cleanup = timer('extras.lugo_recovery', 'Recovery.cleanup_missing_sources')
        checkpoint = timer('extras.lugo_recovery', 'Recovery.tick')
        safety = timer('extras.detachable_heater_sensor', 'DetachableHeaterSensor.watchdog')
        heater = timer('extras.verify_heater', 'HeaterCheck.check_event')
        timers = [cleanup, checkpoint, safety, heater]
        original = [entry.callback for entry in timers]
        self.rec.reactor._timers = timers

        def run_timers():
            for entry in timers:
                entry.callback(0.)

        def wait():
            run_timers()
            self.rec.run_guarded(run_timers, 'Nested retry home')
            run_timers()

        self.rec.run_guarded(wait, 'Toolhead pre-prime heat wait', keep_checkpoint=True)
        self.assertEqual(calls.count('Recovery.tick'), 2)
        self.assertEqual(calls.count('DetachableHeaterSensor.watchdog'), 3)
        self.assertEqual(calls.count('HeaterCheck.check_event'), 3)
        self.assertNotIn('Recovery.cleanup_missing_sources', calls)
        self.assertEqual([entry.callback for entry in timers], original)

    def test_resume_home_only_moves_while_paused_and_propagates_cancellation(self):
        home = self.registered['TOOLHEAD_RESUME_HOME_XY']
        self.pause.is_paused = False
        with self.assertRaisesRegex(ValueError, 'not ready'):
            home(self.command)
        self.assertEqual(self.trace, [])
        self.pause.is_paused = True
        home(self.command)
        self.assertEqual(self.trace, ['G28 X Y', 'M400'])
        self.assertTrue(self.pause.is_paused)

        def cancel_during_home(_script):
            self.fast.requested = True

        self.gcode.run_script_from_command = cancel_during_home
        with self.assertRaisesRegex(ValueError, 'interrupted'):
            home(self.command)
        self.assertTrue(self.pause.is_paused)

    def mesh_home(self, veto=False, drift=0.):
        prime_y = self.route['retry_y']
        self.hold()
        self.heater.set_temp = lambda t: None
        self.pose[:3] = [0., prime_y, 6.37401441]
        self.mesh_z = -.1943675
        self.rec.record.update(returned=True, position=(0., prime_y, 6.17964691),
                               recovery_z=(self.pose[2], self.pose[2]))
        self.settings['stepper_y'] = {'position_endstop': 255.}
        self.settings['stepper_x']['position_endstop'] = 0.
        objects = self.printer.lookup_object.__self__
        head = objects['toolhead'].get_status
        objects['toolhead'].get_status = lambda now: dict(head(now), axis_minimum=(0., 0., 0.))
        mesh = NS(calc_z=lambda x, y: -.1943675 if y == prime_y else .0171875)
        objects['bed_mesh'] = NS(z_mesh=mesh, fade_target=0., tool_offset=0.,
                                 get_z_factor=lambda z: 1.)
        def run(script):
            self.execute(script)
            if script.startswith('G28'):
                if self.pose[1] == prime_y:
                    self.pose[:3] = [0., 255., 6.16245941 + drift]
                    self.mesh_z = .0171875
                    if veto:
                        self.sensor = 'checking'
            if script.startswith('G1 Z'):
                self.pose[2] = float(script.split()[1][1:])
        self.gcode.run_script_from_command = run

    def test_home_mesh_recovery_after_sensor_veto(self):
        for veto in (True, False):
            self.setUp()
            self.mesh_home(veto)
            if veto:
                with self.assertRaisesRegex(ValueError, 'Confirm the carriage'):
                    self.rec.resume(self.command)
                self.assertFalse(any(s.startswith('G1 Z') for s in self.trace))
                self.assertNotIn('HEAT', self.trace)
                with self.assertRaises(ValueError):
                    self.rec.resume(self.command)
                self.sensor = 'disconnected'
                self.command.get_int = lambda k,d: self.rec.sequence if k == 'CONFIRMED' else d
            self.rec.resume(self.command)
            self.assertAlmostEqual(self.pose[2], 6.37401441, places=5)
            for op in ('HEAT', 'PRIME', 'BASE_RESUME'):
                self.assertEqual(self.trace.count(op), 1)

    def test_reject_real_home_drift(self):
        self.mesh_home(drift=.25)
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.assertNotIn('HEAT', self.trace)
        self.assertFalse(any(s.startswith('G1 Z') for s in self.trace))

        self.assertFalse(self.rec.available())
        self.assertTrue(self.pause.is_paused)
        # A new SD job gets its own recovery state.
        self.from_sd = True
        self.sd.current_file = object()
        self.fast.phase = 'docking'
        self.fast.dock_abort = False
        self.trace.clear()
        self.hold()
        self.assertIs(self.rec.record['file'], self.sd.current_file)
        self.assertNotIn('home_unverified', self.rec.record)

    def test_reject_changed_home_checkpoint(self):
        for fault in ('xy','z','mesh','file','heater'):
            self.setUp()
            self.mesh_home(True)
            with self.assertRaises(ValueError):
                self.rec.resume(self.command)
            self.sensor = 'disconnected'
            self.command.get_int = lambda k,d: self.rec.sequence if k == 'CONFIRMED' else d
            if fault == 'xy': self.pose[0] += 2.
            if fault == 'z': self.pose[2] += .25
            if fault == 'file': self.sd.file_position += 1
            if fault == 'heater': self.heater.last_pwm_value = 1.
            if fault == 'mesh': self.printer.lookup_object('bed_mesh').z_mesh = None
            self.trace.clear()
            with self.assertRaises(ValueError):
                self.rec.resume(self.command)
            self.assertFalse(self.trace)

    def test_continues_first_dock_before_advancing_sd(self):
        self.hold('START_PRINT')
        def process(commands, need_ack):
            for line in commands:
                if line == 'YES':
                    self.rec.resume(self.command)
                else:
                    self.process([line], need_ack)
        self.fast.process = process
        self.fast.process_commands(['YES'])
        self.assertLess(self.trace.index('G1 X334.5 F30000'), self.trace.index('G28 X Y'))
        self.assertLess(self.trace.index('G28 X Y'), self.trace.index('HEAT'))
        self.assertLess(self.trace.index('PRIME'), self.trace.index('RESTORE_SPEED'))
        self.assertLess(self.trace.index('ENABLE_SENSOR'), self.trace.index('MESH_AUDIT'))
        self.assertLess(self.trace.index('MESH_AUDIT'), self.trace.index('BASE_RESUME'))
        self.assertFalse(self.rec.available())
        self.assertEqual((self.temps.depth, self.temps.changing), (0, 0))

    def test_uses_the_selected_model_route(self):
        self.route = {'retry_x': 263.5, 'retry_y': 178.5, 'retry_exit': (262., 257., 230.5)}
        self.settings['stepper_x']['position_max'] = 277
        self.hold()
        self.rec.resume(self.command)
        self.assertIn('G1 X257 F700', self.trace)
        self.assertIn('G1 X230.5 F30000', self.trace)
        self.assertNotIn('G1 X361 F700', self.trace)
        self.assertIn('BASE_RESUME', self.trace)

    def test_confirms_parked_tool_and_replays_at_x0_after_x_home(self):
        self.hold()
        self.pose[0] = 0.
        self.mesh_z = .32
        self.rec.resume(self.command)
        self.assertEqual([line for line in self.trace if line.startswith('G1 X')], [])
        self.assertLess(self.trace.index('G28 X Y'), self.trace.index('HEAT'))
        self.assertLess(self.trace.index('PRIME'), self.trace.index('ENABLE_SENSOR'))
        self.assertLess(self.trace.index('ENABLE_SENSOR'), self.trace.index('BASE_RESUME'))
        self.assertFalse(self.rec.available())

    def test_resumes_from_verified_x0_and_the_failed_tool_rack_y(self):
        self.hold()
        self.pose[:2] = [0., self.route['retry_y']]
        self.rec.record.update(returned=True, position=tuple(self.pose[:3]))
        self.pose[1] += 1.
        with self.assertRaisesRegex(ValueError, 'verified wait position'):
            self.rec.resume(self.command)
        self.assertEqual(self.trace, [])
        self.pose[1] = self.route['retry_y']
        self.rec.resume(self.command)
        self.assertEqual([line for line in self.trace if line.startswith('G1 X')], [])
        self.assertLess(self.trace.index('G28 X Y'), self.trace.index('HEAT'))
        self.assertIn('BASE_RESUME', self.trace)

    def test_operator_can_park_the_mounted_tool_before_replaying_dock(self):
        self.hold()
        self.sensor = 'connected'
        self.command.get_int = lambda name, default: 1
        def park(_gcmd, _fast):
            self.trace.append('PARK_TOOL_1')
            self.sensor = 'disconnected'
            self.pose[:2] = [334.5, 178.5]
            return True
        def to_wait(_fast, parked):
            self.assertTrue(parked)
            self.trace.append('RETURN_X0')
            self.pose[:2] = [0., 125.]
            return True
        self.fast.toolhead_adapter = NS(park_attached_hold=park, fault_wait_position=to_wait)
        self.rec.resume(self.command)
        self.assertEqual(self.trace[:2], ['PARK_TOOL_1', 'RETURN_X0'])
        self.assertLess(self.trace.index('RETURN_X0'), self.trace.index('G28 X Y'))
        self.assertIn('BASE_RESUME', self.trace)

    def test_failed_operator_park_keeps_recovery_and_does_not_home(self):
        self.hold()
        self.command.get_int = lambda name, default: 1
        self.fast.toolhead_adapter = NS(park_attached_hold=lambda *_: False,
                                       fault_wait_position=lambda *_args, **_kwargs: False)
        with self.assertRaisesRegex(ValueError, 'Parking could not be verified'):
            self.rec.resume(self.command)
        self.assertEqual(self.trace, [])
        self.assertTrue(self.rec.available())

    def test_manual_parking_from_saved_clear_position_does_not_repeat_rack_retreat(self):
        self.hold()
        self.pose[:2] = [0., 125.]
        self.rec.record['position'] = tuple(self.pose[:3])
        self.rec.resume(self.command)
        self.assertNotIn('G1 X361 F700', self.trace)
        self.assertLess(self.trace.index('G28 X Y'), self.trace.index('BASE_RESUME'))

    def test_x0_does_not_bypass_saved_position_or_sensor_checks(self):
        self.hold()
        self.pose[0] = 0.
        original_pose = self.pose.copy()
        for axis, value in ((1, 125.), (2, 5.)):
            self.pose[axis] = value
            with self.assertRaises(ValueError):
                self.rec.resume(self.command)
            self.pose[:] = original_pose
        self.sensor = 'connected'
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.sensor = 'disconnected'
        self.rec.record['position'] = (100., 178.5, 4.)
        with self.assertRaisesRegex(ValueError, 'saved tool position'):
            self.rec.resume(self.command)
        self.assertEqual(self.trace, [])

    def test_mesh_compensation_during_xy_travel_is_allowed(self):
        self.hold()
        self.mesh_z = .32
        self.rec.require_safe(self.command, self.rec.record, at_dock=False)
        self.pose[2] += .32
        with self.assertRaises(ValueError):
            self.rec.require_safe(self.command, self.rec.record, at_dock=False)

    def test_print_disconnection_needs_an_inactive_sd_file_and_safe_height(self):
        self.settings['gcode_macro resume_action_t1'] = {}
        self.pause.sd_paused = True
        self.rec.begin_print_hold(1, (230., 230.))
        self.assertIsNone(self.rec.record)
        self.from_sd = False
        self.fast.phase = 'dock_sensor_hold'
        self.rec.begin_print_hold(1, (230., 230.))
        self.assertTrue(self.rec.available())
        self.assertEqual(self.rec.record['offset'], self.sd.file_position)
        self.assertEqual(self.rec.record['kind'], 'print')
        last_position = self.rec.record['pause_state']['last_position']
        self.pose[2] = 367.
        self.assertEqual(last_position[2], 4.)
        self.rec.record = None
        self.rec.begin_print_hold(1, (230., 230.))
        self.assertIsNone(self.rec.record)

    def test_unknown_route_cannot_resume(self):
        self.route = {}
        self.fast.process_commands(['CHANGE_TOOL NEXT_TOOL=1'])
        self.from_sd = False
        self.sd.file_position = 20
        self.assertFalse(self.rec.available())
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.assertNotIn('G28 X Y', self.trace)

    def test_never_moves_for_missing_confirmation_or_changed_sensor(self):
        self.hold()
        with self.assertRaises(ValueError):
            self.rec.resume(NS(get_int=lambda *args: 0, error=ValueError))
        self.sensor = 'connected'
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.assertEqual(self.trace, [])

    def test_no_motion_with_changed_job_position_or_heater(self):
        self.hold()
        self.sd.file_position = 21
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.sd.file_position = 20
        self.heater.last_pwm_value = .25
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.heater.last_pwm_value = 0.
        self.pose[0] = 25.
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)
        self.assertEqual(self.trace, [])

    def test_repeat_fault_keeps_original_continuation_paused(self):
        self.hold()
        self.fail_again = True
        self.fast.process = lambda commands, need_ack: (
            [self.rec.resume(self.command) if line == 'YES' else self.process([line], need_ack)
             for line in commands])
        self.fast.process_commands(['YES'])
        self.assertNotIn('BASE_RESUME', self.trace)
        self.assertNotIn('HEAT', self.trace)
        self.assertTrue(self.rec.available())
        self.assertIn('RESTORE_SPEED', self.rec.record['continuation'][0])
        with self.assertRaises(ValueError):
            self.rec.resume(self.command)  # Earlier confirmation expired.


if __name__ == '__main__':
    unittest.main()
