import unittest
from types import SimpleNamespace as N
from unittest.mock import Mock
import test_detachable_heater as fixtures


class ManualHeat(unittest.TestCase):
    def setUp(self):
        f = self.f = fixtures.Tests()
        f.setUp()
        f.linked(200.)
        self.a, self.h = f.a, f.h
        self.a.trace.save = Mock()
        self.sd = f.objects['virtual_sdcard'] = N(is_active=lambda: False, current_file=None, do_resume=Mock())
        self.n = self.a.nozzle_heater
        self.n.last_pwm_value = .7
        self.n.mcu_pwm, self.n.min_pwm_change = f.h.mcu_pwm, .05
        self.n.set_pwm = lambda t, p: setattr(self.n, 'last_pwm_value', p)
        self.n.alter_target = self.n.set_temp
        self.a.source.gcode.respond_info = Mock()
        for i in range(4):
            self.sample(9.6+i*.1, 180.)

    def sample(self, t, temp, state='connected'):
        f = self.f
        f.now = self.a.source.last = self.a.source.last_read_time = t
        self.a.sample(t, state, temp)
        f.state = state

    def trigger(self, temp=155.):
        self.sample(10., temp)
        self.assertEqual((self.h.target_temp,self.h.last_pwm_value), (0,0))

    def recovered(self):
        for t in (10.1,10.2,10.3,10.4):
            self.sample(t, 180.)

    def test_stable_bounce_waits_for_inspection(self):
        self.trigger()
        self.recovered()
        self.a.watchdog(10.5)
        self.assertFalse(self.f.shutdown)
        self.assertTrue(self.h.get_status(10.5)['manual_inspection'])
        self.assertEqual((self.n.target_temp,self.n.last_pwm_value), (0,0))
        for request in (self.h.set_temp,self.n.set_temp,self.n.alter_target):
            with self.assertRaises(RuntimeError):
                request(200)
            request(0)
        self.h.alter_target(220)
        self.h.set_pwm(10.6,.8)
        self.assertEqual((self.h.target_temp,self.h.last_pwm_value), (0,0))
        with self.assertRaises(RuntimeError):
            self.sd.do_resume()
        self.assertFalse(self.f.commands)
        self.assertFalse(self.f.callbacks)
        for t in (10.6,10.7,10.8):
            self.sample(t,None,'disconnected')
        self.a.watchdog(10.81)
        self.assertFalse(self.h.get_status(10.81)['manual_inspection'])
        self.f.reconnect()
        self.assertEqual((self.n.target_temp,self.h.target_temp),(0,0))
        self.n.set_temp(200)
        self.a.watchdog(12.)
        self.assertEqual(self.h.target_temp,200)
        self.h.set_pwm(12.,1.)
        self.assertEqual(self.h.last_pwm_value,0)

    def test_sample_deadline_after_low_transition(self):
        self.trigger(-3.)
        self.recovered()
        self.sample(10.5,180.)
        self.assertFalse(self.f.shutdown)
        self.assertTrue(self.h.get_status(10.5)['manual_inspection'])

    def test_no_exception_for_unsafe_cases(self):
        for why in ('stale','short_circuit','invalid','hot','low','changing','active',
                    'cancel','paused','no_stats','pid','tool','pwm','print','stuck','burst'):
            with self.subTest(why=why):
                self.setUp()
                self.trigger()
                if why!='burst':
                    self.recovered()
                if why in ('stale','short_circuit','invalid'):
                    self.sample(10.5,None,why)
                elif why in ('hot','low'):
                    self.sample(10.5,301. if why=='hot' else -2.)
                elif why=='changing':
                    self.f.objects['gcode_macro TOOL_STATE'].get_status=lambda t:dict(active_tool=1,changing=1)
                elif why=='active':self.sd.is_active=lambda:True
                elif why=='cancel':self.f.cancel.requested=True
                elif why=='paused':self.f.pause.is_paused=True
                elif why=='no_stats':del self.f.objects['print_stats']
                elif why=='pid':self.h.control=object()
                elif why=='tool':self.f.tool=2
                elif why=='pwm':self.h.last_pwm_value=.1
                elif why=='print':self.f.print_state='printing'
                elif why=='stuck':self.n.set_pwm=lambda t,p:None
                self.a.watchdog(10.51)
                self.assertTrue(self.f.shutdown)


    def test_one_open_reading_does_not_release(self):
        self.trigger()
        self.recovered()
        self.a.watchdog(10.5)
        self.sample(10.6,None,'disconnected')
        self.a.watchdog(10.79)
        self.assertTrue(self.h.get_status(10.79)['manual_inspection'])

    def test_repeat_drop_during_inspection(self):
        self.trigger()
        self.recovered()
        self.a.watchdog(10.5)
        self.sample(10.6,150.)
        self.assertTrue(self.f.shutdown)

    def test_no_automatic_exception_for_print_transition(self):
        self.trigger()
        self.sample(10.10,180.)
        self.f.print_state = 'printing'
        self.a.watchdog(10.15)
        self.f.print_state = 'standby'
        for t in (10.2,10.3,10.4):
            self.sample(t,180.)
        self.a.watchdog(10.51)
        self.assertTrue(self.f.shutdown)

    def test_clean_manual_open_keeps_normal_reheat(self):
        self.trigger()
        for t in (10.1,10.2,10.3):
            self.sample(t,None,'disconnected')
        self.a.watchdog(10.31)
        self.f.reconnect()
        self.assertFalse(self.f.shutdown)
        self.assertEqual(self.h.target_temp,200.)
        self.h.set_pwm(12.,.8)
        self.assertEqual(self.h.last_pwm_value,0.)

    def test_stale_or_invalid_after_hold(self):
        for state in ('short_circuit','invalid','stale'):
            with self.subTest(state=state):
                self.setUp()
                self.trigger()
                self.recovered()
                self.a.watchdog(10.5)
                if state=='stale':
                    self.f.state='stale'
                    self.a.watchdog(13.)
                else:
                    self.sample(10.6,None,state)
                self.assertTrue(self.f.shutdown)
