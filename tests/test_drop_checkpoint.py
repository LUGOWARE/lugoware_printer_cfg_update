"""Offline stage-three pause and in-place recovery."""
import unittest
from types import SimpleNamespace as N
from unittest.mock import Mock
import test_aux_drop_hold as fixtures
from lugo_dock_recovery import DockRecovery


class Checkpoints(unittest.TestCase):
    def rig(self):
        f=fixtures.DropTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.v.cancel.toolhead_adapter=f.a
        f.a.nozzle_heater.mcu_pwm=f.v.h.mcu_pwm
        f.a.nozzle_heater.min_pwm_change=.05
        def send(t,value):
            if abs(f.a.nozzle_heater.last_pwm_value-value)>=f.a.nozzle_heater.min_pwm_change:
                f.a.nozzle_heater.last_pwm_value=value
        f.a.nozzle_heater.set_pwm=Mock(side_effect=send)
        return f

    def test_nozzle_off_and_no_motion(self):
        f=self.rig()
        f.a.nozzle_heater.last_pwm_value=.01
        f.trigger()
        self.assertEqual(f.a.nozzle_heater.last_pwm_value,0)
        self.assertEqual(f.a.nozzle_heater.min_pwm_change,.05)
        f.step(110)
        self.assertEqual(f.h.phase,'inspection')
        self.assertEqual(f.sd.file_position,1234)
        f.v.pause.cmd_RESUME.assert_not_called()
        f.v.cancel.dock_recovery.park_print_hold.assert_not_called()

    def test_no_independent_proof(self):
        for proof in (None,False):
            f=self.rig()
            if proof is None:del f.v.objects['lugo_verified_prime']
            else:f.v.objects['lugo_verified_prime'].safe.return_value=False
            f.trigger()
            f.step(110)
            self.assertEqual(f.h.phase,'inspection')
            self.assertFalse(f.v.shutdown)
            self.assertTrue(f.v.pause.is_paused)
            self.assertEqual(f.h.pose[2],1234)
            self.assertEqual(f.h.pose[1],f.v.objects['gcode_move'].saved_states['PAUSE_STATE'])
            self.assertEqual(f.v.h.target_temp,0.)
            self.assertTrue(f.h.locked())
            self.assertFalse(f.sd.is_active())
            f.v.pause.cmd_RESUME.assert_not_called()

    def test_recheck_during_pause(self):
        for change in ('extrusion','offset','next','command','tool','origin','feed','proof',
                       'time','timestamp','owner','cancel','connected','state','file'):
            with self.subTest(change=change):
                f=self.rig()
                f.trigger()
                f.step(35)
                self.assertEqual(f.h.phase,'observing')
                m=f.v.objects['gcode_move']
                if change=='extrusion':m.last_position[3]+=2
                if change=='offset':f.sd.file_position+=2
                if change=='next':f.sd.next_file_position+=1
                if change=='command':m.allow_absolute_extrude=True
                if change=='tool':f.v.tool=0
                if change=='origin':m.base_position[2]=1.
                if change=='feed':m.speed_factor=.025
                if change=='proof':f.v.objects['lugo_verified_prime'].safe.return_value=False
                if change=='time':f.t+=2.
                if change=='timestamp':
                    f.a.source.last_read_time=float('nan')
                    f.h.tick(f.t)
                if change=='owner':f.v.pause.pause_command_sent=False
                if change=='cancel':f.v.cancel.requested=True
                if change=='connected':f.v.state='disconnected'
                if change=='state':m.saved_states['PAUSE_STATE']['last_position'][1]+=1.
                if change=='file':f.sd.current_file=object()
                f.step(80)
                self.assertEqual(f.v.h.target_temp,0.)
                f.v.pause.cmd_RESUME.assert_not_called()

    def test_second_fall_while_off(self):
        f=self.rig()
        f.trigger()
        f.step(5)
        f.a.inspect_intermediate(f.t+.01,202.)
        f.a.inspect_intermediate(f.t+.05,186.)
        self.assertTrue(f.v.shutdown)
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_pause_guard(self):
        f=self.rig()
        f.trigger()
        f.step(2)
        gate=DockRecovery.__new__(DockRecovery)
        gate.fast=f.v.cancel
        gate.gcode=N(error=ValueError)
        for cmd in ('RESUME','BASE_RESUME','M24','TOOLHEAD_RESUME_DOCK','CLEAR_PAUSE'):
            with self.assertRaises(ValueError):gate.before_line(cmd,cmd,1)
        for cmd in ('M112','CANCEL_PRINT','TURN_OFF_HEATERS'):
            gate.before_line(cmd,cmd,1)

    def test_never_resume_after_sensor_rebound(self):
        f=self.rig()
        f.trigger()
        f.v.pause.cmd_RESUME=Mock()
        f.step(100)
        self.assertFalse(f.v.shutdown)
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_disconnected_and_faults_keep_priority(self):
        f=self.rig()
        f.trigger()
        f.step(3)
        f.a.sample(f.t+.01,'connected',320.)
        self.assertTrue(f.v.shutdown)
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_manual_inspection_never_moves_without_joint_proof(self):
        f=self.rig()
        f.v.objects['lugo_verified_redock']=N(can_redock=lambda *a:True)
        del f.v.objects['lugo_verified_prime']
        f.trigger()
        f.step(110,185.)
        self.assertEqual(f.h.phase,'inspection')
        f.v.cancel.dock_recovery.park_print_hold.assert_not_called()
        self.assertFalse(f.v.shutdown)

    def test_nozzle_zero_command_failure_keeps_shutdown(self):
        f=self.rig()
        f.a.nozzle_heater.last_pwm_value=.1
        f.a.nozzle_heater.set_pwm.side_effect=RuntimeError('PWM not acknowledged')
        f.trigger()
        self.assertTrue(f.v.shutdown)
        self.assertEqual(f.a.nozzle_heater.min_pwm_change,.05)
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_broken_pause_capture(self):
        f=self.rig()
        f.trigger()
        f.v.pause.cmd_PAUSE=Mock()
        f.step(2)
        self.assertTrue(f.v.shutdown)
        f.v.pause.cmd_RESUME.assert_not_called()
