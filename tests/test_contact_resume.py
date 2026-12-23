import unittest
from types import SimpleNamespace as N
from unittest.mock import Mock
import test_contact_hold as fixture
from lugo_dock_recovery import DockRecovery

class Manual(unittest.TestCase):
    def setUp(self):
        c=self.c=fixture.Contact()
        c.setUp()
        self.addCleanup(c.doCleanups)
        f=self.f=c.f
        v=self.v=c.v
        a=self.a=c.a
        fast=v.cancel
        fast.toolhead_adapter=a
        fast.dock_abort=False
        fast.reactor=a.source.reactor
        fast.printer=a.printer
        fast.gcode=g=a.source.gcode
        g.error=RuntimeError
        self.events=[]
        g.run_script_from_command=self.script
        self.rec=fast.dock_recovery=DockRecovery(fast)
        self.rec.home_xy=lambda:self.events.append('home')
        self.rec.record=None
        self.settings={'printer':{'max_accel':10000},'homing_override':{'axes':'z'},
                       'gcode_macro resume_action_t1':{}}
        v.objects.update(configfile=N(get_status=lambda t:dict(settings=self.settings)),
            extruder=N(get_heater=lambda:c.n),heater_generic=None,
            toolhead_auxiliary=a.source,lugo_tool_temperature=N(depth=0,changing=False,start_tool=None))
        v.objects['heater_generic Toolhead']=v.h
        v.objects['toolhead'].get_status=lambda t:dict(position=f.pos,homed_axes='xyz',
            axis_maximum=(381,260,370),print_time=10.,estimated_print_time=t,max_accel=2000)
        self.tool=dict(active_tool=1,is_parked=False,tc_deretract_speed=5.,toolchange_retract=1.,
                       tc_deretract_extra=0.)
        v.objects['gcode_macro TOOL_STATE'].get_status=lambda t:self.tool
        move=v.objects['gcode_move']
        move.get_status=lambda t:dict(position=f.pos,gcode_position=f.pos,absolute_coordinates=True)
        move.position_with_transform=lambda:f.pos
        c.n.can_extrude=True
        a.source.prime_temperature_margin=5.
        fast.stop_wait=lambda:False
        self.cmd=N(error=RuntimeError,get_int=lambda k,d:1 if k=='CONFIRMED' else d)
        self.failure=''
        c.settle()

    def script(self,line):
        self.events.append(line)
        if line.startswith('G1 Z'): self.f.pos[2]=float(line.split()[1][1:])
        if line.startswith('RESUME_ACTION'):
            self.assertIn('RESUME_ACTION_T1 ',line)
            self.assertIn('CONTACT_REDOCK=1',line)
            self.assertEqual(self.c.n.target_temp,0.)
            if self.failure=='dock':raise RuntimeError('failed docking')
            self.v.state='connected'
            self.f.temp=200.
            self.a.valid_samples=9
            self.v.cancel.phase='docking'
            self.a.check_dock_before_heat(self.cmd)
            self.c.n.set_temp(200.)
            self.v.h.set_temp(200.)
            self.a.dock_stage='prime'
            if self.failure!='prime':self.a.prime_complete(self.cmd)
            self.v.cancel.phase='docked'
            self.v.cancel.critical=False
            if self.failure=='cancel': self.v.cancel.requested=True
            if self.failure=='cold': self.c.n.can_extrude=False
        if 'G1 X' in line and self.failure=='xy':raise RuntimeError('return failed')

    def resume(self):
        self.rec.before_line('TOOLHEAD_RESUME_DOCK CONFIRMED=1','TOOLHEAD_RESUME_DOCK',1)
        self.rec.resume(self.cmd)

    def test_success(self):
        self.assertTrue(self.rec.available())
        self.resume()
        self.assertEqual(self.f.h.phase,'resumed')
        self.v.pause.cmd_RESUME.assert_called_once()
        self.assertEqual(self.events[1],'home')
        self.assertEqual(sum(l.startswith('RESUME_ACTION') for l in self.events),1)
        self.assertEqual(self.f.pos[:3],[110.,80.,12.])
        with self.assertRaises(RuntimeError):self.resume()
        self.v.pause.cmd_RESUME.assert_called_once()

    def test_reject(self):
        for key in ('id','attached','job','offset','state','height','park','sensor','guard'):
            with self.subTest(key=key):
                self.setUp()
                if key=='id':self.cmd.get_int=lambda k,d:2 if k=='CONFIRMED' else d
                if key=='attached':self.v.state='connected'
                if key=='job':self.f.sd.current_file=object()
                if key=='offset':self.f.sd.next_file_position+=1
                if key=='state':self.f.pos[0]+=1
                if key=='height':self.f.pos[2]=369.
                if key=='park':self.cmd.get_int=lambda k,d:1
                if key=='sensor':self.a.source.last-=2.
                if key=='guard':self.f.guard='fault'
                with self.assertRaises(RuntimeError):self.resume()
                self.assertFalse(self.events)
                self.assertIsNotNone(self.rec.record)
                self.assertTrue(self.v.pause.is_paused)

    def test_interrupted(self):
        for self.failure in ('dock','prime','cancel','cold','xy'):
            failure=self.failure
            with self.subTest(failure=failure):
                self.setUp()
                self.failure=failure
                with self.assertRaises(RuntimeError):self.resume()
                self.assertEqual((self.c.n.target_temp,self.v.h.target_temp),(0.,0.))
                self.v.pause.cmd_RESUME.assert_not_called()
                self.assertTrue(self.f.h.locked())
                self.assertIsNotNone(self.rec.record)
                self.assertFalse(self.rec.available())
