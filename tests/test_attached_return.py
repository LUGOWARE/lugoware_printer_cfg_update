"""Synthetic movement, independent interlock and material recipe. No device I/O."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
import test_aux_drop_hold as fixtures


class ReturnTests(unittest.TestCase):
    def rig(self,slot=0,z=12.):
        f=fixtures.DropTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        v,h,a=f.v,f.h,f.a
        f.pos[2]=z
        v.tool=v.cancel.slot=slot
        a.print_heat_ready=True
        v.objects['virtual_sdcard']=f.sd
        mover=v.objects['gcode_move']
        mover.last_position=list(f.pos)
        mover.saved_states['PAUSE_STATE']['last_position']=list(f.pos)
        mover.position_with_transform=lambda:list(f.pos)
        mover.get_status=lambda t:dict(position=list(f.pos),gcode_position=list(f.pos),
            absolute_coordinates=True,absolute_extrude=True,speed_factor=1.,extrude_factor=1.,
            homing_origin=[0.,0.,0.,0.])
        head=v.objects['toolhead']
        status=head.get_status
        head.get_status=lambda t:dict(status(t),axis_minimum=(-2,-2,-4),axis_maximum=(381,257,375))
        f.events=[]
        py=(248.5,178.5,108.5,38.5)[slot]
        # Only the station and axis limits model the W release. All other points
        # and the small synthetic purge are test fixtures, never defaults.
        f.verify=Mock()
        for name in ('warning','safe','approve','permit','arrived','clean'):
            getattr(f.verify,name).return_value=True
        f.verify.plan.return_value=dict(slot=slot,prime_only=True,prime=(367.5,py),
            clear_x=334.,purge=[(.6,40.),(.3,80.)],wipe=[(360.,py),(360.,py-1.)])
        v.objects['lugo_verified_prime']=f.verify
        from lugo_dock_recovery import DockRecovery
        gate=DockRecovery.__new__(DockRecovery)
        gate.fast=v.cancel
        gate.fast.toolhead_adapter=a
        gate.gcode=NS(error=ValueError)
        def issue(cmd):
            for line in cmd.splitlines():
                gate.before_line(line,line.split()[0],1)
            f.events.append((h.phase,f.t,cmd))
            for line in cmd.splitlines():
                if line.startswith('G1 '):
                    for item in line.split()[1:]:
                        if item[0] in 'XYZ':
                            f.pos['XYZ'.index(item[0])]=float(item[1:])
                        if item[0]=='E':
                            f.pos[3]+=float(item[1:])
        a.source.gcode.run_script_from_command=issue
        return f

    def warn(self,f,count=52):
        for i in range(count):
            f.v.now=f.t=10.+i*.1
            f.a.source.last=f.a.source.last_read_time=f.t
            f.temp=194.
            f.h.mild(f.t)
            if f.h.active:
                f.v.print_state='paused'
                f.guard='armed'
                break

    def test_transient(self):
        f=self.rig()
        self.warn(f,50)
        f.temp=200.
        f.h.mild(f.t)
        self.assertIsNone(f.h.watch)
        self.assertFalse(f.h.active)
        self.assertFalse(f.events)

    def test_no_interlock(self):
        f=self.rig()
        del f.v.objects['lugo_verified_prime']
        self.warn(f)
        self.assertFalse(f.events)
        self.assertFalse(f.h.active)

    def test_live_watchdog_orders_checks_before_warning(self):
        f=self.rig()
        f.a.source.sync_manual_preheat=False
        for i in range(52):
            f.v.now=f.t=10.+.1*i
            f.temp=200. if not i else 194.
            f.a.source.last=f.a.source.last_read_time=f.t
            f.a.watchdog(f.t)
            if i<51:self.assertFalse(f.h.active)
        self.assertTrue(f.h.active)
        self.assertEqual(f.v.h.target_temp,0.)
        self.assertFalse(f.events)
        self.assertFalse(f.v.shutdown)

    def test_existing_fast_protection(self):
        f=self.rig()
        self.warn(f,20)
        f.a.sample(f.t,'connected',200.)
        f.a.sample(f.t+.1,'connected',170.)
        self.assertEqual(f.v.h.target_temp,0.)
        self.assertTrue(f.h.locked())
        self.assertFalse(f.events)

    def test_stationary_for_all_slots_and_clearances(self):
        for slot in range(4):
            for z in (12.,374.):
                with self.subTest(slot=slot,z=z):
                    f=self.rig(slot,z)
                    self.warn(f)
                    f.step(180,200.)
                    self.assertEqual(f.h.phase,'inspection')
                    self.assertTrue(f.v.pause.is_paused and f.sd.must_pause_work)
                    self.assertFalse(f.events or f.v.shutdown)
                    f.verify.plan.assert_not_called()
                    f.v.pause.cmd_RESUME.assert_not_called()
                    self.assertEqual((f.v.h.target_temp,f.a.nozzle_heater.target_temp),(0.,0.))

    def test_secondary_fault_remains_fatal(self):
        f=self.rig()
        self.warn(f)
        f.step(3,200.)
        f.step(1,180.)
        self.assertTrue(f.v.shutdown)
        self.assertFalse(f.events)
