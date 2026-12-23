import unittest
from unittest.mock import patch
import test_contact_resume as manual
import test_drop_checkpoint as fixtures

class Holds(unittest.TestCase):
    def rig(self):
        c=fixtures.Checkpoints()
        self.addCleanup(c.doCleanups)
        return c.rig()

    def test_powered_fall(self):
        for drop,dt in [(15,.2),(19.9,.2),(20,.2),(20,4.9)]:
            with self.subTest(drop=drop,dt=dt):
                f=self.rig()
                f.v.h.last_pwm_value=.95
                f.a.sample(10.-dt,'connected',200.)
                if dt>1.:
                    for j in range(1,5):
                        f.v.h.last_pwm_value=.95
                        f.a.sample(10.-dt+j,'connected',200.-j*3.)
                f.v.h.last_pwm_value=.95
                f.a.sample(10.,'connected',200.-drop)
                self.assertFalse(f.v.shutdown)
                self.assertTrue(f.sd.must_pause_work)
                self.assertEqual((f.v.h.target_temp,f.a.nozzle_heater.target_temp),(0.,0.))
                f.v.print_state='paused'
                f.guard='armed'
                f.step(55,200.-drop)
                self.assertTrue(f.v.pause.is_paused)
                self.assertFalse(f.v.shutdown)

    def test_low_gain(self):
        f=self.rig()
        for i in range(81):
            f.v.h.last_pwm_value=.95
            f.a.sample(2.+i/10.,'connected',150.)
        self.assertFalse(f.v.shutdown)
        self.assertTrue(f.sd.must_pause_work)
        self.assertEqual((f.v.h.target_temp,f.a.nozzle_heater.target_temp),(0.,0.))

    def test_three_open_events_off_only(self):
        c=manual.fixture.Contact()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.settle()
        for count in (2,3,4):
            c.v.state='connected'
            c.f.step(2)
            c.v.detach()
            c.f.step(2,None)
            self.assertTrue(c.v.pause.is_paused)
            self.assertFalse(c.v.shutdown)
            self.assertEqual((c.v.h.target_temp,c.n.target_temp),(0.,0.))
            self.assertEqual(c.f.h.opens,count)
        self.assertTrue(c.f.h.service_required)

    def test_drop_to_open_manual(self):
        c=manual.Manual()
        self.addCleanup(c.doCleanups)
        with patch.object(manual.fixture.Contact,'settle',lambda _:None):
            c.setUp()
        c.f.trigger()
        c.f.step(55,181.)
        c.v.detach()
        c.f.step(4,None)
        self.assertFalse(c.v.shutdown)
        self.assertTrue(c.rec.available())
        self.assertFalse(c.events)
        c.resume()
        self.assertEqual(c.f.h.phase,'resumed')
        self.assertEqual(c.f.pos[:3],[110.,80.,12.])

    def test_off_request_without_link_stays_off(self):
        f=self.rig()
        f.v.h.set_temp(0.)
        f.v.h.last_pwm_value=0.
        f.a.valid_samples=0
        f.v.state='disconnected'
        f.v.h.alter_target(210.)
        self.assertEqual((f.v.h.target_temp,f.v.h.last_pwm_value),(0.,0.))
        self.assertFalse(f.v.shutdown)

    def test_hot_repeat_does_not_allow_resume(self):
        c=manual.Manual()
        self.addCleanup(c.doCleanups)
        c.setUp()
        for _ in range(3):
            c.v.state='connected'
            c.f.step(1)
            c.v.detach()
            c.f.step(1,None)
        self.assertFalse(c.rec.available())
        with self.assertRaises(RuntimeError): c.resume()
        self.assertEqual(c.events,[])
        self.assertTrue(c.f.h.locked())

    def test_no_revival_by_reconnect(self):
        c=manual.Manual()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.v.state='connected'
        c.f.step(13)
        self.assertFalse(c.rec.available())
        self.assertTrue(c.v.pause.is_paused)
        self.assertFalse(c.events)
        c.v.detach()
        c.f.step(4,None)
        self.assertTrue(c.rec.available())
        with self.assertRaises(RuntimeError): c.resume()
        c.cmd.get_int=lambda k,d:2 if k=='CONFIRMED' else d
        c.resume()
        self.assertEqual(c.f.h.phase,'resumed')

    def test_xy_event_cannot_pause_new_job_of_same_name(self):
        import importlib.util
        from pathlib import Path
        from types import SimpleNamespace as N
        spec=importlib.util.spec_from_file_location('guard_pause',Path(__file__).parents[1]/'maintenance/toolhead_variant/xy/extras/flex_pause17.py')
        mod=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        calls=[]
        sd=N(current_file=object())
        actions=[]
        g=N(run_script=actions.append)
        p=N(lookup_object=lambda k,*a:sd if k=='virtual_sdcard' else g,is_shutdown=lambda:False)
        guard=N(p=p,info={},r=N(monotonic=lambda:0.,register_callback=calls.append),
                status=lambda *a:dict(state='printing',filename='test',is_paused=False))
        mod.schedule(guard,'T1','slip')
        sd.current_file=object()
        calls[0](0.)
        self.assertEqual(actions,[])

    def test_xy_duplicate_snapshot_cannot_home(self):
        import importlib.util,time
        from pathlib import Path
        spec=importlib.util.spec_from_file_location('guard_pause',Path(__file__).parents[1]/'maintenance/toolhead_variant/xy/extras/flex_pause17.py')
        mod=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        calls=[]
        snapshot=dict.fromkeys('paused queue_empty z_safe thermal_safe sensor_valid firmware_ready drivers_ok standstill heater_interlock clear tool_verified route_clear slot_verified dock_empty bed_clear attached'.split(), True)
        snapshot.update(dict.fromkeys('cancelled changing shutdown collision restore_required'.split(),False))
        snapshot.update(stamp=time.monotonic(),job='test',tool='T1',homing_id=1)
        mod.handle('slip','test','T1',lambda:snapshot,calls.append)
        self.assertEqual(calls,['pause'])

    def test_slow_fall_class(self):
        from detachable_heater_sensor import AuxiliaryHeatWatch
        for end, expected in ((185.,'early'),(180.,'20C')):
            watch=AuxiliaryHeatWatch()
            for i in range(5):
                watch.observe(i,200.-3*i,200.,1.,1.)
            self.assertIn(expected,watch.observe(5.,end,200.,1.,1.))

    def test_repeated_manual_recovery_same_job(self):
        c=manual.Manual()
        self.addCleanup(c.doCleanups)
        c.setUp()
        f=c.f
        for attempt in (1,2,3):
            self.assertTrue(c.rec.available())
            self.assertEqual(c.rec.record['id'],attempt)
            if attempt>1:
                with self.assertRaises(RuntimeError): c.resume()
                self.assertTrue(c.rec.available())
            c.cmd.get_int=lambda k,d,n=attempt:n if k=='CONFIRMED' else d
            c.resume()
            self.assertEqual(f.h.phase,'resumed')
            # The test pause backend only flips print state; mirror the real SD handoff.
            f.sd.must_pause_work=False
            c.v.pause.sd_paused=c.v.pause.pause_command_sent=False
            c.a.dock_stage=c.a.dock_exit=None
            f.guard='monitoring'
            f.sd.file_position+=16
            f.sd.next_file_position=f.sd.file_position
            c.v.detach()
            self.assertFalse(c.v.shutdown)
            self.assertTrue(f.sd.must_pause_work)
            c.v.print_state='paused'
            f.guard='armed'
            f.step(4,None)
            self.assertTrue(c.v.pause.is_paused)
            self.assertEqual(f.h.opens,attempt+1)
        self.assertFalse(c.rec.available())
        self.assertTrue(f.h.service_required)
        self.assertEqual((c.v.h.target_temp,c.c.n.target_temp),(0.,0.))
