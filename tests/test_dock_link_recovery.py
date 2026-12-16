import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance/toolhead_variant'))
from detachable_heater_sensor import DetachableHeaterSensor
from lugo_dock_recovery import DockRecovery


class DockLinkRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.adapter = a = DetachableHeaterSensor.__new__(DetachableHeaterSensor)
        self.nozzle = NS(target_temp=225.)
        self.nozzle.set_temp = Mock(side_effect=lambda target: setattr(self.nozzle, 'target_temp', target))
        self.fast = NS(slot=1, phase='docking', requested=False, cleaning=False)
        self.time = 10.
        self.trace = []
        a.printer = NS(lookup_object=lambda name, default=None: (
            NS(get_heater=lambda: self.nozzle) if name == 'extruder' else default),
                       is_shutdown=lambda: False)
        a.source = NS(begin_link_check=Mock(), reactor=NS(monotonic=lambda: self.time, pause=self.pause),
                      gcode=NS(error=ValueError, respond_info=Mock(),
                               run_script_from_command=self.trace.append))
        a.heater = NS(target_temp=0.)
        a.heater.set_temp = Mock(side_effect=lambda target: setattr(a.heater, 'target_temp', target))
        a.dock_open_until = 15.
        a.dock_stage = 'preheat'
        a.manual_detach = None
        a.heat_off_sequence = 0
        a.context = Mock(return_value=(1, 'printing', 'file.gcode', False))
        a.valid_samples = 0  # Attachment sampling is mocked in retry flow tests.
        a.dock_retries = 0
        a.prime_incomplete = False
        a.wait_dock_link = Mock(return_value=True)
        a.park_recovery_tool = Mock(return_value=True)
        a.hold_dock = Mock()
        a.fault_wait_position = Mock(return_value=True)
        a.log_dock_block = Mock()
        a.home_before_redock = Mock(side_effect=lambda fast: self.trace.append("G28 X Y") is None)

    def pause(self, deadline):
        self.time = deadline
        return deadline

    def recover(self, after_prime=False):
        return self.adapter.recover_dock(None, self.fast, 220., after_prime)

    def test_nozzle_cold_dock_allows_plateau_then_requires_recovery(self):
        a = self.adapter
        a.failed = False
        a.valid_samples = 9
        self.nozzle.get_temp = lambda now: (201.5, 230.)
        self.fast.phase = 'docking'
        a.source.get_status = lambda now: {'state': 'connected'}
        a.context = lambda now: (1, 'printing', 'test.gcode', False)
        a.printer.lookup_object = lambda name, *_: (
            self.fast if name == 'fast_cancel' else NS(get_heater=lambda: self.nozzle))
        a.dock_open_until = None

        a.begin_nozzle_dock_recovery(0., 225.)
        self.assertIs(a.nozzle_dock_heating_ok(1., 195., 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(79., 195., 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(80., 195., 230., 205.), False)

        a.begin_nozzle_dock_recovery(0., 225.)
        self.assertIs(a.nozzle_dock_heating_ok(1., 195., 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(25., 196., 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(34., 196., 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(35., 196., 230., 205.), False)

        a.begin_nozzle_dock_recovery(0., 225.)
        a.dock_stage = 'prime'
        self.fast.phase = 'priming'
        self.assertIs(a.nozzle_dock_heating_ok(1., 190., 225., 200.), True)
        a.dock_stage = None
        self.fast.phase = 'docked'
        self.assertIs(a.nozzle_dock_heating_ok(3., 193., 225., 200.), True)
        self.assertIsNone(a.nozzle_dock_heating_ok(7., 200., 225., 200.))
        self.assertIsNone(a.nozzle_dock_recovery)

        a.dock_stage = 'preheat'
        self.fast.phase = 'docking'
        a.begin_nozzle_dock_recovery(0., 225.)
        for second in range(100):
            self.assertIs(a.nozzle_dock_heating_ok(second, 181. + .15 * second, 230., 205.), True)
        self.assertIs(a.nozzle_dock_heating_ok(100., 196., 230., 205.), False)

    def test_single_nozzle_progress_does_not_require_reaching_target_by_100_seconds(self):
        a = self.adapter
        a.failed = False
        a.valid_samples = 9
        a.source.single_nozzle_heater = True
        a.source.get_status = lambda now: {'state': 'connected'}
        self.nozzle.get_temp = lambda now: (200., 250.)
        self.fast.phase = 'docking'
        a.dock_open_until = None
        a.printer.lookup_object = lambda name, *_: (
            self.fast if name == 'fast_cancel' else NS(get_heater=lambda: self.nozzle))
        a.begin_nozzle_dock_recovery(0., 250.)
        self.assertIs(a.nozzle_dock_heating_ok(1., 185., 250., 225.), True)
        self.assertIs(a.nozzle_dock_heating_ok(61., 190., 250., 225.), True)
        self.assertIs(a.nozzle_dock_heating_ok(121., 195., 250., 225.), True)
        self.assertIs(a.nozzle_dock_heating_ok(200., 199.9, 250., 225.), True)
        self.assertIs(a.nozzle_dock_heating_ok(201., 199.9, 250., 225.), False)

    def test_two_retries_then_park_and_pause(self):
        for _ in range(2):
            self.adapter.dock_open_until = self.time + 5.
            self.assertTrue(self.recover())
        self.adapter.dock_open_until = self.time + 5.
        self.assertFalse(self.recover())
        self.assertEqual(self.trace, ['_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1', 'G28 X Y', '_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.assertEqual(self.time, 11.)
        self.assertEqual(self.adapter.park_recovery_tool.call_count, 3)
        self.adapter.fault_wait_position.assert_called_once_with(self.fast, parked=True)
        self.adapter.hold_dock.assert_called_once()

    def test_preheat_timeout_gets_two_fresh_waits_then_pauses(self):
        a = self.adapter
        a.heater.last_pwm_value = .5
        a.failed = False
        a.dock_open_until = None
        a.dock_pending = False
        a.heater.target_temp = 230.
        a.source.prime_timeout = 60.
        a.source.prime_temperature_margin = 5.
        a.source.get_status = lambda _now: {'state': 'connected', 'temperature': 220.}
        a.valid_samples = 9
        self.fast.stop_wait = lambda: False
        trials = []
        def recover(*_args, **_kwargs):
            a.dock_retries += 1
            trials.append(self.time)
            return True
        a.recover_dock = recover
        a.pause_at_dock = Mock()
        cmd = NS(get_float=lambda _key, default, **_kwargs: default, error=ValueError)
        a.wait_prime_temperature(cmd, 230., self.fast)
        self.assertEqual(trials, [70., 130.])
        self.assertEqual(self.time, 190.)
        a.pause_at_dock.assert_called_once_with(cmd, self.fast, 'Toolhead preheat timed out; print paused')

    def test_redock_rearms_heat_only_after_validated_attachment(self):
        a = self.adapter
        self.fast.phase = 'docking'
        a.printer.lookup_object = lambda name, default=None: {
            'extruder': NS(get_heater=lambda: self.nozzle), 'fast_cancel': self.fast,
        }.get(name, default)
        a.dock_checked_slot = self.fast.slot

        def park(*args, **kwargs):
            a.dock_checked_slot = None
            a.heater.set_temp(0.)
            return True

        def set_target(target):
            if not target or not a.preheat_dock_unchecked():
                a.heater.target_temp = target

        a.park_recovery_tool.side_effect = park
        a.heater.set_temp = Mock(side_effect=set_target)
        a.wait_dock_link.side_effect = [True, True, True, True, True]
        self.assertTrue(self.recover())
        self.assertEqual(a.dock_checked_slot, self.fast.slot)
        self.assertEqual(self.nozzle.target_temp, 225.)
        self.assertEqual(a.heater.target_temp, 220.)
        self.assertEqual(a.dock_stage, 'preheat')

    def test_reheat_target_that_does_not_take_effect_pauses_before_prime(self):
        a = self.adapter
        a.pause_at_dock = Mock()
        a.heater.set_temp.side_effect = None
        self.assertFalse(self.recover())
        a.pause_at_dock.assert_called_once_with(
            None, self.fast, 'Toolhead heating target changed before prime', after_prime=False)
        self.assertEqual(a.heater.set_temp.call_count, 3)

    def test_retries_only_the_missing_target_after_transient_restore_failure(self):
        a = self.adapter
        calls = []

        def set_auxiliary(target):
            calls.append(target)
            if len(calls) == 2:
                a.heater.target_temp = target

        a.heater.set_temp.side_effect = set_auxiliary
        self.assertTrue(self.recover())
        self.assertEqual(calls, [220., 220.])
        self.assertEqual([call.args for call in self.nozzle.set_temp.call_args_list], [(0.,), (225.,)])
        self.assertEqual(self.trace, ['_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.assertAlmostEqual(self.time, 11.2)

    def test_restore_does_not_override_an_off_request_or_lost_sensor(self):
        for interruption in ('off', 'sensor'):
            with self.subTest(interruption=interruption):
                self.setUp()
                a = self.adapter
                a.dock_open_until = None
                a.heater.set_temp.side_effect = None

                def pause(deadline):
                    if interruption == 'off':
                        a.heat_off_sequence += 1
                    else:
                        a.wait_dock_link.return_value = False
                    return self.pause(deadline)

                a.source.reactor.pause = pause
                self.assertFalse(a.restore_redock_heat(self.fast, self.nozzle, 225., 220.))
                a.heater.set_temp.assert_called_once_with(220.)
                self.assertEqual(a.heater.target_temp, 0.)

    def test_second_redock_stops_when_link_changes_during_home(self):
        a = self.adapter
        a.dock_retries = 1
        can_move = Mock(side_effect=[True, False])
        self.assertFalse(a.redock_parked_tool(self.fast, can_move))
        a.home_before_redock.assert_called_once_with(self.fast)
        self.assertEqual(self.trace, ['G28 X Y'])
        self.assertEqual(a.dock_retries, 1)

    def test_second_redock_home_requires_clear_rack_and_confirmed_origin(self):
        a = self.adapter
        del a.home_before_redock
        a.heater = NS(target_temp=0., last_pwm_value=0.)
        self.nozzle.target_temp = self.nozzle.last_pwm_value = 0.
        position = [334., 168., 2.]
        mesh_shift = 0.
        physical_z_shift = 0.
        head = NS(get_status=lambda _: {
            'position': position.copy(), 'homed_axes': 'xyz',
            'axis_minimum': (-2., -2., 0.), 'axis_maximum': (381., 257., 375.)})
        mover = NS(get_status=lambda _: {'absolute_coordinates': True,
                                        'gcode_position': [*position[:2], position[2] + mesh_shift]})
        config = NS(get_status=lambda _: {'settings': {
            'printer': {'kinematics': 'cartesian'}, 'homing_override': {'axes': 'z'},
            'stepper_x': {'position_endstop': 0.}, 'stepper_y': {'position_endstop': 255.}}})
        route = NS(get_status=lambda _: {'retry_exit': (366., 361., 334.5)})
        a.printer.lookup_object = {
            'toolhead': head, 'gcode_move': mover, 'configfile': config,
            'extruder': NS(get_heater=lambda: self.nozzle),
            'gcode_macro _TOOL_RETRY_DOCK_XY_T2': route,
        }.__getitem__
        home = Mock()
        self.fast.dock_recovery = NS(home_xy=home)
        position[0] = 367.5
        self.assertFalse(a.home_before_redock(self.fast))
        home.assert_not_called()
        position[0] = 334.
        self.assertFalse(a.home_before_redock(self.fast))
        home.assert_called_once()
        unknown_calls = []
        callback = unknown_calls.append
        self.assertIsNone(callback.__module__)
        timer = NS(callback=callback)
        recovery = DockRecovery.__new__(DockRecovery)
        recovery.reactor = a.source.reactor
        recovery.reactor._timers = [timer]
        recovery.gcode = a.source.gcode
        self.fast.dock_recovery = recovery
        a.dock_retries = 1

        def run(script):
            nonlocal mesh_shift
            self.trace.append(script)
            if script.startswith('G28'):
                self.assertIs(timer.callback, callback)
                timer.callback(self.time)
                position[:2] = [0., 255.]
                position[2] += physical_z_shift
                mesh_shift = .14478  # Measured logical shift across the .94 mesh.

        recovery.gcode.run_script_from_command = run
        self.assertTrue(a.redock_parked_tool(self.fast, lambda: True))
        self.assertEqual(self.trace, ['G28 X Y\nM400', '_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.assertEqual(a.dock_retries, 2)
        self.assertEqual(unknown_calls, [self.time])
        self.assertIs(timer.callback, callback)
        position[:2] = [334., 168.]
        mesh_shift = 0.
        physical_z_shift = -.5
        a.dock_retries = 1
        self.trace.clear()
        self.assertFalse(a.redock_parked_tool(self.fast, lambda: True))
        self.assertEqual(self.trace, ['G28 X Y\nM400'])
        self.assertEqual(a.dock_retries, 1)

    def test_no_link_checks_return_without_attempting_parking(self):
        self.adapter.wait_dock_link.return_value = False
        self.assertFalse(self.recover())
        self.assertEqual([call.args[1] for call in self.adapter.wait_dock_link.call_args_list],
                         ['connected', 'disconnected'])
        self.adapter.park_recovery_tool.assert_not_called()
        self.adapter.fault_wait_position.assert_called_once_with(self.fast)
        self.assertEqual(self.trace, [])

    def test_preprime_disconnected_retries_twice_without_heating(self):
        self.adapter.wait_dock_link.side_effect = lambda fast, state, deadline=None: state == 'disconnected'
        self.assertFalse(self.recover())
        self.assertEqual(self.trace, ['_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1', 'G28 X Y', '_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.assertEqual(self.adapter.park_recovery_tool.call_count, 2)
        self.assertTrue(self.adapter.park_recovery_tool.call_args.kwargs['allow_disconnected'])
        self.adapter.heater.set_temp.assert_not_called()
        self.nozzle.set_temp.assert_called_once_with(0.)
        self.adapter.hold_dock.assert_called_once()

    def test_retry_exhaustion_executes_real_diagnostic_before_hold(self):
        a = self.adapter
        self.fast.phase = 'docking'
        a.dock_retries = 1
        a.wait_dock_link.return_value = False
        a.valid_samples = 0
        a.source.get_status = Mock(return_value={'state': 'disconnected', 'temperature': None})
        head = NS(get_status=lambda now: {'homed_axes': 'xyz', 'position': [367.5, 178.5, 2.]})
        a.printer.lookup_object = lambda name: (head if name == 'toolhead' else
                                               NS(get_heater=lambda: self.nozzle))
        self.nozzle.last_pwm_value = 0.
        a.heater.target_temp = a.heater.last_pwm_value = 0.
        del a.log_dock_block
        with self.assertLogs(level='INFO') as caught:
            self.assertFalse(self.recover())
        self.assertIn('retries=1 sensor=disconnected', caught.output[0])
        a.hold_dock.assert_called_once()
        a.hold_dock.reset_mock()
        a.source.get_status.side_effect = RuntimeError('diagnostic missing')
        with self.assertLogs(level='ERROR') as caught:
            self.assertFalse(self.recover())
        self.assertIn('Unable to collect toolhead recovery diagnostics', caught.output[0])
        a.hold_dock.assert_called_once()

    def test_incomplete_prime_can_park_without_replaying(self):
        self.adapter.dock_stage = 'prime'
        self.assertTrue(self.adapter.skip_interrupted_prime_line(['G1', 'E1']))
        self.assertFalse(self.adapter.skip_interrupted_prime_line(['TOOLHEAD_PRIME_COMPLETE']))
        self.assertFalse(self.recover(after_prime=True))
        self.adapter.park_recovery_tool.assert_called_once_with(None, self.fast, True)
        self.adapter.hold_dock.assert_called_once()
        self.assertEqual(self.trace, [])

    def prepare_nominal_exit(self):
        a = self.adapter
        self.markers = []
        self.fast.dock_abort = False
        self.fast.phase = 'docked'
        self.fast.sd = NS(must_pause_work=False, is_active=lambda: False,
                          is_cmd_from_sd=lambda: False)
        self.head = NS(wait_moves=Mock(), register_lookahead_callback=self.markers.append)
        self.pause = NS(sd_paused=False, pause_command_sent=False)
        objects = {'toolhead': self.head, 'fast_cancel': self.fast, 'pause_resume': self.pause}
        a.printer = NS(lookup_object=objects.get, is_shutdown=lambda: False)
        a.context = lambda now: (1, 'printing', 'job', self.fast.requested)
        a.heater.target_temp = 220.
        a.heater.mcu_pwm = NS(get_mcu=lambda: NS(estimated_print_time=lambda now: now))
        a.nozzle_heater = self.nozzle
        a.original_set_temp = Mock()
        a.dock_exit = None
        a.pending_print_fault = None
        a.source.reactor.register_callback = Mock()
        a.dock_open_until = None
        a.dock_stage = 'prime'
        return a

    def test_healthy_prime_and_exit_never_drain_or_wait_at_rack(self):
        a = self.prepare_nominal_exit()
        a.prime_complete(None)
        self.assertEqual(a.dock_stage, 'exit')
        a.verify_dock_exit(NS(get_int=lambda key, default: default))
        self.assertEqual(len(self.markers), 1)
        self.head.wait_moves.assert_not_called()
        self.assertEqual(self.time, 10.)
        self.markers[0](12.)
        self.assertFalse(a.watch_dock_exit(11.9))
        self.assertEqual(a.dock_stage, 'exit')
        self.assertFalse(a.watch_dock_exit(12.))
        self.assertIsNone(a.dock_exit)
        self.assertFalse(self.fast.sd.must_pause_work)
        self.assertIsNone(a.pending_print_fault)

    def test_recovery_exit_queues_travel_and_checks_before_z_descent(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                a = self.prepare_nominal_exit()
                a.context = lambda now: (1, 'paused', 'job', True)
                self.fast.dock_recovery = NS(recovering=True)
                self.fast.phase = 'docking'
                a.failed = False
                a.maximum = 300.
                a.begin_nozzle_dock_recovery = Mock()
                a.dock_heat(NS(get_float=lambda name, **limits: 220.,
                               get_int=lambda name, default: 1))
                self.assertEqual(a.dock_stage, 'preheat')
                self.assertTrue(a.dock_recovery_travel)
                a.dock_stage = 'prime'
                a.prime_complete(None)
                departure = NS(get_int=lambda key, default: int(key == 'RECOVERY_TRAVEL'))
                arrival = NS(get_int=lambda key, default: int(key == 'RECOVERY_RETURN'), error=ValueError)
                a.verify_dock_exit(departure)
                self.head.wait_moves.assert_not_called()
                self.assertEqual(a.dock_stage, 'exit')
                if interrupted:
                    a.dock_open_until = 15.
                    with self.assertRaisesRegex(ValueError, 'connection failed at dock exit'):
                        a.verify_dock_exit(arrival)
                    self.assertEqual((self.nozzle.target_temp, a.heater.target_temp), (0., 0.))
                else:
                    a.verify_dock_exit(arrival)
                    self.assertIsNone(a.dock_stage)

    def test_exit_sensor_fault_stops_sd_and_preserves_resume_owner(self):
        a = self.prepare_nominal_exit()
        a.prime_complete(None)
        a.verify_dock_exit(NS(get_int=lambda key, default: default))
        self.markers[0](12.)
        a.dock_open_until = 15.
        self.assertTrue(a.watch_dock_exit(10.2))
        self.assertTrue(self.fast.sd.must_pause_work)
        a.original_set_temp.assert_called_once_with(0.)
        self.nozzle.set_temp.assert_called_once_with(0.)
        a.source.reactor.register_callback.assert_called_once()
        a.context = lambda now: (1, 'paused', 'job', False)
        a.fault_pause(None)
        self.assertTrue(self.pause.sd_paused)
        self.assertTrue(self.pause.pause_command_sent)
        self.assertEqual(a.hold_dock.call_args.kwargs['print_fault'], (1, (225., 220.)))

    def test_raw_open_sample_shuts_heaters_and_stops_queue_before_exit_marker(self):
        a = self.prepare_nominal_exit()
        a.heater.set_pwm = Mock()
        a.prime_complete(None)
        a.verify_dock_exit(NS(get_int=lambda key, default: default))
        self.assertIsNone(a.dock_exit['time'])
        a.detached(10.1)
        a.heater.set_pwm.assert_called_once_with(10.1, 0.)
        self.assertTrue(self.fast.sd.must_pause_work)
        a.source.reactor.register_callback.assert_called_once()
        self.markers[0](12.)
        self.assertIsNone(a.dock_exit)

    def test_cancel_before_exit_completion_discards_obsolete_marker(self):
        a = self.prepare_nominal_exit()
        a.prime_complete(None)
        a.verify_dock_exit(NS(get_int=lambda key, default: default))
        self.fast.requested = True
        self.assertFalse(a.watch_dock_exit(11.))
        self.markers[0](12.)
        self.assertIsNone(a.dock_exit)
        a.hold_dock.assert_not_called()
        self.assertFalse(self.fast.sd.must_pause_work)

    def test_already_bad_exit_still_waits_and_uses_dock_pause(self):
        a = self.prepare_nominal_exit()
        a.prime_complete(None)
        a.wait_dock_link.return_value = False
        a.pause_at_dock = Mock()
        a.verify_dock_exit(NS(get_int=lambda key, default: default))
        self.head.wait_moves.assert_called_once()
        a.pause_at_dock.assert_called_once()
        self.assertTrue(a.pause_at_dock.call_args.kwargs['at_exit'])
        self.assertEqual(self.markers, [])

    def test_unstable_sensor_holds_before_exit(self):
        a = self.adapter
        a.printer = NS(lookup_object=lambda name: self.fast if name == 'fast_cancel' else
                       NS(wait_moves=Mock()), is_shutdown=lambda: False)
        self.fast.dock_abort = False
        a.dock_open_until = None
        a.dock_stage = 'prime'
        a.pause_at_dock = Mock()
        a.wait_dock_link.return_value = False
        a.prime_complete(None)
        a.pause_at_dock.assert_called_once()
        self.assertTrue(a.pause_at_dock.call_args.kwargs["after_prime"])
        self.assertNotEqual(a.dock_stage, 'exit')

    def test_pause_parks_attached_tool_before_returning(self):
        a = self.adapter
        self.fast.phase = 'docking'
        a.printer.is_shutdown = lambda: False
        a.pause_at_dock(None, self.fast, 'test')
        a.park_recovery_tool.assert_called_once()
        a.fault_wait_position.assert_called_once_with(self.fast, parked=True)
        self.assertTrue(a.hold_dock.call_args.kwargs['returned'])

    def test_recovery_parking_uses_the_preparation_route_and_requires_detachment(self):
        a = self.adapter
        a.park_off = Mock()
        self.nozzle.target_temp = self.nozzle.last_pwm_value = 0.
        self.nozzle.get_pwm_delay = lambda: .25
        pos = (0., 125., 12.)
        route = {'retry_x': 367.5, 'retry_y': 178.5, 'retry_exit': (366., 361., 334.5)}
        objects = {
            'toolhead': NS(get_status=lambda _: {'position': pos, 'homed_axes': 'xyz'}),
            'gcode_move': NS(get_status=lambda _: {'gcode_position': pos, 'absolute_coordinates': True}),
            'gcode_macro _TOOL_RETRY_PARK_XY_T2': object(),
            'extruder': NS(get_heater=lambda: self.nozzle),
        }
        for i in range(1, 5):
            objects[f'gcode_macro _TOOL_RETRY_DOCK_XY_T{i}'] = NS(get_status=lambda _: route)
        a.printer.lookup_object = objects.get
        a.wait_dock_link.side_effect = lambda _fast, state, *args, **kwargs: state == 'connected'
        self.assertFalse(a.park_attached_hold(None, self.fast))
        self.assertEqual(self.trace, ['_TOOL_RETRY_PARK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.assertEqual(a.wait_dock_link.call_args.args[1], 'disconnected')
        a.source.begin_link_check.assert_called_once()

    def test_pause_checks_the_return_route_even_when_parking_cannot_be_verified(self):
        a = self.adapter
        a.printer.is_shutdown = lambda: False
        a.wait_dock_link.side_effect = lambda fast, state: state == 'disconnected'
        self.fast.phase = 'docking'
        a.pause_at_dock(None, self.fast, 'test')
        a.park_recovery_tool.assert_not_called()
        a.fault_wait_position.assert_called_once_with(self.fast, parked=False)
        a.fault_wait_position.reset_mock()
        a.log_dock_block.assert_called_once()
        self.fast.phase = 'empty'
        a.pause_at_dock(None, self.fast, 'test')
        a.park_recovery_tool.assert_not_called()
        a.fault_wait_position.assert_called_once_with(self.fast, parked=True)

    def test_second_failure_keeps_recovery_without_unverified_travel(self):
        a = self.adapter
        a.dock_retries = 2
        a.wait_dock_link.return_value = False
        a.fault_wait_position.return_value = False
        self.assertFalse(self.recover())
        a.park_recovery_tool.assert_not_called()
        self.assertEqual(self.trace, [])
        a.hold_dock.assert_called_once()
        self.assertFalse(a.hold_dock.call_args.kwargs['returned'])
        self.assertTrue(a.hold_dock.call_args.kwargs['replay'])

    def test_return_uses_verified_rack_exit_and_lowers_bed_only_on_cancel(self):
        a = self.adapter
        del a.fault_wait_position
        a.failed = False
        a.heater.target_temp = 0.
        self.nozzle.target_temp = 0.
        a.printer.is_shutdown = lambda: False
        pos = [367.5, 178.5, 372.]
        route = {'retry_x': 367.5, 'retry_y': 178.5, 'retry_exit': (366., 361., 334.5)}
        head = NS(wait_moves=Mock(), get_status=lambda _: {
            'position': pos, 'homed_axes': 'xyz', 'max_accel': 2000,
            'axis_minimum': (0., 0., 0.), 'axis_maximum': (381., 260., 375.)})
        objects = {'toolhead': head,
                   'configfile': NS(get_status=lambda _: {'settings': {'printer': {'max_accel': 8500}}}),
                   'gcode_move': NS(get_status=lambda _: {'gcode_position': pos}),
                   'gcode_macro _TOOL_RETRY_DOCK_XY_T2': NS(get_status=lambda _: route),
                   'extruder': NS(get_heater=lambda: self.nozzle)}
        a.printer.lookup_object = objects.get
        a.source.get_status = Mock(return_value={'state': 'connected'})
        def move(script):
            self.trace.append(script)
            if script.startswith('G1 X'):
                args = script.split()
                pos[0] = float(args[1][1:])
                if args[2].startswith('Y'):
                    pos[1] = float(args[2][1:])
        a.source.gcode.run_script_from_command = move
        self.assertTrue(a.fault_wait_position(self.fast))
        steps = ['G90', 'G1 X366 F3000', 'G1 X361 F700', 'G1 X334.5 F45000']
        to_wait = ['M204 S8500', 'G1 X0 Y178.5 F30000\nM400', 'M204 S2000']
        self.assertEqual(self.trace, [step + '\nM400' for step in steps] + to_wait)
        self.trace.clear()
        pos[:2] = [367.5, 178.5]
        a.source.get_status.return_value = {'state': 'disconnected'}
        self.fast.requested = True
        self.assertTrue(a.fault_wait_position(self.fast, lower_bed=True))
        lift = ['G91\nG1 Z3.0000 F600\nG90']
        to_wait[1] = 'G1 X0 Y125 F30000\nM400'
        self.assertEqual(self.trace, [step + '\nM400' for step in steps + lift] + to_wait)
        self.trace.clear()
        pos[:2] = [370., 178.5]
        self.assertFalse(a.fault_wait_position(self.fast, lower_bed=True))
        self.assertEqual(self.trace, [])
        objects['gcode_macro _TOOL_RETRY_PARK_XY_T2'] = NS(
            get_status=lambda _: {'park_exit': ((373.5, 3000), (168., 3000), (362., 5000), (334., 10000))})
        pos[:2] = [373.5, 168.]
        self.assertTrue(a.fault_wait_position(self.fast, lower_bed=True))
        self.assertEqual(self.trace[:3], ['G90\nM400', 'G1 X362 F5000\nM400', 'G1 X334 F10000\nM400'])
        self.assertIn('G1 X0 Y125 F30000\nM400', self.trace)
        self.trace.clear()
        self.fast.requested = False
        self.assertTrue(a.fault_wait_position(self.fast, fault_slot=-1))
        self.assertIn('G1 X0 Y125 F30000\nM400', self.trace)

    def test_protected_sensor_faults_still_stop_heating(self):
        for state, temp, power, last_active in (
                ('connected', -8.2, 0., 9.),
                ('short_circuit', None, .4, None),
                ('connected', 301., 0., None)):
            with self.subTest(state=state, temp=temp):
                a = self.adapter
                a.failed = False
                a.last_active = last_active
                a.minimum, a.maximum = 0., 300.
                a.heater = NS(target_temp=0., last_pwm_value=power, set_temp=Mock())
                a.printer.invoke_shutdown = Mock()
                a.sample(self.time, state, temp)
                a.heater.set_temp.assert_called_once_with(0.)
                a.printer.invoke_shutdown.assert_called_once()
                self.assertEqual(self.trace, [])

    def test_unconfirmed_redock_stops_before_another_move(self):
        self.adapter.wait_dock_link.side_effect = [True, True, True, False, False]
        self.assertFalse(self.recover())
        self.assertEqual(self.trace, ['_TOOL_RETRY_DOCK_XY_T2 SERVICE=1 RECOVERY=1'])
        self.adapter.heater.set_temp.assert_not_called()
        self.adapter.hold_dock.assert_called_once()
