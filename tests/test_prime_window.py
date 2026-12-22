import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from maintenance.fast_cancel import FastCancel, PrimeWindow


class ExitTests(unittest.TestCase):
    def test_no_recursive_flush_or_incompatible_api(self):
        self.mq.flush_timer = NS(timer_is_running=True)
        PrimeWindow.prefill(self.head)
        self.mq._advance_flush_time.assert_not_called()
        self.mq._advance_flush_time = lambda only_one_arg: None
        self.run_macro('_DOCK_CHECK_BEFORE_EXIT TOOL=0')
        self.r.register_timer.assert_not_called()

    def test_callback_summary_in_incident(self):
        from maintenance.lugoware_updates import delay_evidence
        line = ("Prime exit step generation lead=0.34 s, callbacks "
                "[calls, deferrals, max_ms, dispatch_ms]={'GC.idle': [1, 0, 1.0, 0.0]}")
        self.assertEqual(delay_evidence([line, 'unrelated']), [line])

    def setUp(self):
        self.clock = 20.
        self.r = NS(monotonic=lambda: self.clock, NEVER=1e20,
                    _timers=[], register_timer=Mock(), _idle_callback=None)
        self.mq = NS(last_step_gen_time=19.8, need_step_gen_time=20.81,
                     can_pause=True, kin_flush_delay=.01,
                     note_mcu_movequeue_activity=Mock(), _advance_flush_time=Mock())
        self.head = NS(motion_queuing=self.mq, print_time=20.8, reactor=self.r,
                       mcu=NS(estimated_print_time=lambda t: t))
        self.f = FastCancel.__new__(FastCancel)
        self.f.reactor = self.r
        self.f.slot = 0
        self.f.printer = NS(is_shutdown=lambda: False,
                            lookup_object=lambda k: self.head if k=='toolhead' else NS(
                                get_status=lambda t: {'state':'printing'}))
        self.f.requested = self.f.cleaning = self.f.dock_abort = False
        self.f.phase = 'priming'
        self.f.critical = True

    def test_bounded(self):
        PrimeWindow.prefill(self.head)
        self.mq._advance_flush_time.assert_called_once_with(0.,20.45)
        self.mq.last_step_gen_time = 20.45
        PrimeWindow.prefill(self.head)
        self.mq._advance_flush_time.assert_called_once()

    def test_short_move_does_not_drain(self):
        self.head.print_time = 20.31
        PrimeWindow.prefill(self.head)
        self.assertLess(self.mq._advance_flush_time.call_args.args[1],20.30)

    def test_underlying_step_error_propagates(self):
        self.mq._advance_flush_time.side_effect = RuntimeError('fault')
        with self.assertRaises(RuntimeError):
            PrimeWindow.prefill(self.head)

    def run_macro(self, gate, intervening=(), barrier='M400'):
        self.r.unregister_timer = Mock()
        self.f.process = lambda commands, ack: list(commands)
        seq = ['FAST_CANCEL_PRIME STATE=end TOOL=0 EXIT_X=366',barrier,gate,
               *intervening,'G1 X361 F700','G1 X334.5 F30000']
        self.assertEqual(self.f.process_commands(seq),seq)

    def test_no_gate_or_wrong_order(self):
        self.run_macro('G1 X361 F700')
        self.run_macro('_DOCK_CHECK_BEFORE_EXIT TOOL=0',barrier='G4 P0')
        self.r.register_timer.assert_not_called()

    def test_only_committed_exit_and_restore(self):
        for gate in ('_DOCK_CHECK_BEFORE_EXIT TOOL=0','TOOLHEAD_PRIME_COMPLETE EXIT_X=366'):
            old=self.mq.note_mcu_movequeue_activity
            self.mq._advance_flush_time.reset_mock()
            self.run_macro(gate)
            self.mq.note_mcu_movequeue_activity(20.8,False)
            self.mq._advance_flush_time.assert_not_called()
            self.mq.note_mcu_movequeue_activity(20.8)
            self.mq.note_mcu_movequeue_activity(20.8)
            self.mq._advance_flush_time.assert_called_once()
            self.f.prime_window.finish(20.85)
            self.assertIs(self.mq.note_mcu_movequeue_activity,old)

    def test_safety_callbacks_run_and_optional_bounded(self):
        def timer(module,name):
            def cb(t,*args):
                return t+1.
            cb.__module__='extras.'+module
            cb.__qualname__=name
            obj=NS(callback=cb)
            self.r._timers.append(obj)
            return obj
        monitor=timer('lugo_motor_monitor','MotorMonitor.tick')
        guards=[timer(a,b) for a,b in PrimeWindow.TIMERS if b not in PrimeWindow.OPTIONAL]
        query=timer('webhooks','QueryStatusHelper._do_query')
        query.callback.__self__=NS(pending_queries=[1])
        self.run_macro('_DOCK_CHECK_BEFORE_EXIT TOOL=0')
        self.assertEqual(query.callback(20.),21.)
        query.callback.__wrapped__.__self__.pending_queries.clear()
        self.assertAlmostEqual(query.callback(20.),20.04)
        self.assertEqual(query.callback(20.),21.)
        for t in guards:
            self.assertEqual(t.callback(20.),21.)
        self.assertEqual(monitor.callback(20.),20.12)
        self.assertEqual(monitor.callback(20.),21.)
        self.f.requested=True
        self.mq.note_mcu_movequeue_activity(20.8)
        self.mq._advance_flush_time.assert_not_called()

    def test_gc_only_while_low(self):
        from unittest.mock import patch
        def idle(*a):return True
        idle.__module__='extras.garbage_collection'
        idle.__qualname__='GarbageCollection._handle_idle'
        self.r._idle_callback=idle
        self.run_macro('TOOLHEAD_PRIME_COMPLETE EXIT_X=366')
        with patch('gc.get_count',return_value=(700,11,11)):
            self.assertFalse(self.r._idle_callback(20.,19.9))
            self.clock+=.36
            self.assertTrue(self.r._idle_callback(self.clock,19.9))
        self.f.shutdown()
        self.assertIs(self.r._idle_callback,idle)

    def test_legacy_and_cancel(self):
        self.f.requested=True
        self.run_macro('TOOLHEAD_PRIME_COMPLETE EXIT_X=366')
        self.f.requested=False
        del self.head.motion_queuing
        self.run_macro('_DOCK_CHECK_BEFORE_EXIT TOOL=0')
        self.r.register_timer.assert_not_called()
