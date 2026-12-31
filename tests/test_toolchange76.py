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
        cmd, action, tool = line.split()
        assert cmd == 'PREPARE_ACTION'
        slot = int(tool[-1])
        dock = action == 'ACTION=DOCK'
        assert self.tool['active_tool'] == (-1 if dock else slot)
        self.tool.update(active_tool=slot if dock else -1,parked_tool=-1 if dock else slot)
        self.sense(dock)
        self.log.append((self.f.now,slot,dock))

    def call(self,action='tool_start',**kw):
        p = dict(action=action,mask=5,heat=0,count=2,token='a'*32,confirmed=1,serial=0)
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

    def test_confirmation(self):
        for k,v in [('mask',0),('mask',16),('count',0),('count',100),('heat',2),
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
