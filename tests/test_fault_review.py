import io, json, logging, sys, unittest, textwrap
from types import SimpleNamespace as NS
from unittest.mock import Mock
from pathlib import Path
M = Path(__file__).resolve().parents[1]/'maintenance'
sys.path[:0] = [str(M),str(M/'toolhead_variant')]
from detachable_heater_sensor import AuxiliaryHeatWatch
import lugoware_updates as updates


class Review(unittest.TestCase):
    def test_boundaries(self):
        def sample(dt, temp, pwm=.1):
            w = AuxiliaryHeatWatch()
            w.observe(0, 200, 220, pwm, 1)
            return w.observe(dt, temp, 220, pwm, 1)
        for sign, label, limit in [(1,'rise',20),(-1,'drop',30)]:
            self.assertIn(label, sample(1, 200+sign*limit))
            self.assertIsNone(sample(1.01, 200+sign*limit))
            self.assertIsNone(sample(.9, 200+sign*(limit-.1)))

    def test_distinct_drop_guards(self):
        for duty in (.2, .89, .90, 1.):
            for delta in (14.9,15.,16.,19.9,20.,21.,29.99,30.):
                w=AuxiliaryHeatWatch()
                w.observe(0.,200.,200.,duty,1.)
                reason=w.observe(.2,200.-delta,200.,duty,1.)
                expected=('rapid temperature drop' if delta>=30 else
                          'temperature falling at high PWM (20C)' if duty>=.9 and delta>=20 else
                          'temperature falling at high PWM (early)' if duty>=.9 and delta>=15 else None)
                self.assertEqual(reason,expected,(delta,duty))

    def test_falling(self):
        def check(span=5, end=204, drop=15, mid=.9):
            w = AuxiliaryHeatWatch()
            for i in range(6):
                reason = w.observe(i*span/5, end+drop*(5-i)/5, 220, mid if i==2 else .9, 1)
                if i<5: self.assertIsNone(reason)
            return reason
        self.assertIn('falling',check())
        self.assertIsNone(check(5.01))
        self.assertIsNone(check(end=205.1, drop=14.8))
        self.assertIn('falling',check(end=205))  # 220 to 205 in exactly five seconds.
        self.assertIsNone(check(drop=14.9))
        self.assertIsNone(check(mid=.89))
        self.assertIn('falling',check(2))

    def test_shutdown_during_dispatch(self):
        ns=dict(logging=logging, sys=sys)
        exec(textwrap.dedent(json.loads((M/'preanalysis/virtual_sd_work.json').read_bytes())[1]),ns)
        for raises in [False,True]:
            p=NS(off=False, lookup_object=lambda *a:None,
                 is_shutdown=lambda:p.off, get_state_message=lambda:('original fault','shutdown'))
            def run(line):
                calls.append(line)
                p.off=True
                if raises: raise ValueError('secondary')
            calls=[]
            def pause(t):self.assertFalse(p.off)
            d=NS(printer=p,current_file=io.StringIO('G1 X1\nG1 X2\n'),file_position=0,
                 work_timer=1,must_pause_work=False,print_stats=Mock(),cmd_from_sd=False,
                 gcode=NS(get_mutex=lambda:NS(test=lambda:False),run_script=run,error=ValueError),
                 reactor=NS(NEVER=99,NOW=0,unregister_timer=Mock(),pause=pause,monotonic=iter(range(8)).__next__))
            self.assertEqual(ns['work_handler'](d,0),99)
            self.assertEqual(calls,['G1 X1'])
            self.assertFalse(d.cmd_from_sd)
            self.assertIsNone(d.work_timer)
            d.print_stats.note_error.assert_called_once_with('original fault')
            d.print_stats.note_complete.assert_not_called()

    def test_fault_chain(self):
        lines=['Transition to shutdown state: stale','Start printer at old',
               'Transition to shutdown state: heater','reactor.ReactorError: pause disabled']
        self.assertEqual(updates.fault_chain(lines,'Result=exit-code\nExecMainStatus=255'),
                         ['heater','reactor.ReactorError: pause disabled','exit 255'])
        self.assertEqual(updates.fault_chain(lines+['Starting Klippy...'],'Result=signal\nExecMainStatus=11'),['SIGSEGV'])
        self.assertEqual(updates.fault_chain([], 'Result=success\nExecMainStatus=0'),[])

    def test_reboot_and_pid_boundaries(self):
        import ast, tempfile
        tree=ast.parse((M/'design3/panels/splash_screen.py').read_bytes())
        fn=next(n for n in tree.body if getattr(n,'name','')=='previous_incident')
        ns={}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'splash','exec'),ns)
        with tempfile.TemporaryDirectory() as d:
            logs=Path(d)
            dest=logs/'lugoware_incidents'
            dest.mkdir()
            (logs/'klippy.log').write_text('Start printer at date (1000.0 200.0)\n')
            for n,(stamp,boot,pid,chain) in enumerate([
                (100,'same',2,['stale']), (180,'same',1,['old pid']),
                (189,'same',2,['heater']), (190,'same',2,['heater','exit 255']),
                (191,'other',3,['wrong boot']), (210,'same',2,['future'])]):
                (dest/f'event-{n}.json').write_text(json.dumps(dict(monotonic=stamp,
                    boot_id=boot,service=f'ExecMainPID={pid}',fault_chain=chain)))
            self.assertEqual(ns['previous_incident'](logs,'same'),['heater','exit 255'])
            self.assertEqual(ns['previous_incident'](logs,'new'),[])

    def test_stack_belongs_to_crash(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            logs=Path(d)
            dest=logs/'lugoware_incidents'
            dest.mkdir()
            (dest/'fault-99.log').write_text('Fatal Python error: Segmentation fault\n')
            for pid in [98,99]:
                report={'service':f'Result=signal\nExecMainStatus=11\nExecMainPID={pid}'}
                updates.add_fault_context(report,[],logs)
                self.assertEqual('fault_trace' in report,pid==99)

    def test_recovery_trajectory_and_slow_failure(self):
        w=AuxiliaryHeatWatch()
        for i,t in enumerate([219,217,215,213,214,216,219,220]):
            self.assertIsNone(w.observe(i,t,220,1,1))
        for i in range(29):
            reason=w.observe(10+i,219-i,220,1,1)
            if reason:break
        self.assertIn('gain',reason)
        self.assertEqual(i,27)

    def test_identical_timestamps_and_rollback(self):
        from unittest.mock import patch
        import datetime, tempfile
        start = datetime.datetime(2026,12,21,tzinfo=datetime.timezone.utc)
        with tempfile.TemporaryDirectory() as d, patch.dict(sys.modules,fcntl=Mock()), \
             patch.object(updates,'_command',return_value='unavailable'), \
             patch.object(datetime,'datetime') as clock:
            home=Path(d)
            dest=home/'printer_data/logs/lugoware_incidents'
            clock.now.return_value=start
            for i in range(15):
                updates.record_incident(home,'disconnect')
            self.assertEqual(len(list(dest.glob('event-*.json'))),12)
            other=dest/'event-manual.json'
            other.write_text('keep')
            clock.now.return_value=start-datetime.timedelta(days=1)
            updates.record_incident(home,'shutdown')
            self.assertEqual(len(list(dest.glob('event-*-shutdown.json'))),1)
            self.assertEqual(other.read_text(),'keep')
            self.assertEqual(len(list(dest.glob('event-*.json'))),13)

    def test_after_failure_preserves_files(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, patch.dict(sys.modules,fcntl=Mock()), \
             patch.object(updates,'_command',return_value='unavailable'):
            home=Path(d)
            updates.record_incident(home,'shutdown')
            dest=home/'printer_data/logs/lugoware_incidents'
            first=next(dest.glob('event-*.json'))
            before=first.read_bytes()
            with patch('os.replace',side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    updates.record_incident(home,'disconnect')
            self.assertEqual(before,first.read_bytes())
            self.assertFalse((dest/'.event.pending').exists())

    def test_sd_stop_points(self):
        ns=dict(logging=logging, sys=sys)
        exec(textwrap.dedent(json.loads((M/'preanalysis/virtual_sd_work.json').read_bytes())[1]),ns)
        for point in ('before','read','yield','mutex','after_yield','normal','pause','error'):
            with self.subTest(point=point):
                p=NS(off=point=='before', lookup_object=lambda *a:None,
                     is_shutdown=lambda:p.off, get_state_message=lambda:('root fault','shutdown'))
                calls=[]
                class Input(io.StringIO):
                    def read(self, size):
                        if point=='read': p.off=True
                        return super().read(size)
                def run(line):
                    self.assertFalse(p.off)
                    calls.append(line)
                    if point=='pause': d.must_pause_work=True
                    if point=='error' and line!='ON_ERROR': raise ValueError('bad line')
                waits=[]
                def pause(t):
                    self.assertFalse(p.off)
                    waits.append(t)
                    if point=='yield' or (point=='after_yield' and len(waits)==2):
                        p.off=True
                def busy():
                    if point=='mutex': p.off=True
                    return p.off
                d=NS(printer=p,current_file=Input('G1 X1\nG1 X2\n'),file_position=0,
                     work_timer=1,must_pause_work=False,print_stats=Mock(),cmd_from_sd=False,
                     on_error_gcode=NS(render=lambda:'ON_ERROR'),
                     gcode=NS(get_mutex=lambda:NS(test=busy),run_script=run,error=ValueError,respond_raw=Mock()),
                     reactor=NS(NEVER=99,NOW=0,unregister_timer=Mock(),pause=pause,monotonic=iter(range(32)).__next__))
                self.assertEqual(ns['work_handler'](d,0),99)
                self.assertFalse(d.cmd_from_sd)
                self.assertIsNone(d.work_timer)
                if point=='normal':
                    self.assertEqual(calls,['G1 X1','G1 X2'])
                    d.print_stats.note_complete.assert_called_once()
                elif point=='pause':
                    self.assertEqual(calls,['G1 X1'])
                    d.print_stats.note_pause.assert_called_once()
                elif point=='error':
                    self.assertEqual(calls,['G1 X1','ON_ERROR'])
                    d.print_stats.note_error.assert_called_once_with('bad line')
                else:
                    self.assertEqual(calls,['G1 X1'] if point=='after_yield' else [])
                    d.print_stats.note_complete.assert_not_called()
                    if point!='before':
                        d.print_stats.note_error.assert_called_once_with('root fault')

    def test_trace_reload_and_permissions(self):
        import runpy, tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch.object(Path,'home',return_value=Path(folder)), \
             patch('faulthandler.is_enabled',return_value=False) as enabled, \
             patch('faulthandler.enable') as enable, patch('logging.warning') as warn:
            trace=runpy.run_path(str(M/'preanalysis/lugo_preanalysis.py'))['enable_fault_trace']
            enabled.return_value=True
            trace()
            enable.assert_not_called()
            enabled.return_value=False
            with patch('os.open',side_effect=OSError('read only')):
                trace()
                warn.assert_called_once()
            dest=Path(folder)/'printer_data/logs/lugoware_incidents'
            for n in range(10):
                (dest/f'fault-{n}.log').write_text('previous')
            (dest/'fault-operator.log').write_text('manual')
            trace()
            trace()
            enable.assert_called_once()
            stream=enable.call_args.kwargs['file']
            self.assertFalse(stream.closed)
            stream.close()
            self.assertEqual(len(list(dest.glob('fault-*.log'))),5)
            self.assertEqual((dest/'fault-operator.log').read_text(),'manual')

class ToolSetpointTests(unittest.TestCase):
    def test_target_history(self):
        for target in (240,260):
            watch=AuxiliaryHeatWatch()
            for i in range(5):
                self.assertIsNone(watch.observe(i,240-3*i,250,1,1))
            self.assertIsNone(watch.observe(5,225,target,1,1))
            self.assertEqual(list(watch.high),[(5,225)])
            for i in range(1,5):
                self.assertIsNone(watch.observe(5+i,225-3*i,target,1,1))
            self.assertIn('falling',watch.observe(10,210,target,1,1))
        for temp,reason in [(170,'drop'),(220,'rise')]:
            watch=AuxiliaryHeatWatch()
            watch.observe(0,200,210,1,1)
            self.assertIn(reason,watch.observe(.8,temp,230,1,1))

    def make(self,slot):
        from detachable_heater_sensor import DetachableHeaterSensor, PrintDropBand
        a=object.__new__(DetachableHeaterSensor)
        a.print_band=PrintDropBand()
        a.print_heat_key=None
        a.context=lambda now:(slot,'printing','job',False)
        a.printer=NS(lookup_object={'fast_cancel':NS(phase='docked',slot=slot)}.get)
        a.dock_stage=None
        a.valid_samples=9
        a.heater=NS(target_temp=250,last_pwm_value=0.,set_temp=Mock())
        a.nozzle_heater=NS(target_temp=250)
        a.queue_print_fault=Mock()
        self.sensor={'temperature':250,'state':'connected'}
        a.source=NS(get_status=lambda t:self.sensor)
        a.watch_print_temperature(0.)
        a.heater.target_temp=a.nozzle_heater.target_temp=210
        return a

    def test_real_cooling_t1_to_t4(self):
        for slot in range(4):
            a=self.make(slot)
            for i in range(41):
                self.sensor['temperature']=250-i
                a.watch_print_temperature(i+1.)
            a.queue_print_fault.assert_not_called()
            for t in (42,44):
                self.sensor['temperature']=225
                a.watch_print_temperature(t)
            a.queue_print_fault.assert_called_once_with(slot,'job','Toolhead overheating')

    def test_no_cooling_bypass(self):
        for vals,pwm in [([250,250,250],0),([250,249,248],.4),([250,251,252],0)]:
            a=self.make(0)
            a.heater.last_pwm_value=pwm
            for i,v in enumerate(vals):
                self.sensor['temperature']=v
                a.watch_print_temperature(i+1.)
            a.heater.set_temp.assert_called_once_with(0.)
            a.queue_print_fault.assert_called_once()

    def test_raised_target_and_subsequent_drop(self):
        a=self.make(0)
        a.heater.target_temp=a.nozzle_heater.target_temp=275
        for i,v in enumerate((250,251,256,263,275)):
            self.sensor['temperature']=v
            a.watch_print_temperature(i+1.)
        a.queue_print_fault.assert_not_called()
        self.sensor['temperature']=260
        a.watch_print_temperature(6)
        a.watch_print_temperature(8)
        a.queue_print_fault.assert_called_once_with(0,'job','Toolhead temperature dropped')

    def test_cooldown_after_pending_pwm_and_second_edit(self):
        a=self.make(3)
        a.heater.target_temp=a.nozzle_heater.target_temp=230
        for i in range(41):
            a.heater.last_pwm_value=.35 if i<3 else 0.
            self.sensor['temperature']=250-i*.2
            if i==13:
                a.heater.target_temp=a.nozzle_heater.target_temp=210
            a.watch_print_temperature(1+i*.1)
        a.queue_print_fault.assert_not_called()
        a.watch_print_temperature(7.1)
        a.queue_print_fault.assert_called_once()
