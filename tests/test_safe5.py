"""Thermal pause integration. No device connection."""
import unittest
from types import SimpleNamespace as N
from unittest.mock import Mock
import test_drop_checkpoint as checks
from fast_cancel import FastCancel


class Safe5(unittest.TestCase):
    def rig(self):
        owner=checks.Checkpoints()
        self.addCleanup(owner.doCleanups)
        return owner.rig()

    def test_cancel_cleanup_without_motion(self):
        for kind in ('contact','inspection','observing'):
            for tick in (False,True):
                with self.subTest(kind=kind,tick=tick):
                    f=self.rig()
                    v=f.v
                    if kind=='contact':
                        v.detach()
                        v.print_state='paused'
                        f.guard='armed'
                        f.step(4,None)
                    else:
                        f.trigger()
                        f.step(110 if kind=='inspection' else 35,185. if kind=='inspection' else 200.)
                    self.assertEqual(f.h.phase,'contact_inspection' if kind=='contact' else kind)
                    fast=v.cancel
                    fast.requested=True
                    fast.gcode=f.a.source.gcode
                    fast.gcode.run_script_from_command=Mock()
                    fast.printer=f.a.printer
                    fast.heaters=Mock()
                    fast.sd.work_timer=None
                    fast.sd.do_cancel=lambda:setattr(fast.sd,'current_file',None)
                    v.pause.cmd_CANCEL_PRINT=Mock()
                    v.objects['toolhead'].wait_moves=Mock()
                    if tick:
                        f.h.tick(f.t+.01)
                    self.assertTrue(f.h.locked())
                    with self.assertRaises(RuntimeError): fast.sd.do_resume()
                    FastCancel.finish(fast,f.t)
                    fast.gcode.run_script_from_command.assert_not_called()
                    fast.heaters.turn_off_all_heaters.assert_called_once()
                    self.assertFalse(f.h.locked())
                    self.assertIsNone(fast.sd.current_file)
                    self.assertFalse(fast.requested)
                    self.assertFalse(v.shutdown)
                    self.assertEqual((f.a.nozzle_heater.target_temp,v.h.target_temp),(0.,0.))

    def test_no_record_no_release(self):
        f=self.rig()
        f.v.cancel.dock_recovery.record=None
        f.v.cancel.dock_recovery.begin_print_hold=Mock()
        f.trigger()
        f.step(125,185.)
        self.assertIsNone(f.v.cancel.dock_recovery.record)
        self.assertTrue(f.h.locked())
        self.assertFalse(f.v.shutdown)
        with self.assertRaises(RuntimeError): f.sd.do_resume()
        with self.assertRaises(RuntimeError): f.a.nozzle_heater.set_temp(220.)
        gate=checks.DockRecovery.__new__(checks.DockRecovery)
        gate.fast=f.v.cancel
        gate.gcode=N(error=ValueError)
        for cmd in ('M24','G28','M84','M18','BASE_RESUME','G0','G1','SDCARD_RESET_FILE',
                    'SAVE_GCODE_STATE','RESTORE_GCODE_STATE','M104','M109','M26','M23','T1'):
            with self.assertRaises(ValueError):gate.before_line(cmd,cmd,1)
        for cmd in ('TURN_OFF_HEATERS','M112','FAST_CANCEL','CANCEL_PRINT','M105'):
            gate.before_line(cmd,cmd,1)
        f.a.watchdog(f.t+.01)
        self.assertEqual((f.a.nozzle_heater.target_temp,f.v.h.target_temp),(0.,0.))

    def test_mid_warmup_drop(self):
        f=self.rig()
        f.a.source.drop_recovery=False
        f.a.sample(9.9,'connected',145.)
        f.a.inspect_intermediate(10.,125.)
        self.assertTrue(f.sd.must_pause_work)
        f.v.print_state='paused'
        f.guard='armed'
        f.step(120,125.)
        self.assertEqual(f.h.phase,'inspection')
        self.assertFalse(f.v.shutdown)
        self.assertEqual((f.a.nozzle_heater.target_temp,f.v.h.target_temp),(0.,0.))
        f.v.cancel.dock_recovery.park_print_hold.assert_not_called()
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_late_recovery_stays_paused(self):
        f=self.rig()
        f.trigger()
        f.step(48,185.)
        f.step(4)
        self.assertEqual(f.h.trend_result,'persistent')
        self.assertEqual(f.h.phase,'inspection')
        f.step(8)
        self.assertEqual(f.h.phase,'inspection')
        f.step(55)
        self.assertEqual(f.h.phase,'inspection')
        f.v.pause.cmd_RESUME.assert_not_called()
