import unittest
from types import SimpleNamespace as Obj
import test_tool_reset as ref
from toolhead_variant.detachable_heater_sensor import DetachableHeaterSensor


class ControlPID:
    pass


class PreheatReset(unittest.TestCase):
    def rig(self, aux, slot=1):
        t = ref.ResetTests()
        t.setUp()
        self.f, self.st, self.log = f, st, log = t.fast, t.states, t.fx.log
        objects = t.fx.objects
        f.exit_veto = False
        f.motion_handlers = {'PREPARE_ACTION': lambda cmd: self.fail('unguarded release')}
        self.cmd = Obj(error=ValueError, get=lambda *a: 'MOTOR_OFF',
                       get_int=lambda k,d,**kw: {'EXPECTED_TOOL':slot,'CONFIRM_EMPTY':1}.get(k,d))
        st['gcode_macro TOOL_STATE'].update(active_tool=slot, changing=1)
        st['gcode_macro PREPARE_STATE'].update(busy=1, error=1, motor_released=0)
        st['print_stats']['state'] = 'standby'
        self.sensor = st['filament_switch_sensor toolhead_sensor']
        objects['toolhead'].check_busy = lambda now: (0, 1, True)
        objects['lugo_motion'] = Obj(auxiliary=aux)
        st['extruder']['target'] = 220
        self.n = Obj(target_temp=220, min_temp=0, max_temp=300, control=ControlPID())
        objects['extruder'].get_heater = lambda: self.n
        if not aux:
            objects.pop('heater_generic Toolhead')
            self.sensor.clear()
            self.sensor['filament_detected'] = False
            return
        self.sensor.update(sensor_connected=False, diagnostic_only=False)
        a = f.toolhead_adapter = DetachableHeaterSensor.__new__(DetachableHeaterSensor)
        f.dock_recovery = Obj(record=None, recovering=False)
        a.printer, a.nozzle_heater, a.heater = f.printer, self.n, objects['heater_generic Toolhead']
        a.heater.control = ControlPID()
        a.heater.target_temp = a.heater.last_pwm_value = 0
        a.heater.set_temp = lambda v: log.append(('heat',v))
        a.source = Obj(heater_adapter=a,last=0,get_status=lambda now:self.sensor)
        a.manual_controls = (self.n.control, a.heater.control)
        a.failed = a.dock_pending = a.manual_parked = a.require_open = False
        a.manual_detach = a.manual_inspection = a.pending_print_fault = None
        a.dock_stage = a.dock_exit = a.manual_targets = None
        a.drop_hold = Obj(locked=lambda:False)
        a.minimum, a.maximum = 0,300
        a.preheat_dock_unchecked = lambda:False
        return a

    def test_preheat_unchanged(self):
        for aux in (False,True):
            for slot in range(-1,4):
                self.rig(aux,slot)
                self.f.reset_tool_state(self.cmd)
                self.assertEqual(self.n.target_temp,220)
                self.assertTrue(all(x.startswith('SET_GCODE_VARIABLE ') for x in self.log[0].splitlines()))
                self.assertIn('active_tool VALUE=-1', self.log[0])

    def test_race_and_interlocks(self):
        for aux in (False,True):
            for change in ('target','pause','motion','contact','cancel','veto','sd','pid','shutdown'):
                self.rig(aux)
                f = self.f
                ticks = []
                def tick(t):
                    ticks.append(t)
                    if len(ticks)==6:
                        if change=='target':
                            self.st['extruder']['target'] = self.n.target_temp = 221
                        if change=='pause': self.st['pause_resume']['is_paused'] = True
                        if change=='motion': f.printer.lookup_object('toolhead').check_busy=lambda t:(2,1,True)
                        if change=='contact': self.sensor['filament_detected']=True
                        if change=='cancel': f.requested=True
                        if change=='veto': f.exit_veto=True
                        if change=='sd': f.sd.current_file=object()
                        if change=='pid': self.n.control=object()
                        if change=='shutdown': f.printer.is_shutdown=lambda:True
                    return t
                f.reactor.pause=tick
                with self.assertRaises(ValueError): f.reset_tool_state(self.cmd)
                self.assertEqual(len(ticks),6)
                self.assertFalse(self.log)

    def test_aux_interlocks(self):
        for key in ('failed','manual_detach','manual_inspection','dock_pending','dock_stage',
                    'pending_print_fault','dock_exit','recovery','pwm','aux','missing','hold','stale','checking'):
            a = self.rig(True)
            if key=='recovery': self.f.dock_recovery.record={}
            elif key=='pwm': a.heater.last_pwm_value=.01
            elif key=='aux': a.heater.target_temp=100
            elif key=='missing': self.f.toolhead_adapter=None
            elif key=='hold': a.drop_hold.locked=lambda:True
            elif key=='stale': a.source.last=-1
            elif key=='checking': self.sensor['state']='checking'
            else: setattr(a,key,True)
            with self.assertRaises(ValueError): self.f.reset_tool_state(self.cmd)
            self.assertFalse(self.log)

    def test_reconnect_is_not_a_heat_request(self):
        a = self.rig(True)
        self.f.reset_tool_state(self.cmd)
        self.st['gcode_macro TOOL_STATE'].update(active_tool=-1,changing=0)
        a.valid_samples = 9
        for state in ('disconnected','checking','connected','disconnected','connected'):
            self.sensor['state']=state
            a.sync_manual_targets(0)
        self.assertEqual(len(self.log),1)
        self.n.target_temp=225
        a.sync_manual_targets(0)
        self.assertEqual(self.log[-1],('heat',225))

    def test_motor_release(self):
        for aux in (True,False):
            for slot,detected in ((-1,False),(1,False),(1,True),(-1,True)):
                self.rig(aux,slot)
                self.sensor['filament_detected']=detected
                self.f.motion_command('PREPARE_ACTION',self.cmd)
                self.assertTrue(self.log[0].startswith('M84'))
                self.assertEqual('changing VALUE=0' in str(self.log),slot==-1 and not detected)
                self.assertEqual(self.n.target_temp,220)
            self.rig(aux,-1)
            self.st['print_stats']['state']='printing'
            with self.assertRaises(ValueError): self.f.motion_command('PREPARE_ACTION',self.cmd)
            self.assertFalse(self.log)
