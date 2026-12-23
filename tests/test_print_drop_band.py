"""No hardware. Exercise the real hold and operator-confirmed recovery."""
import unittest
from unittest.mock import patch,Mock
import test_contact_resume as manual

class Band(unittest.TestCase):
    def rig(self):
        c=manual.Manual()
        self.addCleanup(c.doCleanups)
        with patch.object(manual.fixture.Contact,'settle',lambda _:None):
            c.setUp()
        for _ in range(12):
            self.feed(c,207.)
        c.a.watch_print_temperature(c.f.t)
        return c

    def feed(self,c,temp,n=1,duty=.3):
        for _ in range(n):
            f=c.f
            f.t=round(f.t+.1,3)
            f.temp=temp
            c.v.now=f.t
            c.a.source.last=c.a.source.last_read_time=f.t
            c.v.h.last_pwm_value=duty
            c.a.sample(f.t,'connected',temp)

    def trip(self,c):
        self.assertFalse(c.v.shutdown)
        self.assertTrue(c.f.sd.must_pause_work)
        self.assertTrue(c.f.h.active)
        self.assertEqual((c.v.h.target_temp,c.v.h.last_pwm_value,c.c.n.target_temp,c.c.n.last_pwm_value),(0,)*4)
        self.assertFalse(c.events)

    def test_hold_and_manual_resume(self):
        for repeat in (False,True):
            with self.subTest(repeat=repeat):
                c=self.rig()
                self.feed(c,185.5,10 if repeat else 50)
                self.assertFalse(c.f.sd.must_pause_work)
                if repeat:
                    self.feed(c,197.,12)
                    self.feed(c,207.)
                self.feed(c,185.5)
                self.trip(c)
                self.assertIn('repeated' if repeat else 'persistent',c.f.h.reason)
                c.v.print_state='paused'
                c.f.guard='armed'
                c.f.step(55,185.5)
                self.assertTrue(c.v.pause.is_paused)
                self.assertFalse(c.rec.available())
                self.assertFalse(c.events)
                c.v.detach()
                c.f.step(4,None)
                self.assertTrue(c.rec.available())
                self.assertFalse(c.events)
                c.resume()
                self.assertEqual(c.f.h.phase,'resumed')
                self.assertEqual(c.f.pos[:3],[110.,80.,12.])
                c.v.pause.cmd_RESUME.assert_called_once()

    def test_one_event_many_samples(self):
        c=self.rig()
        self.feed(c,186.,12)
        self.feed(c,195.,50)
        self.assertFalse(c.f.sd.must_pause_work)
        self.assertFalse(c.v.shutdown)

    def test_high_duty_and_30_first(self):
        for temp,duty in [(177.,.3),(180.,1.)]:
            c=self.rig()
            self.feed(c,200.,1,duty)
            self.feed(c,temp,1,duty)
            self.trip(c)
            self.assertNotIn('persistent',c.f.h.reason)

    def test_existing_two_seconds(self):
        c=self.rig()
        c.a.queue_print_fault=Mock()
        c.a.watch_print_temperature(c.f.t)
        for _ in range(22):
            self.feed(c,184.)
            c.a.watch_print_temperature(c.f.t)
        c.a.queue_print_fault.assert_called_once()
        self.assertEqual(c.v.h.target_temp,0.)

    def test_restart_context(self):
        for key in ('file','tool','target','cancel','phase','pause','gap'):
            with self.subTest(key=key):
                c=self.rig()
                self.feed(c,185.5)
                if key=='file': c.f.sd.current_file=object()
                if key=='tool': c.v.tool=c.v.cancel.slot=2
                if key=='target': c.v.h.target_temp=201.
                if key=='cancel': c.v.cancel.requested=True
                if key=='phase': c.v.cancel.phase='parking'
                if key=='pause': c.v.print_state='paused'
                if key=='gap': c.f.t+=2.
                self.feed(c,197.,12)
                c.v.cancel.requested=False
                c.v.cancel.phase='docked'
                c.v.print_state='printing'
                self.feed(c,207.)
                self.feed(c,185.5)
                self.assertFalse(c.f.sd.must_pause_work)
                self.assertFalse(c.v.shutdown)

    def test_recovery_failures(self):
        for fail in ('dock','prime','cancel','cold','xy'):
            with self.subTest(fail=fail):
                c=self.rig()
                self.feed(c,185.5,51)
                self.trip(c)
                c.v.print_state='paused'
                c.f.guard='armed'
                c.f.step(55,185.5)
                c.v.detach()
                c.f.step(4,None)
                self.assertTrue(c.rec.available())
                c.failure=fail
                with self.assertRaises(RuntimeError):
                    c.resume()
                self.assertEqual((c.c.n.target_temp,c.v.h.target_temp),(0.,0.))
                c.v.pause.cmd_RESUME.assert_not_called()
                self.assertTrue(c.f.h.locked())

    def test_no_confirmation_while_attached(self):
        c=self.rig()
        self.feed(c,185.5,51)
        self.trip(c)
        c.v.print_state='paused'
        c.f.guard='armed'
        c.f.step(55,185.5)
        with self.assertRaises(RuntimeError):
            c.resume()
        self.assertFalse(c.events)
        self.assertTrue(c.v.pause.is_paused)
        self.assertIsNotNone(c.rec.record)

    def test_rise_and_open_override_wait(self):
        for mode in ('rise','open','short'):
            with self.subTest(mode=mode):
                c=self.rig()
                self.feed(c,185.5)
                if mode=='rise':
                    self.feed(c,220.)
                    self.assertTrue(c.v.shutdown)
                elif mode=='open':
                    c.v.detach()
                    self.assertTrue(c.f.sd.must_pause_work)
                else:
                    c.a.sample(c.f.t+.1,'short_circuit',None)
                    self.assertTrue(c.v.shutdown)
                self.assertEqual(c.v.h.target_temp,0.)
                self.assertFalse(c.events)

    def test_no_monitoring_has_no_motion_fallback(self):
        c=self.rig()
        c.f.guard='needs_calibration'
        self.feed(c,185.5,51)
        self.assertTrue(c.v.shutdown)
        self.assertEqual(c.v.h.target_temp,0.)
        self.assertFalse(c.events)

    def test_rebound_only_after_verified_drop(self):
        for endpoint in (199.,200.):
            with self.subTest(endpoint=endpoint):
                c=self.rig()
                self.feed(c,179.)
                self.feed(c,endpoint)
                self.feed(c,200.,55)
                self.assertFalse(c.v.shutdown or c.f.sd.must_pause_work or c.events)
        c=self.rig()
        self.feed(c,179.)
        self.feed(c,200.)
        self.feed(c,179.)
        self.trip(c)
        self.assertIn('repeated',c.f.h.reason)

    def test_no_exception_outside_same_episode(self):
        for change in ('job','phase','target','tool','gap','pause','cancel','off'):
            with self.subTest(change=change):
                c=self.rig()
                self.feed(c,179.)
                if change=='job': c.f.sd.current_file=object()
                if change=='phase': c.v.cancel.phase='docking'
                if change=='target': c.v.h.target_temp=210.
                if change=='tool': c.v.tool=c.v.cancel.slot=0
                if change=='gap': c.f.t+=.4
                if change=='pause': c.v.print_state='paused'
                if change=='cancel': c.v.cancel.requested=True
                if change=='off': c.a.heat_off_sequence+=1
                self.feed(c,200.)
                self.assertTrue(c.v.shutdown)

    def test_rebound_absolute_limit(self):
        c=self.rig()
        self.feed(c,179.)
        self.feed(c,200.,12)
        self.assertFalse(c.v.shutdown)
        self.feed(c,209.,12)
        self.assertFalse(c.v.shutdown)
        self.feed(c,220.)
        self.assertTrue(c.v.shutdown)
        self.assertEqual(c.v.h.target_temp,0.)

    def test_no_rebound_for_normal_rise(self):
        c=self.rig()
        self.feed(c,222.)
        self.feed(c,242.)
        self.assertTrue(c.v.shutdown)

    def test_exact_target_ceiling(self):
        for end in (249.,250.,250.01,251.,255.,269.99,270.,280.):
            for path in ((221.,),(229.,250.),(235.,221.),(221.,250.,255.)):
                with self.subTest(end=end,path=path):
                    self.check_target_case(path,end,end>=270.)

    def check_target_case(self,path,end,trip):
        c=self.rig()
        c.v.h.target_temp=c.c.n.target_temp=250.
        self.feed(c,223.,12)
        self.feed(c,238.,12)
        self.feed(c,250.,12)
        c.a.watch_print_temperature(c.f.t)
        for sample in path:
            self.feed(c,sample)
            self.assertFalse(c.v.shutdown)
        self.feed(c,end)
        self.assertEqual(bool(c.v.shutdown),trip)
        if not trip:
            self.assertFalse(c.f.sd.must_pause_work or c.events)
            self.assertEqual(c.v.h.target_temp,250.)
        if trip:
            self.assertIn('rapid temperature rise',c.v.shutdown[0])

    def test_intermediate_adc_rebound_and_overshoot(self):
        c=self.rig()
        self.feed(c,179.)
        c.a.inspect_intermediate(c.f.t+.01,200.)
        self.assertFalse(c.v.shutdown)
        self.feed(c,201.)
        self.assertFalse(c.v.shutdown)
        self.feed(c,220.)
        self.assertTrue(c.v.shutdown)

    def test_secondary_rise_unchanged(self):
        c=self.rig()
        self.feed(c,177.)
        self.trip(c)
        c.v.print_state='paused'
        c.f.guard='armed'
        c.f.step(1,179.)
        c.f.step(1,200.)
        self.assertTrue(c.v.shutdown)
        self.assertFalse(c.events)

    def test_no_exception_during_warmup_or_pending_fault(self):
        for condition in ('warmup','fault','critical','sensor'):
            with self.subTest(condition=condition):
                c=self.rig()
                if condition=='warmup': c.a.print_heat_ready=False
                self.feed(c,179.)
                if condition=='fault': c.a.pending_print_fault=('unsafe',)
                if condition=='critical': c.v.cancel.critical=True
                if condition=='sensor': c.a.valid_samples=0
                self.feed(c,200.)
                self.assertTrue(c.v.shutdown)

    def test_existing_high_temperature_timer_after_rebound(self):
        c=self.rig()
        c.a.queue_print_fault=Mock()
        self.feed(c,179.)
        self.feed(c,215.)
        self.assertFalse(c.v.shutdown)
        for _ in range(22):
            c.a.watch_print_temperature(c.f.t)
            if c.a.queue_print_fault.called:
                break
            self.feed(c,215.)
        c.a.queue_print_fault.assert_called_once()
        self.assertEqual(c.v.h.target_temp,0.)

    def test_high_pwm_preempts_rebound(self):
        c=self.rig()
        self.feed(c,200.,12,1.)
        self.feed(c,171.,1,1.)
        self.trip(c)
        self.assertIn('high PWM',c.f.h.reason)

    def test_small_drop_rebound(self):
        for low in (230.01,231.,235.,240.,245.):
            for end in (250.,255.,269.99,270.,280.):
                for path in ((low,), (low,low+1.), (low,249.,250.), (low,249.,260.)):
                    with self.subTest(path=path,end=end):
                        self.check_target_case(path,end,end>=270.)

    def test_overlapping_recoveries(self):
        for end in (260.,269.99,270.):
            self.check_target_case((257.65,249.95,248.47,252.27,244.45,238.65),end,end>=270.)

    def test_small_drop_without_continuity(self):
        for change in ('job','phase','target','tool','gap','pause','cancel','off','critical','sensor','warmup','fault'):
            with self.subTest(change=change):
                c=self.rig()
                self.feed(c,200.,12)
                if change=='warmup': c.a.print_heat_ready=False
                self.feed(c,181.)
                if change=='job': c.f.sd.current_file=object()
                if change=='phase': c.v.cancel.phase='docking'
                if change=='target': c.v.h.target_temp=210.
                if change=='tool': c.v.tool=c.v.cancel.slot=0
                if change=='gap': c.f.t+=.4
                if change=='pause': c.v.print_state='paused'
                if change=='cancel': c.v.cancel.requested=True
                if change=='off': c.a.heat_off_sequence+=1
                if change=='critical': c.v.cancel.critical=True
                if change=='sensor': c.a.valid_samples=0
                if change=='fault': c.a.pending_print_fault=('unsafe',)
                self.feed(c,205.)
                self.assertTrue(c.v.shutdown)

    def test_small_drop_unrelated_rise(self):
        self.check_target_case((231.,250.)+(249.,)*12,269.,True)
        self.check_target_case((245.01,),266.,True)
        self.check_target_case((249.,),269.,True)

    def test_small_drop_no_band_or_delay(self):
        c=self.rig()
        self.feed(c,200.,12)
        self.feed(c,181.)
        self.assertFalse(c.a.print_band.seen)
        self.feed(c,205.)
        self.assertFalse(c.v.shutdown)
        self.feed(c,183.)
        self.assertTrue(c.a.print_band.seen)
        self.assertFalse(c.f.sd.must_pause_work or c.v.shutdown)

    def test_small_drop_pwm_priority(self):
        c=self.rig()
        self.feed(c,200.,12,1.)
        self.feed(c,181.,1,1.)
        self.trip(c)
        self.assertIn('high PWM',c.f.h.reason)

    def test_new_rise_after_large_drop(self):
        for count in (1, 12, 45):
            with self.subTest(n=count):
                self.check_target_case((229.,250.)+(249.,)*count,269.,True)

    def test_decimal_boundary(self):
        self.check_target_case((249.9,),269.9,True)
        self.check_target_case((249.9,),269.899,False)

    def test_new_rise_after_partial_recovery(self):
        self.check_target_case((229.,249.)+(249.,)*12,269.,True)

    def test_multistep(self):
        self.check_target_case((231.,232.,249.),255.,False)
        self.check_target_case((229.,232.,249.),255.,False)
        self.check_target_case((229.,249.,260.),270.,True)
