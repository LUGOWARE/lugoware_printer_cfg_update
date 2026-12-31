import ast
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch
from test_diagnostics_runtime import Fixture, module


class Heat:
    def __init__(self):
        self.temp = 25.
        self.target_temp = self.last_pwm_value = 0.
        self.targets = []

    def set_temp(self, temp):
        self.target_temp = temp
        self.targets.append(temp)

    def get_pwm_delay(self):return .25

    def get_temp(self, now):
        return self.temp, self.target_temp


class Run:
    def __init__(self, aux):
        f = self.f = Fixture()
        self.h = f.d
        f.printer.is_shutdown = lambda:False
        f.toolhead.check_busy = lambda now:(1.,2.,True)
        f.pos[2] = 20.
        self.s = s = f.states
        s['toolhead'].update(position=f.pos,extruder='extruder')
        s['gcode_move'] = dict(position=f.pos,gcode_position=f.pos,homing_origin=[0.,0.,0.,0.])
        s['gcode_macro PREPARE_STATE'] = dict(busy=0,error=0,prime_tool=-1)
        self.tool = s['gcode_macro TOOL_STATE'] = dict(active_tool=-1,changing=0)
        s['lugo_recovery'] = dict(recovering=False,available=False)
        s['flex_xy_guard'] = dict(state='armed')
        s['idle_timeout'] = dict(state='Ready')
        self.fast = f.objects['fast_cancel'] = N(phase='normal',requested=False,cleaning=False,critical=False)
        self.n,self.a = Heat(),Heat()
        f.objects['extruder'] = N(get_heater=lambda:self.n)
        f.objects['virtual_sdcard'] = N(current_file=None,get_status=lambda now:s['virtual_sdcard'])
        self.sensor = s['filament_switch_sensor toolhead_sensor']
        self.aux = aux
        if aux:
            s['configfile']['settings']['heater_generic toolhead'] = dict(heater_pin='PA1')
            self.source = N(last=0.,prime_timeout=60.,get_status=lambda t:dict(temperature=self.a.temp))
            self.a.get_status = lambda now:dict(sensor_state=self.sensor['state'])
            self.fast.toolhead_adapter = N(heater=self.a,source=self.source,failed=False,
                valid_samples=9,manual_detach=None,manual_inspection=None,dock_pending=False,
                dock_exit=None,dock_open_until=None,dock_stage=None,pending_print_fault=None,
                drop_hold=N(locked=lambda:False),stop_aux_output=lambda t:self.a.set_temp(0.))
        self.b = Heat()
        self.outputs = dict(extruder=self.n,heater_bed=self.b)
        if aux:self.outputs['Toolhead']=self.a
        f.objects['heaters']=N(heaters=self.outputs,turn_off_all_heaters=lambda:[x.set_temp(0.) for x in self.outputs.values()])
        self.recovery=f.objects['lugo_recovery']=N(resume_token=None,get_status=lambda t:s['lugo_recovery'])
        self.sense(False)
        self.log = []
        f.gcode.run_script_from_command = self.action

    def sense(self,present):
        self.sensor.update(filament_detected=present)
        if self.aux:
            self.sensor.update(state='connected' if present else 'disconnected',
                               sensor_connected=present,diagnostic_only=False)

    def action(self,line):
        assert self.f.lock.locked
        assert self.n.target_temp == self.a.target_temp == 0.
        if line == 'G28':
            self.f.scripts.append(line)
            self.s['toolhead']['homed_axes']='xyz'
            self.f.pos[2]=5.
            return
        if line.startswith('G90\nG1 Z'):
            self.f.scripts.append(line)
            self.f.pos[2]=float(line.split(' Z')[1].split()[0])
            return
        cmd, action, tool = line.split()
        assert cmd == 'PREPARE_ACTION'
        slot = int(tool[-1])
        dock = action == 'ACTION=DOCK'
        assert self.tool['active_tool'] == (-1 if dock else slot)
        self.tool.update(active_tool=slot if dock else -1,parked_tool=-1 if dock else slot)
        self.sense(dock)
        self.log.append((self.f.now,slot,dock))

    def call(self,action='tool_start',**kw):
        p = dict(action=action,mask=5,heat=0,count=2,token='a'*32,confirmed=1,serial=0,auto_home=1)
        p.update(kw)
        self.h.control(N(get_int=p.get,get_str=p.get,send=lambda r:None,error=ValueError))

    def tick(self, poll=True):
        self.f.now += .05
        if self.aux:
            self.source.last = self.f.now
        if poll and self.h.active:
            self.call('tool_poll')
        self.h.tick(self.f.now)

    def until(self,pred,limit=200):
        for _ in range(limit):
            if pred():return
            self.tick()
        raise AssertionError(self.log)


class ToolTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name)
        (p/'flex_xy151').mkdir()
        (p/'printer_data/logs').mkdir(parents=True)
        self.enter(patch.object(Path,'home',return_value=p))
        root = Path(__file__).resolve().parents[1]/'maintenance/toolhead_variant'
        fn = next(n for n in ast.parse((root/'detachable_heater_sensor.py').read_bytes()).body
                  if getattr(n,'name','')=='stalled_preheat')
        import math
        ns = dict(math=math)
        exec(ast.unparse(fn),ns)
        self.enter(patch.dict(sys.modules,{'qc_test_extras.detachable_heater_sensor':N(**ns),
            'fcntl':N(flock=lambda *a:None,LOCK_EX=1,LOCK_NB=2)}))

    def enter(self,p):
        p.start()
        self.addCleanup(p.stop)

    def test_sequences(self):
        for aux in (0,1):
            for heat in (0,1):
                for mask in (1,5,15,8):
                    r = Run(aux)
                    r.call(mask=mask,heat=heat)
                    for _ in range(500):
                        if r.n.target_temp:
                            r.n.temp = r.a.temp = 200.
                        r.tick()
                        if not r.h.active:break
                    self.assertEqual(r.h.phase,'passed')
                    ids = [i for i in range(4) if mask & (1<<i)]*2
                    self.assertEqual([(i,d) for t,i,d in r.log],[(i,d) for i in ids for d in (True,False)])
                    for a,b in zip(r.log[::2],r.log[1::2]):
                        self.assertGreaterEqual(b[0]-a[0],.49999)
                    self.assertEqual(r.n.targets,[200.,0.]*len(ids)*heat)
                    self.assertEqual(r.a.targets,[200.,0.]*len(ids)*heat*aux)

    def test_cooling_and_late_stop(self):
        for aux in (False,True):
            for stall in (False,True):
                r=Run(aux)
                r.call(mask=1,count=200,heat=1)
                r.until(lambda:r.h.rack.state=='condition')
                for i in range(240):
                    r.n.temp=r.a.temp=215. if stall else 215.-.05*i
                    r.f.now+=.95
                    r.tick()
                    if not r.h.active or r.n.target_temp:break
                if stall:
                    self.assertEqual(r.h.phase,'failed')
                    self.assertFalse(r.n.targets or r.a.targets)
                    self.assertEqual(len(r.log),1)
                    continue
                self.assertGreater(i,180)
                self.assertEqual(r.n.target_temp,200.)
                r.n.temp=r.a.temp=200.
                r.until(lambda:r.h.data['done']==199 and r.n.target_temp,9000)
                r.call('stop');r.tick()
                self.assertEqual(r.h.phase,'stopped')
                self.assertEqual(len(r.log),399)
                self.assertEqual((r.n.target_temp,r.a.target_temp),(0.,0.))

    def test_max_cycles(self):
        for aux in (False,True):
            for heat in (0,1):
                r=Run(aux)
                r.call(mask=15,count=1000,heat=heat)
                for _ in range(200000):
                    if r.n.target_temp:r.n.temp=r.a.temp=200.
                    r.tick()
                    if not r.h.active:break
                self.assertEqual(r.h.phase,'passed')
                self.assertEqual(r.h.data['done'],4000)
                self.assertEqual([(i,b) for _,i,b in r.log],
                                 [(i,b) for i in range(4) for b in (True,False)]*1000)
                self.assertEqual(r.n.targets,[200.,0.]*4000*heat)
                self.assertEqual(r.a.targets,[200.,0.]*4000*heat*aux)

    def test_slow_progress_and_stall(self):
        for aux in (False,True):
            for stall in (False,True):
                r=Run(aux)
                r.call(mask=1,count=1,heat=1)
                r.until(lambda:r.n.target_temp)
                for i in range(1,301):
                    r.f.now+=.95
                    r.n.temp=r.a.temp=min(145. if stall else 200.,25.+i)
                    r.tick()
                    if not r.h.active:break
                self.assertEqual(r.h.phase,'failed' if stall else 'passed')
                self.assertEqual(len(r.log),1 if stall else 2)
                self.assertEqual(r.n.target_temp,0.)
                self.assertEqual(r.a.target_temp,0.)
                if stall:self.assertEqual(r.h.data['events'][-1]['reason'],'no_temperature_progress')

    def test_auto_home(self):
        for aux in (0,1):
            for axes in ('', 'xy','xyz'):
                r=Run(aux)
                r.s['toolhead']['homed_axes']=axes
                r.f.pos[2]=0.
                r.call(count=1, mask=1)
                self.assertEqual(r.h.phase,'homing')
                r.until(lambda:not r.h.active)
                self.assertEqual(r.h.phase,'passed')
                self.assertEqual(r.f.scripts,['G28','G90\nG1 Z21.00000 F600'])
                self.assertEqual(len(r.log),2)

    def test_no_home(self):
        for aux in (0,1):
            for reason in ('mounted','unknown','record','old_ui','before','stop','invalid_target'):
                r=Run(aux)
                if reason=='mounted':r.sense(True)
                if reason=='unknown':r.sensor['filament_detected']=None
                if reason=='record':r.tool['active_tool']=2
                if reason=='invalid_target':r.n.target_temp=float('nan')
                if reason=='mounted':
                    with self.assertRaisesRegex(ValueError,'Park the mounted tool'):r.call()
                elif reason in ('before','stop'):
                    r.call()
                    if reason=='before':r.sense(True)
                    else:r.call('stop')
                    r.until(lambda:not r.h.active)
                else:
                    with self.assertRaises(ValueError):r.call(auto_home=int(reason!='old_ui'))
                self.assertFalse(r.f.scripts or r.log)

    def test_no_followup(self):
        for aux in (0,1):
            for reason in ('missing_axis','attached','stop','limit','failed_lift','stale'):
                r=Run(aux)
                r.call(heat=1)
                r.until(lambda:bool(r.f.scripts))
                if reason=='missing_axis':r.s['toolhead']['homed_axes']='xy'
                if reason=='attached':r.sense(True)
                if reason=='stop':r.call('stop')
                if reason=='limit':r.s['toolhead']['axis_maximum'][2]=19.
                if reason=='failed_lift':r.f.gcode.run_script_from_command=lambda line:None
                if reason=='stale':r.f.now+=5.
                r.until(lambda:not r.h.active)
                self.assertEqual(r.f.scripts,['G28'])
                self.assertFalse(r.log or r.n.targets or r.a.targets)

    def test_confirmation(self):
        for k,v in [('mask',0),('mask',16),('count',0),('count',1001),('count',True),('count',1.5),('heat',2),
                    ('confirmed',0),('token',''),('serial',-1)]:
            r = Run(0)
            with self.assertRaises(ValueError):r.call(**{k:v})
            self.assertFalse(r.log)
        r = Run(0)
        r.call()
        with self.assertRaises(ValueError):r.call()
        for _ in range(90):r.tick(False)
        self.assertFalse(r.log)
        self.assertFalse(r.h.active)

    def test_protection(self):
        for aux in (0,1):
            for reason in ('sensor','stop','paused','position','guard','lost','heater','home','cancel','queue'):
                r = Run(aux)
                r.call(heat=1)
                r.until(lambda:r.n.target_temp)
                if reason=='sensor':r.sense(False)
                if reason=='stop':r.call('stop')
                if reason=='paused':r.s['pause_resume']['is_paused']=True
                if reason=='position':r.f.pos[0]+=1
                if reason=='guard':r.s['flex_xy_guard']['trips']=1
                if reason=='heater':r.n.target_temp=190.
                if reason=='home':r.s['toolhead']['homed_axes']='xy'
                if reason=='cancel':r.fast.requested=True
                if reason=='queue':r.f.toolhead.check_busy=lambda t:(3,1,False)
                for _ in range(90):
                    r.tick(reason!='lost')
                    if not r.h.active:break
                self.assertFalse(r.h.active)
                self.assertEqual(len(r.log),1)
                self.assertEqual((r.n.target_temp,r.a.target_temp),(0.,0.))

    def test_hot_idle_recovery_record(self):
        for aux in (0,1):
            for heat in (0,1):
                r=Run(aux)
                r.s['toolhead']['homed_axes']=''
                r.s['idle_timeout']['state']='Idle'
                r.s['flex_xy_guard']['state']='needs_calibration'
                r.s['lugo_recovery'].update(available=True,recording=False,session='1230')
                r.recovery.resume_token={'token':'old'}
                r.n.temp,r.n.target_temp,r.b.target_temp=245.,245.,55.
                r.n.last_pwm_value=r.b.last_pwm_value=.5
                r.call(count=1,mask=1,heat=heat)
                self.assertIsNone(r.recovery.resume_token)
                self.assertEqual(r.n.target_temp,245.)
                r.until(lambda:not r.n.target_temp)
                self.assertFalse(r.b.target_temp)
                for _ in range(12):r.tick()
                self.assertFalse(r.f.scripts)
                r.n.last_pwm_value=r.b.last_pwm_value=0.
                r.until(lambda:bool(r.log))
                if heat:
                    for _ in range(5):r.tick()
                    self.assertEqual(r.n.target_temp,0)
                    r.n.temp=140. if aux else 200.
                    r.until(lambda:bool(r.n.target_temp))
                    r.a.temp=200.
                r.until(lambda:not r.h.active)
                self.assertEqual(r.h.phase,'passed')
                self.assertEqual(len(r.log),2)
                self.assertTrue(r.s['lugo_recovery']['available'])
                self.assertEqual(r.s['lugo_recovery']['session'],'1230')
                self.assertFalse(any(x.target_temp for x in r.outputs.values()))

    def test_cut_interlocks(self):
        for aux in (0,1):
            for problem in ('pwm','target','recovery','recording','mounted','stop','lost'):
                r=Run(aux)
                r.b.target_temp=60.
                r.call()
                r.until(lambda:not r.b.target_temp)
                if problem=='pwm':r.b.last_pwm_value=.1
                if problem=='target':r.n.target_temp=50.
                if problem=='recovery':r.s['lugo_recovery']['recovering']=True
                if problem=='recording':r.s['lugo_recovery']['recording']=True
                if problem=='mounted':r.sense(True)
                if problem=='stop':r.call('stop')
                if problem=='lost':r.f.now+=5.
                r.until(lambda:not r.h.active)
                self.assertFalse(r.f.scripts or r.log)

    def test_hot_start_rejected(self):
        for aux in (0,1):
            for reason in ('recovering','recording','error','paused','mounted','unconfirmed'):
                r=Run(aux)
                r.n.target_temp=190.
                if reason=='paused':r.s['pause_resume']['is_paused']=True
                elif reason=='mounted':r.sense(True)
                elif reason=='unconfirmed':
                    r.call()
                    for _ in range(90):r.tick(False)
                else:r.s['lugo_recovery'][reason]=True
                if reason!='unconfirmed':
                    with self.assertRaises(ValueError):r.call()
                self.assertFalse(r.f.scripts or r.log)
                self.assertEqual(r.n.target_temp,190.)

    def delayed(self):
        import runpy
        trace=runpy.run_path(str(Path(__file__).resolve().parents[1]/
                                 'maintenance/toolhead_variant/lugo_aux_trace.py'))['DropTrace']()
        r=Run(True)
        r.call(heat=1,mask=1,count=1)
        r.until(lambda:r.n.target_temp)
        for _ in range(50):r.tick()
        a=r.fast.toolhead_adapter
        a.minimum,a.maximum,a.heat_off_sequence,a.trace=0.,300.,1,trace
        r.a.max_power=1.
        r.a.last_pwm_value=.567
        r.source.candidate,r.source.count='connected',31
        r.source.adc=N(get_mcu=lambda:N(estimated_print_time=lambda now:now))
        edge=r.f.now-.4
        r.source.last=r.source.last_read_time=edge
        for i in range(10):
            trace.add(edge-.1*(9-i),.95,21.5,'connected',r.a,True)
        r.h.tick(r.f.now)
        self.assertEqual(r.h.rack.state,'recheck')
        self.assertEqual((r.a.target_temp,r.n.target_temp),(0.,0.))
        self.assertEqual(r.h.data['events'][0]['reason'],'sample_delay')
        return r

    def feed(self,r,problem=''):
        a=r.fast.toolhead_adapter
        if problem!='pwm':r.a.last_pwm_value=0.
        for i in range(1,23):
            r.f.now+=.1
            stamp=r.f.now
            if i==1:
                for j in range(4,0,-1):
                    if problem=='gap' and j==3:continue
                    bad=j==2 and problem=='open'
                    a.trace.add(stamp-.1*j,1. if bad else .95,None if bad else 21.5,
                                'disconnected' if bad else 'connected',r.a,False)
            if problem!='frozen':
                a.trace.add(stamp,.95,45. if problem=='jump' else 21.5,'connected',r.a,True)
                r.source.last_read_time=stamp
            r.source.last=stamp
            if problem=='stop' and i==6:r.call('stop')
            if problem=='pose' and i==6:r.f.pos[1]+=1
            if problem=='cut' and i==5:a.heat_off_sequence+=1
            if problem=='manual' and i==6:a.manual_detach=(1,2,3)
            if problem=='checking' and i==4:r.sensor['state']='checking'
            if problem=='valid' and i==3:a.valid_samples=0
            if problem=='heater' and i==4:r.b.target_temp=100.
            if problem=='lock' and i==7:a.drop_hold.locked=lambda:True
            if problem=='tool' and i==7:r.tool['active_tool']=2
            if problem=='trip' and i==5:r.s['flex_xy_guard']['trips']=1
            if problem=='timeout':r.h.rack.deadline=r.h.rack.recheck_end=stamp
            if problem=='screen':r.h.rack.until=stamp
            r.h.tick(r.f.now)
            if not r.h.active or r.a.target_temp:break
            self.assertFalse(r.n.target_temp)
            self.assertEqual(len(r.log),1)
        return i

    def test_sample_arrival_during_check(self):
        for case in ('arrival','future','disconnected','stale'):
            with self.subTest(case=case):
                r=Run(True)
                r.call(mask=1,heat=1,count=1)
                r.until(lambda:r.n.target_temp)
                original=r.h.status
                def status(name):
                    if name=='lugo_recovery':
                        r.f.now+=.0021
                        r.source.last=r.f.now
                        if case=='future':r.source.last+=.001
                        if case=='disconnected':r.sense(False)
                        if case=='stale':r.source.last-=.7
                    return original(name)
                r.h.status=status
                r.tick()
                if case=='arrival':
                    self.assertTrue(r.h.active,r.h.result)
                    self.assertEqual(r.n.targets,[200.])
                    r.call('stop');r.tick()
                else:
                    self.assertFalse(r.h.active)
                    self.assertEqual(r.n.target_temp,0.)
                self.assertEqual(len(r.log),1)

    def test_heater_sample_snapshot(self):
        for case in ('stable','arrival','two','continuous','open','clock','adc_back',
                     'long_read','presence','checking','fault','deadline','valid'):
            with self.subTest(case=case):
                r=Run(True)
                r.call(mask=1,heat=1,count=1)
                r.until(lambda:r.n.target_temp)
                r.a.temp=178.5
                r.source.last_read_time=5444.7
                original=r.a.get_status
                calls=[]
                def status(t):
                    calls.append(t)
                    if len(calls)<=dict(stable=0,two=2,continuous=3).get(case,1):
                        r.f.now+=.0001
                        r.source.last=r.f.now
                        r.source.last_read_time+=.1
                        r.f.now+=.0011
                        if case=='open':r.sense(False)
                        if case=='clock':r.source.last=r.f.now+.0001
                        if case=='adc_back':r.source.last_read_time-=.2
                        if case=='long_read':r.f.now+=.36
                        if case=='presence':r.sensor['filament_detected']=False
                        if case=='checking':r.sensor['state']='checking'
                        if case=='fault':r.fast.toolhead_adapter.failed=True
                        if case=='deadline':r.h.rack.until=r.f.now
                        if case=='valid':r.fast.toolhead_adapter.valid_samples=0
                    return original(t)
                r.a.get_status=status
                r.tick()
                if case in ('stable','arrival','two'):
                    self.assertTrue(r.h.active,r.h.result)
                    self.assertEqual(len(calls),dict(stable=1,arrival=2,two=3)[case])
                    self.assertEqual(r.n.targets,[200.])
                    r.call('stop');r.tick()
                else:
                    self.assertFalse(r.h.active)
                    self.assertEqual(r.n.target_temp,0.)
                    self.assertEqual(r.a.target_temp,0.)
                self.assertEqual(len(r.log),1)

    def test_delivery_only(self):
        r=self.delayed()
        deadline=r.h.rack.deadline
        self.assertGreaterEqual(self.feed(r),9)
        self.assertEqual(r.h.rack.deadline,deadline)
        self.assertEqual(r.a.target_temp,200.)
        self.assertEqual(r.h.data['events'][-1]['reason'],'delivery_verified')
        self.assertEqual(len(r.log),1)
        r.a.temp=200.
        r.until(lambda:not r.h.active)
        self.assertEqual(r.h.phase,'passed')
        self.assertEqual(len(r.log),2)

    def test_delivery_veto(self):
        for error in ('open','gap','jump','frozen','manual','checking','valid','lock','stop',
                      'pose','trip','tool','heater','pwm','timeout','screen','cut'):
            with self.subTest(error=error):
                r=self.delayed()
                self.feed(r,error)
                self.assertFalse(r.h.active)
                self.assertEqual(r.n.targets,[200.,0.])
                self.assertEqual(len(r.log),1)
                self.assertNotEqual(r.h.data['events'][-1]['reason'],'delivery_verified')

    def test_delay_repeat(self):
        r=self.delayed()
        self.feed(r)
        r.f.now+=.4
        r.h.tick(r.f.now)
        self.assertFalse(r.h.active)
        self.assertEqual(r.h.data['events'][-1]['reason'],'repeated_delay')
        self.assertEqual(r.n.targets,[200.,0.,200.,0.])
        self.assertEqual(len(r.log),1)

    def test_sensor_evidence(self):
        import json
        for aux in (False,True):
            r=Run(aux)
            r.call(heat=1)
            r.until(lambda:r.n.target_temp)
            for n in range(8):
                r.h.rack.event('previous_%d'%n)
            r.sense(False)
            r.tick()
            self.assertFalse(r.h.active)
            self.assertEqual(r.n.target_temp,0.)
            events=r.h.result['data']['events']
            self.assertEqual(len(events),6)
            self.assertEqual(events[0]['reason'],'previous_0')
            event=r.h.result['data']['events'][-1]
            self.assertEqual(event['reason'],'presence_mismatch')
            self.assertEqual(event['before_cut'][0][0],200.)
            self.assertEqual(event['tool'],1)
            self.assertEqual(event['stage'],'heating')
            json.dumps(event,allow_nan=False)
            self.assertEqual(len(r.log),1)

    def test_first_samples(self):
        for issue in ('ok','reset','timeout','open'):
            r=Run(True)
            r.source.count=6
            r.source.candidate='connected'
            a=r.fast.toolhead_adapter
            a.valid_samples=6
            r.call(heat=1,mask=1,count=1)
            r.until(lambda:bool(r.log))
            self.assertEqual(r.h.rack.state,'settling')
            self.assertFalse(r.a.targets or r.n.targets)
            if issue=='ok':
                r.source.count=a.valid_samples=9
                r.until(lambda:r.a.target_temp)
                r.a.temp=200.
            if issue=='reset':a.valid_samples=3
            if issue=='open':r.sense(False)
            r.until(lambda:not r.h.active)
            self.assertEqual(r.h.phase,'passed' if issue=='ok' else 'failed')
            self.assertEqual(len(r.log),2 if issue=='ok' else 1)
            if issue!='ok':self.assertFalse(r.a.targets or r.n.targets)


    def test_thermal(self):
        for reason in ('stall','timeout','drop','partial','pwm'):
            r = Run(True)
            r.call(heat=1)
            r.until(lambda:r.n.target_temp)
            r.n.temp=200.
            if reason=='stall':r.a.last_pwm_value=1.
            if reason=='drop':r.fast.toolhead_adapter.failed=True
            if reason=='pwm':r.a.temp,r.n.last_pwm_value=200.,1.
            if reason=='partial':
                for _ in range(20):r.tick()
                self.assertEqual(len(r.log),1)
                r.a.temp=200.
                r.tick()
                for _ in range(8):r.tick()
                self.assertEqual(len(r.log),1)
                r.call('stop')
            r.until(lambda:not r.h.active,1300)
            if reason=='stall':self.assertLess(r.f.now,14.)
            self.assertEqual(len(r.log),1)
            self.assertEqual((r.n.target_temp,r.a.target_temp),(0.,0.))
