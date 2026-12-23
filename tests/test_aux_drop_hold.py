"""Exercise only local fake heaters, file and pause state. No printer IO."""
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as N
from unittest import TestCase
from unittest.mock import Mock
import tempfile
import test_detachable_heater as fixture


class DropTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.v=fixture.Tests()
        v=self.v
        v.setUp()
        a=self.a=v.a
        self.h=a.drop_hold
        a.trace.directory=Path(self.tmp.name)
        self.addCleanup(self.join)
        v.print_state='printing'
        a.source.drop_recovery=True
        a.source.drop_observe_seconds=10.
        a.source.raw=.03
        a.source.gcode.create_gcode_command=lambda *args:None
        self.lock=nullcontext()
        self.lock.test=lambda:False
        a.source.gcode.get_mutex=lambda:self.lock
        self.temp=200.
        a.source.get_status=lambda t:dict(state=v.state,temperature=self.temp)
        self.pos=[110.,80.,12.,17.]
        self.sd=N(do_resume=Mock(),current_file=object(),file_position=1234,must_pause_work=False,
                  is_active=lambda:v.print_state=='printing',is_cmd_from_sd=lambda:False)
        v.cancel.sd=self.sd
        v.cancel.critical=False
        v.cancel.phase='docked'
        v.cancel.slot=1
        v.cancel.dock_recovery=Mock()
        v.cancel.dock_recovery.begin_print_hold=Mock(side_effect=lambda *x:setattr(v.cancel.dock_recovery,'record',{'kind':'print'}))
        v.pause.pause_command_sent=False
        v.pause.cmd_PAUSE=lambda g:setattr(v.pause,'is_paused',True)
        def resume(g):
            v.pause.is_paused=False
            v.print_state='printing'
        v.pause.cmd_RESUME=Mock(side_effect=resume)
        self.guard='monitoring'
        v.objects.update(toolhead=N(lookahead=N(is_empty=lambda:True),
                         get_status=lambda t:dict(position=self.pos,homed_axes='xyz',
                         print_time=10.,estimated_print_time=self.t)),
                         gcode_move=N(saved_states={'PAUSE_STATE':dict(a=2)}),
                         flex_xy_guard=N(get_status=lambda t:dict(state=self.guard)))
        n=a.nozzle_heater
        n.target_temp=n.last_temp=200.
        n.get_temp=lambda now:(n.last_temp,n.target_temp)
        n.last_pwm_value=0.
        n.can_extrude=True
        n.set_temp=lambda x:setattr(n,'target_temp',x)
        self.t=10.
        self.sd.next_file_position=self.sd.file_position
        v.objects['lugo_verified_prime']=N(safe=Mock(return_value=True))
        m=v.objects['gcode_move']
        state=dict(absolute_coord=True,allow_absolute_extrude=False,
                   last_position=self.pos[:],base_position=[0.]*4,homing_position=[0.]*4,
                   speed=100.,speed_factor=1./60.,extrude_factor=1.)
        m.saved_states['PAUSE_STATE']=state
        for k,value in state.items():
            setattr(m,k,value[:] if isinstance(value,list) else value)

    def join(self):
        if self.a.trace.writer:
            self.a.trace.writer.join(2.)

    def trigger(self):
        for i in range(60):
            self.a.sample(4.+i*.1,'connected',201.)
        self.a.source.raw=.051
        self.a.inspect_intermediate(10.,171.)
        self.assertEqual(self.v.h.last_pwm_value,0.)
        self.assertEqual(self.v.h.target_temp,0.)
        self.v.print_state='paused'
        self.guard='armed'

    def step(self,count,temp=200.):
        self.temp=temp
        for _ in range(count):
            self.t+=.1
            self.v.now=self.t
            self.a.source.last=self.a.source.last_read_time=self.t
            self.a.source.raw=.03
            self.a.sample(self.t,self.v.state,temp)
            self.v.h.set_pwm(self.t,.1 if self.v.h.target_temp else 0.)
            if self.h.active and not self.v.shutdown:
                self.h.tick(self.t)

    def test_trace(self):
        self.trigger()
        self.join()
        data=json.loads(next(Path(self.tmp.name).glob('*.json')).read_bytes())
        self.assertEqual(len(data['samples']),51)
        self.assertEqual(data['samples'][0][0],5.)
        self.assertEqual(data['samples'][-1],[10.,.051,171.,'connected',200,.7,False])
        self.assertEqual(data['trigger']['command_pwm'],.7)
        self.assertEqual(data['position'],self.pos)

    def test_recovery_stays_paused(self):
        self.trigger()
        self.step(49)
        self.assertEqual(self.h.monitor.drop_limit,15.)
        self.assertEqual(self.h.phase,'observing')
        self.assertIsNone(self.h.trend_result)
        self.assertEqual(self.v.h.target_temp,0.)
        self.step(2)
        self.assertEqual(self.h.trend_result,'recovered')
        self.assertEqual((self.h.low,self.h.high),(171.,200.))
        self.assertEqual(self.h.phase,'inspection')
        self.step(150)
        self.v.pause.cmd_RESUME.assert_not_called()
        self.assertTrue(self.v.pause.is_paused)
        self.assertFalse(self.v.shutdown)
        self.a.sample(self.t+.1,'connected',180.)
        self.assertTrue(self.v.shutdown)
        self.join()
        self.assertEqual(len(list(Path(self.tmp.name).glob('*.json'))), 1)

    def test_ten_seconds(self):
        self.trigger()
        self.step(51,181.)
        self.assertEqual(self.h.trend_result,'persistent')
        self.step(48,181.)
        self.assertEqual(self.h.phase,'inspection')
        self.step(2,181.)
        self.assertEqual(self.h.phase,'inspection')
        self.v.cancel.dock_recovery.park_print_hold.assert_not_called()
        self.v.pause.cmd_RESUME.assert_not_called()
        self.assertEqual(self.v.h.target_temp,0.)

    def test_rack_proof_required(self):
        self.v.objects['lugo_verified_redock']=N(can_redock=lambda *x:False)
        self.test_ten_seconds()

    def test_single_park_check_is_insufficient(self):
        self.trigger()
        self.v.objects['lugo_verified_redock']=N(can_redock=lambda *x:True,verified_park=lambda *x:True)
        self.step(103,181.)
        self.v.cancel.dock_recovery.park_print_hold.assert_not_called()
        self.v.cancel.dock_recovery.resume_print.assert_not_called()

    def test_position(self):
        self.trigger(); self.step(4); self.pos[0]+=1; self.step(1)
        self.assertTrue(self.v.shutdown)

    def test_cancel(self):
        self.trigger(); self.step(20);self.v.cancel.requested=True; self.step(1)
        self.assertEqual(self.h.phase,'cancelled')
        self.assertEqual(self.v.h.target_temp,0.)
        self.v.pause.cmd_RESUME.assert_not_called()

    def test_open(self):
        self.trigger();self.step(4);self.v.state='disconnected';self.step(1)
        self.assertTrue(self.v.shutdown)

    def test_new_file(self):
        self.trigger();self.step(4);self.sd.current_file=object();self.step(1)
        self.assertTrue(self.v.shutdown)

    def test_no_stale_heat(self):
        self.trigger();self.step(25);self.a.nozzle_heater.get_temp=lambda t:(0,200)
        self.step(660)
        self.assertFalse(self.v.shutdown)
        self.assertTrue(self.v.pause.is_paused)
        self.v.pause.cmd_RESUME.assert_not_called()

    def test_repeated_intermediate(self):
        self.trigger()
        self.step(13)
        self.a.inspect_intermediate(self.t + .05, 183.)
        self.assertTrue(self.v.shutdown)
        self.v.pause.cmd_RESUME.assert_not_called()

    def test_manual_command(self):
        self.trigger()
        self.step(24)
        with self.assertRaises(RuntimeError): self.a.nozzle_heater.set_temp(215.)
        self.step(1)
        self.assertFalse(self.v.shutdown)
        self.assertEqual(self.a.nozzle_heater.target_temp,0.)
        self.assertEqual(self.v.h.target_temp, 0.)

    def test_frozen_clock(self):
        self.trigger()
        self.step(25)
        for _ in range(5):
            self.t += .1
            self.a.source.last = self.t
            if self.h.active:
                self.h.tick(self.t)
        self.assertTrue(self.v.shutdown)

    def test_file_logging_error(self):
        self.a.trace.save = Mock(side_effect=OSError('storage'))
        self.trigger()
        self.assertTrue(self.sd.must_pause_work)
        self.step(110)
        self.v.pause.cmd_RESUME.assert_not_called()

    def test_disabled(self):
        self.a.source.drop_recovery=False
        self.trigger()
        self.step(110)
        self.assertFalse(self.v.shutdown)
        self.assertTrue(self.v.pause.is_paused)
