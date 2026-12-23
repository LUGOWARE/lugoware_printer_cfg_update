import importlib.util, sys, unittest
from unittest.mock import patch
from unittest.mock import Mock
from types import SimpleNamespace as N
from pathlib import Path
spec=importlib.util.spec_from_file_location('adapter',Path(__file__).resolve().parents[1]/'maintenance/toolhead_variant/detachable_heater_sensor.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Tests(unittest.TestCase):
 def setUp(self):
  self.now=10.;self.state='connected';self.tool=1;self.print_state='standby';self.filename='a';self.shutdown=[];self.commands=[];self.callbacks=[]
  self.cancel=N(requested=False,cleaning=False,phase='normal',slot=-1)
  self.pause=N(is_paused=False)
  self.objects={'gcode_macro TOOL_STATE':N(get_status=lambda t:{'active_tool':self.tool}), 'print_stats':N(get_status=lambda t:{'state':self.print_state,'filename':self.filename}), 'fast_cancel':self.cancel,'pause_resume':self.pause}
  p=N(lookup_object=lambda key,default=None:self.objects.get(key,default),register_event_handler=lambda *a:None,command_error=RuntimeError,invoke_shutdown=self.shutdown.append,is_shutdown=lambda:bool(self.shutdown))
  g=N(register_command=lambda *a, **kw:None,respond_info=lambda *a:None,run_script=self.commands.append)
  reactor=N(monotonic=lambda:self.now,register_callback=self.callbacks.append)
  source=N(printer=p,gcode=g,reactor=reactor,get_status=lambda t:{'state':self.state},last=1.,
           sync_manual_preheat=True, begin_link_check=Mock())
  class Heater:
   target_temp=0.;last_pwm_value=0.;control=None;max_power=1.;min_pwm_change=.05
   def set_temp(h,v):h.target_temp=v
   def alter_target(h,v):h.target_temp=v
   def get_status(h,t):return {}
   def temperature_callback(h,t,v):pass
   def set_pwm(h,t,v):h.last_pwm_value=v;h.pwm_time=t;h.deadband_used=getattr(h,'min_pwm_change',None)
  self.h=Heater();self.h.mcu_pwm=N(get_mcu=lambda:N(estimated_print_time=lambda t:t))
  self.a=m.DetachableHeaterSensor(source,None);self.a.setup_minmax(0,300);self.a.setup_callback(self.h.temperature_callback);self.a.valid_samples=9
  self.a.nozzle_heater=N(target_temp=0.,control=None)
  self.a.manual_controls=()  # Manual target linking is exercised separately.
  self.h.set_temp(200);self.h.last_pwm_value=.7
 def test_repeat_contact_keeps_sealed_pause_and_disables_heaters(self):
  saved={'id':9,'sealed':True,'continuation':['G1 X20']}
  self.cancel.phase='dock_sensor_hold'
  self.cancel.dock_recovery=N(available=lambda:True, record=saved)
  self.pause.is_paused=True
  self.pause.cmd_PAUSE=Mock()
  nozzle=Mock()
  self.objects['extruder']=N(get_heater=lambda:nozzle)
  self.a.hold_dock(None,self.cancel,'contact',park_check=True)
  self.assertIs(self.cancel.dock_recovery.record,saved)
  self.pause.cmd_PAUSE.assert_not_called()
  self.assertTrue(self.cancel.dock_abort)
  nozzle.set_temp.assert_called_with(0.)
  self.assertEqual(self.h.target_temp,0.)

 def test_soft_start_limits_duty_without_forcing_heat(self):
  self.h.max_power = .8
  self.h.min_pwm_change = .04
  self.h.last_pwm_value = 0.
  self.a.valid_samples = 0
  for i in range(9):
   self.now = 10. + i/10
   self.a.sample(self.now, 'connected', 25.)
  start = self.now
  for elapsed, demand, expected in [(0.,1.,0.),(.5,1.,0.),(.6,1.,.8/30),
                                    (2.,1.,.4),(2.1,.1,.1),(3.5,.8,.8)]:
   self.now = start + elapsed
   self.a.sample(self.now, 'connected', 25.)
   self.h.set_pwm(self.now, demand)
   self.assertAlmostEqual(self.h.last_pwm_value, expected)
   self.assertEqual(self.h.min_pwm_change, .04)
  self.detach()
  self.reconnect()
  self.assertEqual(self.h.target_temp,0)
  self.h.set_temp(200)
  self.h.set_pwm(self.now, .8)
  self.assertEqual(self.h.last_pwm_value, 0.)
  self.h.set_pwm(self.now + 2., .8)
  self.assertAlmostEqual(self.h.last_pwm_value, .4)

 def test_small_pwm_off_bypasses_deadband(self):
  self.h.min_pwm_change = .05
  self.h.last_pwm_value = .025
  self.detach()
  self.assertEqual(self.h.deadband_used, 0.)
  self.assertEqual(self.h.min_pwm_change, .05)
  self.assertEqual(self.h.last_pwm_value, 0.)

 def test_last_ramp_step_is_not_lost_to_pwm_cache(self):
  self.h.set_pwm(10., 1.)
  self.h.set_pwm(13.4, 1.)
  self.h.set_pwm(13.5, 1.)
  self.assertEqual(self.h.deadband_used, 0.)
  self.assertEqual(self.h.last_pwm_value, 1.)
  self.h.set_pwm(13.6, .99)
  self.assertEqual(self.h.deadband_used, .05)
  self.h.set_temp(0.)
  self.h.set_temp(210.)
  self.h.set_pwm(13.7, 1.)
  self.assertEqual(self.h.last_pwm_value, 0.)

 def test_batched_open_is_not_hidden_by_last_good_sample(self):
  with patch.dict(sys.modules, {'toolhead_variant.thermistor': N()}):
   from toolhead_variant.toolhead_auxiliary import ToolheadAuxiliary
  source = ToolheadAuxiliary.__new__(ToolheadAuxiliary)
  source.reactor, source.adc = self.a.source.reactor, self.h.mcu_pwm
  source.last_read_time = source.samples_after = None
  source.converter = N(calc_temp=lambda raw: 25.)
  source.state = source.candidate = 'connected'
  source.count = 9
  source.heater_adapter = self.a
  source._sample([(9.9, .999), (10., .5)])
  self.assertEqual((self.h.target_temp, self.h.last_pwm_value), (0., 0.))
  self.assertLess(self.a.valid_samples, 9)

 def detach(self):
  self.state='disconnected';self.a.sample(self.now,'disconnected',None)
 def reconnect(self,elapsed=1.):
  self.now+=elapsed;self.state='connected'
  for i in range(9):self.a.sample(self.now,'connected',25.)
  self.a.watchdog(self.now)
 def linked(self,target):
  self.a.manual_controls=(None,None)
  nozzle=self.a.nozzle_heater
  nozzle.min_temp=0.;nozzle.max_temp=300.;nozzle.target_temp=target
  nozzle.set_temp=lambda v:setattr(nozzle,'target_temp',v)
  self.a.manual_targets=(target,200.,True)

 def test_reinsert_follows_live_nozzle_only(self):
  self.linked(215.)
  self.detach();self.a.watchdog(self.now)
  self.a.nozzle_heater.target_temp=225.
  self.reconnect(12.)
  self.assertEqual(self.h.target_temp,225.)
  self.h.set_pwm(self.now,1.);self.assertEqual(self.h.last_pwm_value,0.)
  self.h.set_pwm(self.now+2.,1.);self.assertAlmostEqual(self.h.last_pwm_value,.5)

 def test_disabled_link_never_restores(self):
  self.linked(210.);self.a.source.sync_manual_preheat=False
  self.detach();self.reconnect()
  self.assertEqual(self.h.target_temp,0.)
  self.h.set_temp(190);self.assertEqual(self.h.target_temp,190)

 def test_nozzle_off_during_detach(self):
  self.linked(210.);self.detach();self.a.nozzle_heater.target_temp=0.
  self.reconnect();self.assertEqual(self.h.target_temp,0.)

 def test_heating_anomalies(self):
  for values in ([110.6,96.,69.4,112.9],[60.,94.],[205.-3.*i for i in range(8)],[65.]*11):
   with self.subTest(values=values):
    self.setUp();self.print_state='printing';self.h.set_temp(210.)
    self.h.last_pwm_value=1.
    for v in values:
     self.now+=1.;self.a.sample(self.now,'connected',v)
    self.assertTrue(self.shutdown)
    self.assertEqual((self.h.target_temp,self.h.last_pwm_value),(0.,0.))

 def test_normal_heat_and_hold(self):
  self.h.last_pwm_value=1.
  for v in list(range(25,200,9))+[199.,201.]*8:
   self.now+=1.;self.a.sample(self.now,'connected',v)
  self.assertFalse(self.shutdown)

 def test_manual_drop_then_open(self):
  self.linked(210.)
  self.a.sample(self.now,'connected',150.)
  self.now+=.1;self.a.sample(self.now,'connected',65.)
  self.assertEqual(self.h.last_pwm_value,0.)
  self.now+=.1;self.detach();self.assertFalse(self.shutdown)

 def test_batched_transient_not_sent_to_pid(self):
  self.print_state='printing'
  self.a.callback=Mock()
  self.a.sample(10.,'connected',110.)
  self.a.inspect_intermediate(10.1,80.)
  self.assertTrue(self.shutdown)
  self.assertEqual(self.a.callback.call_count,1)

 def test_unconfirmed_drop_does_not_restore(self):
  self.linked(210.)
  self.a.sample(10.,'connected',110.)
  self.now+=.1;self.a.sample(self.now,'connected',80.)
  self.now+=.6;self.a.watchdog(self.now)
  self.assertTrue(self.shutdown)
  self.assertEqual(self.h.target_temp,0.)

 def test_transient_open_is_not_verified_manual_reinsertion(self):
  self.linked(215.)
  self.detach();self.reconnect()
  self.assertEqual(self.h.target_temp,0.)

 def test_cancel_reinsert_and_no_pre_ready_dependency(self):
  del self.a.nozzle_heater
  self.h.set_temp(0.)
  self.detach()
  self.assertEqual(self.h.target_temp,0.)

 def test_cancel_during_linked_preheat(self):
  self.linked(215.)
  self.detach();self.a.watchdog(self.now)
  self.cancel.requested=True
  self.reconnect();self.cancel.requested=False;self.a.watchdog(self.now)
  self.assertEqual(self.h.target_temp,0.)

 def test_live_nozzle_after_short_confirmed_detach(self):
  self.linked(215.)
  self.detach();self.a.watchdog(self.now)
  self.reconnect(1.1)
  self.assertEqual(self.h.target_temp,215.)
  self.assertFalse(self.shutdown)

 def test_watch_at_adc_rate_and_reset(self):
  watch=m.AuxiliaryHeatWatch()
  for j in range(80):
   self.assertIsNone(watch.observe(j/10.,60.,210.,.75,.8))
  self.assertIsNone(watch.observe(8.,60.,210.,0.,.8))
  for j in range(80):
   self.assertIsNone(watch.observe(9.+j/10.,60.,210.,.75,.8))
  self.assertIn('gain',watch.observe(17.,60.,210.,.75,.8))
  watch.reset()
  for j in range(11):
   self.assertIsNone(watch.observe(20.+j/10.,200.-j,210.,.3,1.))
  self.assertIsNone(watch.observe(21.1,186.,210.,.3,1.))
  self.assertIsNone(watch.observe(21.2,178.,210.,.3,1.))
  self.assertIn('drop',watch.observe(21.3,166.,210.,.3,1.))

 def test_primary_drop_window(self):
  for delta,elapsed,trip in [(20.,.1,False),(29.99,1.,False),(30.,1.,True),
                             (30.01,.1,True),(30.,1.001,False)]:
   with self.subTest(delta=delta,elapsed=elapsed):
    w=m.AuxiliaryHeatWatch()
    w.observe(0.,250.,250.,.5,1.)
    self.assertEqual(w.observe(elapsed,250.-delta,250.,.5,1.),
                     'rapid temperature drop' if trip else None)

 def test_rise_and_high_pwm_are_independent(self):
  for before,after,pwm,reason in [(210.,230.,.4,'rapid temperature rise'),
                                 (250.,235.,1.,'temperature falling at high PWM (early)'),
                                 (250.,230.,1.,'temperature falling at high PWM (20C)')]:
   w=m.AuxiliaryHeatWatch()
   w.observe(0.,before,250.,pwm,1.)
   self.assertEqual(w.observe(.5,after,250.,pwm,1.),reason)

 def test_trace_21_86_drop(self):
  w=m.AuxiliaryHeatWatch()
  for i,temp in enumerate([257.65,249.95,248.47,252.27,244.45,235.79]):
   self.assertIsNone(w.observe(i*.1,temp,250.,1.,1.))

 def test_first_sample_off(self):
  self.detach();self.assertEqual((self.h.target_temp,self.h.last_pwm_value),(0,0));self.assertFalse(self.shutdown)
 def test_reconnect_discards_old_target(self):
  self.detach();self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_expired(self):
  self.detach();self.reconnect(5.);self.assertEqual(self.h.target_temp,0)
 def test_not_reset_by_open_samples(self):
  self.detach();self.now+=4;self.detach();self.reconnect(1.1);self.assertEqual(self.h.target_temp,0)
 def test_unstable(self):
  self.detach();self.state='connected';self.a.valid_samples=8;self.a.watchdog(self.now);self.assertEqual(self.h.target_temp,0)
 def test_zero_command(self):
  self.detach();self.h.set_temp(0);self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_alter_zero(self):
  self.detach();self.h.alter_target(0);self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_other_tool(self):
  self.detach();self.tool=2;self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_unknown_tool(self):
  self.tool=-1;self.detach();self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_cancel(self):
  self.detach();self.cancel.requested=True;self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_filename_changed(self):
  self.detach();self.filename='b';self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_print_finished(self):
  self.print_state='printing';self.detach();self.print_state='complete';self.reconnect();self.assertEqual(self.h.target_temp,0)
 def test_pause_no_resume(self):
  self.print_state='printing';self.detach();self.callbacks[0](self.now);self.assertEqual(self.commands,['TOOLHEAD_FAULT_PAUSE']);self.print_state='paused';self.reconnect();self.assertEqual(self.h.target_temp,0);self.assertEqual(self.commands,['TOOLHEAD_FAULT_PAUSE'])
 def test_short(self):
  self.a.sample(self.now,'short_circuit',None);self.assertTrue(self.shutdown);self.assertEqual(self.h.target_temp,0)
 def test_hot_idle(self):
  self.h.set_temp(0);self.h.last_pwm_value=0;self.a.sample(self.now,'connected',301);self.assertTrue(self.shutdown)

 def test_early_heat_is_cleared_then_sensor_check_allows_heating(self):
  from threading import Lock
  self.cancel.phase, self.cancel.slot = 'docking', 1
  self.cancel.stop_wait = lambda: False
  self.h.lock, self.h.min_pwm_change = Lock(), .05
  self.h.get_pwm_delay = lambda: .1
  self.a.source.reactor.pause = lambda until: setattr(self, 'now', until)
  self.a.source.get_status = lambda now: {'state': 'connected', 'temperature': 40.}
  self.h.set_temp(250.)
  self.h.alter_target(250.)
  self.assertEqual(self.h.target_temp, 200.)
  self.a.check_dock_before_heat(N(error=RuntimeError))
  self.assertEqual((self.h.target_temp, self.h.last_pwm_value), (0., 0.))
  self.assertFalse(self.shutdown)
  self.h.set_temp(250.)
  self.assertEqual(self.h.target_temp, 250.)
 def test_short_after_detach(self):
  self.detach();self.a.sample(self.now,'short_circuit',None);self.assertTrue(self.shutdown)
 def test_stale(self):
  self.detach();self.state='stale';self.a.watchdog(self.now);self.assertTrue(self.shutdown)
 def test_idle_detach(self):
  self.h.set_temp(0);self.h.last_pwm_value=0;self.detach();self.reconnect();self.assertEqual(self.h.target_temp,0);self.assertFalse(self.shutdown)

 def manual_detach_candidate(self):
  self.a.manual_controls = (self.a.nozzle_heater.control, self.h.control)
  self.a.sample(self.now, 'connected', -3.265)

 def test_manual_cold_sample_followed_by_open_circuit(self):
  self.manual_detach_candidate()
  self.assertEqual((self.h.target_temp, self.h.last_pwm_value), (0, 0))
  self.assertEqual(self.h.get_status(self.now)['sensor_state'], 'checking')
  self.assertFalse(self.h.get_status(self.now)["reconnect_pending"])
  self.now += .2
  self.detach()
  self.assertFalse(self.shutdown)
  self.assertEqual(self.h.get_status(self.now)['sensor_state'], 'disconnected')
  self.a.source.sync_manual_preheat = False
  self.reconnect()
  self.assertEqual(self.h.target_temp, 0)

 def test_unconfirmed_detachment_stays_off_and_faults(self):
  self.manual_detach_candidate()
  self.now += .2
  self.a.sample(self.now, 'connected', 25)
  self.assertEqual((self.a.valid_samples, self.h.target_temp), (0, 0))
  self.now += .4
  self.a.watchdog(self.now)
  self.assertIn('without confirmed detachment', self.shutdown[0])

 def test_manual_detach_window_does_not_mask_short_or_overheat(self):
  for state, temperature in (('short_circuit', None), ('connected', 301)):
   with self.subTest(state=state, temperature=temperature):
    self.setUp()
    self.manual_detach_candidate()
    self.a.sample(self.now + .1, state, temperature)
    self.assertTrue(self.shutdown)

 def test_print_cold_sample_retains_shutdown(self):
  self.print_state = 'printing'
  self.manual_detach_candidate()
  self.assertTrue(self.shutdown)

 def test_manual_off_during_confirmation_prevents_reheat(self):
  self.manual_detach_candidate()
  self.h.set_temp(0)
  self.detach()
  self.a.source.sync_manual_preheat = False
  self.reconnect()
  self.assertEqual(self.h.target_temp, 0)

 def test_prime_uses_configured_margin_and_timeout(self):
  self.h.set_temp(230)
  self.cancel.stop_wait = lambda: False
  self.a.source.prime_temperature_margin = 12.
  self.a.source.prime_timeout = 1.
  self.a.source.get_status = lambda now: {
      'state': 'connected', 'temperature': 217. if now < 10.4 else 218.}
  self.a.source.reactor.pause = lambda until: until
  gcmd = N(get_float=lambda key, default=None, **limits: 230. if key == 'TARGET' else default, error=RuntimeError)
  self.a.wait_for_prime(gcmd)
  self.assertEqual(self.h.target_temp, 230.)
  self.a.source.prime_timeout = .2
  with self.assertRaisesRegex(RuntimeError, '218.0 C before prime'):
   self.a.wait_for_prime(gcmd)
  self.assertEqual(self.h.target_temp, 0.)

 def test_prime_wait_enters_guard_and_checks_cancel(self):
  guard = Mock(side_effect=lambda action, label, **kwargs: action())
  self.cancel.dock_recovery = N(run_guarded=guard)
  self.cancel.stop_wait = Mock(return_value=True)
  self.a.dock_stage = 'preheat'
  self.a.source.prime_temperature_margin = 5.
  self.a.source.prime_timeout = 60.
  gcmd = N(get_float=lambda key, default=None, **limits: 230. if key == 'TARGET' else default,
           error=RuntimeError)
  self.a.wait_for_prime(gcmd)
  self.assertIsNone(self.a.dock_stage)
  self.cancel.stop_wait.assert_called_once()
  self.assertEqual(guard.call_args.args[1], 'Toolhead pre-prime heat wait')
  self.assertEqual(guard.call_args.kwargs, {'keep_checkpoint': True})

 def test_prime_sensor_fault_aborts_and_turns_off_heater(self):
  self.h.set_temp(230)
  self.cancel.stop_wait = lambda: False
  self.a.source.prime_temperature_margin = 15.
  self.a.source.prime_timeout = 40.
  self.a.source.get_status = lambda now: {'state': 'short_circuit'}
  gcmd = N(get_float=lambda key, default=None, **limits: 230. if key == 'TARGET' else default, error=RuntimeError)
  with self.assertRaisesRegex(RuntimeError, 'short_circuit'):
   self.a.wait_for_prime(gcmd)
  self.assertEqual(self.h.target_temp, 0.)

 def test_prime_stops_at_new_release_deadline(self):
  self.h.set_temp(230)
  self.cancel.stop_wait = lambda: False
  self.a.source.prime_temperature_margin = 15.
  self.a.source.prime_timeout = 40.
  self.a.source.get_status = lambda now: {'state': 'connected', 'temperature': 210.}
  pauses = []
  def pause(until):
   pauses.append(until)
   return until
  self.a.source.reactor.pause = pause
  gcmd = N(get_float=lambda key, default=None, **limits: 230. if key == 'TARGET' else default, error=RuntimeError)
  with self.assertRaisesRegex(RuntimeError, '215.0 C before prime'):
   self.a.wait_for_prime(gcmd)
  self.assertEqual(pauses[-1] - self.now, 40.)
  self.assertEqual(self.h.target_temp, 0.)

 def test_dock_prime_timeout_shares_two_retry_budget(self):
  self.a.source.prime_timeout = 1.
  self.a.source.prime_temperature_margin = 5.
  self.a.dock_stage = 'preheat'
  self.a.source.get_status = lambda now: {'state': 'connected', 'temperature': 181.}
  self.cancel.stop_wait = lambda: False
  self.a.wait_dock_link = Mock(return_value=True)
  self.a.pause_at_dock = Mock()
  retry_times = []
  def redock(*args, **kwargs):
   retry_times.append(self.now)
   self.a.dock_retries += 1
   return True
  def pause(until):
   self.now = until
   return until
  self.a.source.reactor.pause = pause
  self.a.recover_dock = redock
  self.a.wait_for_prime(N(get_float=lambda key, default=None, **kwargs: 200. if key == "TARGET" else default, error=RuntimeError))
  self.assertEqual(retry_times, [11., 12.])
  self.assertEqual(self.now, 13.)
  self.a.pause_at_dock.assert_called_once()

 def test_stall_turns_heaters_off_before_hold_without_retry(self):
  self.a.dock_stage = 'preheat'
  self.a.source.prime_timeout = 60.
  self.a.source.prime_temperature_margin = 5.
  self.cancel.slot = 2
  self.cancel.stop_wait = lambda: False
  self.cancel.dock_recovery = N(run_guarded=lambda action, *a, **k: action(), begin_hold=Mock())
  self.a.wait_dock_link = Mock(return_value=True)
  self.a.recover_dock = Mock(side_effect=AssertionError('Unsafe reheat'))
  self.a.source.get_status = lambda t: {'state':'connected','temperature': 156.}
  self.h.last_pwm_value = 1.
  nozzle = N(target_temp=205.)
  nozzle.set_temp = lambda t: setattr(nozzle, 'target_temp', t)
  self.objects['extruder'] = N(get_heater=lambda: nozzle)
  self.objects['display_status'] = N()
  self.pause.cmd_PAUSE = Mock()
  def park(*a, **kw):
   self.assertEqual((self.h.target_temp, nozzle.target_temp), (0.,0.))
   return True
  self.a.park_recovery_tool = park
  self.a.fault_wait_position = Mock(return_value=True)
  def pause(t):
   self.now = t
   return t
  self.a.source.reactor.pause = pause
  self.a.wait_for_prime(N(get_float=lambda key, default=None, **k: default, error=RuntimeError), 200.)
  self.assertTrue(22. <= self.now < 22.2)
  self.assertTrue(self.cancel.dock_abort)
  self.pause.cmd_PAUSE.assert_called_once()
  self.assertEqual(self.objects['display_status'].message, 'T3 '+m.HEAT_STALL)
  self.cancel.dock_recovery.begin_hold.assert_called_once_with(2, returned=True)

 def test_stall_needs_continuous_samples(self):
  for override in [(156.,.94), (181.,1.), (160.,1.)]:
   q=m.deque(maxlen=160)
   for i in range(121):
    temp,pwm=override if i==60 else (156.,1.)
    self.assertFalse(m.stalled_preheat(q,i/10,temp,200.,pwm))
  q=m.deque(maxlen=160)
  for i in range(300):
   self.assertFalse(m.stalled_preheat(q,i/10,140.+i/20,200.,1.))
  self.assertFalse(m.stalled_preheat(q,50.,155.,200.,1.))

class FreshAttachmentTests(unittest.TestCase):
    def test_park_and_dock_use_only_samples_acquired_after_motion(self):
        with patch.dict(sys.modules, {'toolhead_variant.thermistor': N()}):
            from toolhead_variant.toolhead_auxiliary import ToolheadAuxiliary

        source = ToolheadAuxiliary.__new__(ToolheadAuxiliary)
        now = 10.
        source.reactor = N(monotonic=lambda: now)
        source.adc = N(get_mcu=lambda: N(estimated_print_time=lambda eventtime: eventtime))
        source.gcode = N(respond_info=Mock())
        source.converter = N(calc_temp=lambda raw: 40.)
        source.heater_adapter = None
        source.park_nozzle_preheat_offset = 0.
        source.state, source.candidate, source.count = 'disconnected', 'disconnected', 3
        source.raw, source.temperature = .999, None
        source.last = source.last_read_time = 9.8
        source.samples_after = None

        source.begin_link_check()
        source._sample([(9.9, .999)])
        self.assertEqual(source.last, 9.8)
        self.assertEqual(source.get_status(now)['state'], 'checking')

        source._sample([(10.1, .999)])
        source._sample([(10.1, .999)])
        source._sample([(10.2, .999)])
        self.assertEqual(source.get_status(now)['state'], 'checking')
        source._sample([(10.3, .999)])
        self.assertEqual(source.get_status(now)['state'], 'disconnected')

        now = 11.
        source.begin_link_check()
        source._sample([(10.9, .5)])
        source._sample([(11.1, .5)])
        source._sample([(11.2, .5)])
        self.assertEqual(source.get_status(now)['state'], 'checking')
        source._sample([(11.3, .5)])
        self.assertEqual(source.get_status(now)['temperature'], 40.)

        now = 14.
        source._sample([(11.4, .5)])
        self.assertEqual(source.get_status(now)['state'], 'stale')


if __name__=='__main__':unittest.main(verbosity=2)

