"""Auxiliary heater deadlines. Replay single late updates and interlocks."""
import unittest
import test_detachable_heater as fixture


class Deadlines(unittest.TestCase):
    def setUp(self):
        self.rig = f = fixture.Tests()
        f.setUp()
        a, h = f.a, f.h
        a.heat_start, a.ramp_complete = 0., True
        h.get_pwm_delay = lambda: .100
        self.sent = []
        self.demand = .4
        h.last_pwm_value = .5
        h.pwm_time = None
        h.verify_mainthread_time = 100.
        def callback(t, temp):
            previous = h.pwm_time
            h.set_pwm(t, self.demand)
            if previous != h.pwm_time:
                self.sent.append((h.pwm_time + .100, h.last_pwm_value))
        a.callback = callback

    def sample(self, stamp, age, temp=200.):
        self.rig.now = stamp + age
        self.rig.a.sample(stamp, 'connected', temp)

    def test_logged_late_demands(self):
        for age in (.1014, .1110, .1835):
            self.setUp()
            self.sample(10., age)
            self.assertEqual(self.sent[-1][1], 0.)
            self.assertAlmostEqual(self.sent[-1][0], 10. + age + .040)
            self.sample(10.2, .009)
            self.assertAlmostEqual(self.sent[-1][0], 10.3)
            self.assertEqual(self.sent[-1][1], .4)
            self.assertFalse(self.rig.shutdown)

    def test_normal(self):
        self.sample(10., .059)
        self.assertEqual(self.sent, [(10.1, .4)])

    def test_repeated_expiry(self):
        self.sample(10., .1)
        self.sample(10.1, .1)
        self.assertTrue(self.rig.shutdown)

    def test_excessive_age(self):
        self.sample(10., .22)
        self.assertTrue(self.rig.shutdown)
        self.assertFalse(self.sent)

    def test_queued_sample_cannot_restore(self):
        self.sample(10., .11)
        self.sample(10.1, .025)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[-1][1], 0.)

    def test_late_start(self):
        self.rig.h.last_pwm_value = 0.
        self.sample(10., .11)
        self.assertFalse(self.sent)
        self.assertFalse(self.rig.shutdown)

    def test_cancel_after_miss(self):
        self.sample(10., .11)
        self.rig.h.set_temp(0.)
        self.sample(10.2, .009)
        self.assertEqual(self.rig.h.last_pwm_value, 0.)

    def test_stop_and_fault(self):
        self.rig.h.last_pwm_value = .01
        self.sample(10., .12)
        self.assertEqual(self.rig.h.last_pwm_value, 0.)
        self.sample(10.2, .009, 350.)
        self.assertTrue(self.rig.shutdown)

    def test_off_keeps_original_time(self):
        self.demand = 0.
        self.sample(10., .08)
        self.assertEqual(self.sent, [(10.1, 0.)])

    def test_overdue_off_is_fatal(self):
        self.demand = 0.
        self.sample(10., .11)
        self.assertTrue(self.rig.shutdown)

    def test_watchdog_wins(self):
        self.rig.h.verify_mainthread_time = 9.
        self.sample(10., .01)
        self.assertEqual(self.sent, [(10.1, 0.)])

    def test_missed_then_open(self):
        self.sample(10., .11)
        self.rig.now = 10.2
        self.rig.detach()
        self.assertEqual(self.rig.h.last_pwm_value, 0.)
        self.assertEqual(self.rig.h.target_temp, 0.)

    def test_late_increase(self):
        for age in (.061, .10141, .1099, .110, .1199):
            self.setUp()
            self.rig.h.last_pwm_value = .2
            self.sample(10., age)
            self.assertAlmostEqual(self.sent[0][0], min(10.16, 10. + age + .06))
            self.assertEqual(self.sent[0][1], .4)
            self.rig.a.stop_aux_output(self.rig.now)
            self.assertEqual(self.rig.h.last_pwm_value, 0.)
            self.assertGreater(self.rig.h.pwm_time + .1, self.sent[0][0])
            self.assertAlmostEqual(self.rig.h.pwm_time, self.rig.now)

    def test_too_late_increase(self):
        for age in (.120, .1201, .183482):
            self.setUp()
            self.rig.h.last_pwm_value = .2
            self.sample(10., age)
            self.assertEqual(self.sent[0][1], 0.)

    def test_normal_increase(self):
        self.rig.h.last_pwm_value = .2
        self.sample(10., .015)
        self.assertAlmostEqual(self.sent[0][0], 10.1)

    def test_watchdog_near_expiry(self):
        self.rig.h.last_pwm_value = .2
        self.rig.h.verify_mainthread_time = 10.02
        self.sample(10., .085)
        self.assertEqual(self.sent[0][1], 0.)

    def test_unpowered_start_not_retimed(self):
        self.rig.h.last_pwm_value = 0.
        self.sample(10., .081)
        self.assertFalse(self.sent)

    def test_reduction_preserves_deadline(self):
        self.sample(10., .02)
        self.assertAlmostEqual(self.sent[-1][0], 10.1)
        self.demand = .3
        self.sample(10.1, .07)
        self.assertEqual(self.sent[-1][1], 0.)
        self.assertAlmostEqual(self.sent[-1][0], 10.21)

    def test_off_after_extended_on(self):
        self.rig.h.last_pwm_value = .2
        self.sample(10., .101)
        self.demand = 0.
        self.sample(10.1, .01)
        self.assertAlmostEqual(self.sent[-1][0], 10.2)
        self.assertEqual(self.sent[-1][1], 0.)

    def test_all_increase_boundaries(self):
        for ms in range(61, 200):
            self.setUp()
            self.rig.h.last_pwm_value = .2
            self.sample(10., ms / 1000.)
            due, power = self.sent[0]
            if ms >= 120:
                self.assertEqual(power, 0.)
                continue
            self.assertEqual(power, .4)
            self.assertLessEqual(due, 10.200)
            self.assertGreaterEqual(min(10.2, self.rig.now + .1) - due, .039999)
            self.assertGreater(due - self.rig.now, .040)
