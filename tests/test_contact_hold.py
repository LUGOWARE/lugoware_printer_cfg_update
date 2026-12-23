import unittest
from unittest.mock import Mock
import test_aux_drop_hold as fixture

class Contact(unittest.TestCase):
    def setUp(self):
        f=self.f=fixture.DropTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        a=self.a=f.a
        self.v=f.v
        self.n=n=a.nozzle_heater
        n.last_pwm_value=.02
        n.min_pwm_change=.05
        n.mcu_pwm=a.heater.mcu_pwm
        def pwm(t,p):
            if abs(p-n.last_pwm_value)>=n.min_pwm_change:
                n.last_pwm_value=p
        n.set_pwm=pwm
        f.sd.do_resume=Mock()
        self.v.objects['lugo_verified_redock']=Mock()
        self.v.objects['lugo_verified_redock'].can_redock.return_value=True

    def open(self):
        self.v.detach()
        self.assertEqual((self.n.target_temp,self.n.last_pwm_value,
                          self.v.h.target_temp,self.v.h.last_pwm_value),(0.,)*4)
        self.assertTrue(self.f.sd.must_pause_work)
        self.assertFalse(self.v.callbacks)

    def settle(self):
        self.open()
        self.v.print_state='paused'
        self.f.guard='armed'
        self.f.step(3,None)
        self.assertFalse(self.v.shutdown)
        self.assertTrue(self.v.pause.is_paused)
        self.assertEqual(self.f.h.phase,'contact_inspection')

    def test_keep(self):
        self.settle()
        self.f.step(120,None)
        self.v.state='connected'
        self.f.step(120)
        self.assertFalse(self.v.shutdown)
        self.assertTrue(self.f.h.active)
        self.assertEqual(self.f.sd.file_position,1234)
        self.assertEqual((self.n.target_temp,self.v.h.target_temp),(0.,0.))
        self.v.pause.cmd_RESUME.assert_not_called()
        self.v.cancel.dock_recovery.park_print_hold.assert_not_called()
        self.assertFalse(self.v.commands)

    def test_no_opt_in(self):
        self.a.source.drop_recovery=False
        self.settle()

    def test_guard(self):
        self.settle()
        with self.assertRaises(RuntimeError): self.f.sd.do_resume()
        with self.assertRaises(RuntimeError): self.n.set_temp(220.)
        with self.assertRaises(RuntimeError): self.v.h.set_temp(220.)

    def test_repeat(self):
        self.settle()
        self.v.state='connected'
        self.f.step(1)
        self.v.detach()
        self.assertFalse(self.v.shutdown)
        self.assertTrue(self.f.h.locked())
        self.assertEqual(self.f.h.opens,2)
        self.assertTrue(self.v.pause.is_paused)

    def test_cancel(self):
        self.settle()
        self.v.cancel.requested=True
        self.f.step(1,None)
        self.assertFalse(self.f.h.active)
        self.assertFalse(self.v.shutdown)

    def test_motion(self):
        self.settle()
        self.f.pos[1]+=1.
        self.f.step(1,None)
        self.assertTrue(self.v.shutdown)

    def test_worker_stuck(self):
        self.open()
        self.f.step(17,None)
        self.assertTrue(self.v.shutdown)

    def test_short(self):
        self.settle()
        self.a.sample(10.4,'short_circuit',None)
        self.assertTrue(self.v.shutdown)

    def test_hot(self):
        self.settle()
        self.a.sample(10.4,'connected',340.)
        self.assertTrue(self.v.shutdown)

    def test_drop_then_disconnect(self):
        self.f.trigger()
        self.v.detach()
        self.f.step(3,None)
        self.assertFalse(self.v.shutdown)
        self.assertEqual(self.f.h.phase,'contact_inspection')
        self.assertTrue(self.v.pause.is_paused)
        self.assertEqual((self.n.target_temp,self.v.h.target_temp),(0.,0.))

    def test_residual_pwm(self):
        self.n.target_temp=self.v.h.target_temp=0.
        self.settle()

    def test_zero_allowed(self):
        self.settle()
        self.n.set_temp(0.)
        self.v.h.set_temp(0.)
        self.assertEqual((self.n.target_temp,self.v.h.target_temp),(0.,0.))

    def test_stale(self):
        self.settle()
        self.a.source.last-=1.
        self.f.h.tick(self.f.t+.1)
        self.assertTrue(self.v.shutdown)

    def test_changed_job(self):
        self.settle()
        self.f.sd.current_file=object()
        self.f.step(1,None)
        self.assertTrue(self.v.shutdown)

    def test_no_sd(self):
        self.f.sd.current_file=None
        self.open()
        self.assertTrue(self.v.shutdown)

    def test_command_gate(self):
        from lugo_dock_recovery import DockRecovery
        self.settle()
        gate=DockRecovery.__new__(DockRecovery)
        gate.fast=self.v.cancel
        self.v.cancel.toolhead_adapter=self.a
        gate.gcode=self.a.source.gcode
        gate.gcode.error=RuntimeError
        for cmd in ('M24','BASE_RESUME','RESUME','CLEAR_PAUSE',
                    'TOOLHEAD_RESUME_DOCK','TOOLHEAD_RESUME_HOME_XY'):
            with self.assertRaises(RuntimeError): gate.before_line(cmd,cmd,1)
