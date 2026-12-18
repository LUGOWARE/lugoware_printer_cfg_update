import ast
from unittest import mock
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
import test_fast_cancel_current as fixtures

class ResetTests(unittest.TestCase):
    def setUp(self):
        self.fx = f = fixtures.Tests()
        f.setUp()
        self.fast = o = f.obj
        o.requested = False
        o.mesh_active = o.homing_active = o.dock_abort = False
        self.cmd = Obj(error=ValueError, get_int=lambda *a, **kw: 1)
        self.states = {
            'gcode_macro TOOL_STATE': dict(changing=1, active_tool=0, is_parked=1, parked_tool=1),
            'gcode_macro PREPARE_STATE': dict(busy=0, last_tool=1, prime_tool=1),
            'filament_switch_sensor toolhead_sensor': dict(filament_detected=False, state='disconnected', source='PA2 thermistor'),
            'print_stats': dict(state='cancelled'), 'pause_resume': dict(is_paused=False),
            'idle_timeout': dict(state='Ready'), 'extruder': dict(target=0),
            'heater_generic Toolhead': dict(target=0), 'webhooks': dict(state='ready')}
        for key, values in self.states.items():
            f.objects[key] = Obj(get_status=lambda t, v=values: v)
        f.objects['pause_resume'].cmd_CANCEL_PRINT = lambda c: None
        o.sd.current_file = None

    def test_empty_reset_only_writes_variables(self):
        self.fast.reset_tool_state(self.cmd)
        script = '\n'.join(self.fx.log)
        for field in ['active_tool VALUE=-1', 'changing VALUE=0', 'parked_tool VALUE=-1', 'busy VALUE=0']:
            self.assertIn(field, script)
        self.assertTrue(all(x.startswith('SET_GCODE_VARIABLE ') for x in script.splitlines()))

    def test_refuse_unsafe_conditions(self):
        for key, field, value in [
            ('print_stats','state','printing'), ('print_stats','state','paused'),
            ('pause_resume','is_paused',True), ('idle_timeout','state','Printing'),
            ('extruder','target',220), ('heater_generic Toolhead','target',150),
            ('filament_switch_sensor toolhead_sensor','state','checking'),
            ('filament_switch_sensor toolhead_sensor','filament_detected',True)]:
            with self.subTest(field=field):
                old = self.states[key][field]
                self.states[key][field] = value
                with self.assertRaises(ValueError):
                    self.fast.reset_tool_state(self.cmd)
                self.states[key][field] = old
        self.assertFalse(self.fx.log)

    def test_reconnect_during_check(self):
        def change(t):
            self.states['filament_switch_sensor toolhead_sensor']['filament_detected'] = True
            return t
        self.fast.reactor.pause = change
        with self.assertRaises(ValueError):
            self.fast.reset_tool_state(self.cmd)
        self.assertFalse(self.fx.log)

    def test_verified_cancel_releases_changing(self):
        self.fast.requested = True
        self.states['gcode_macro TOOL_STATE']['active_tool'] = -1
        self.fast.finish(0)
        self.assertIn('VARIABLE=changing VALUE=0', '\n'.join(self.fx.log))

    def test_failed_cancel_keeps_interlock(self):
        self.fx.homed = ''
        self.fast.requested = True
        self.fast.finish(0)
        self.assertNotIn('VARIABLE=changing VALUE=0', '\n'.join(self.fx.log))

    def test_panel_reset_prompt(self):
        source = Path(__file__).resolve().parents[1]/'maintenance/design3/panels/tool_prepare.py'
        method = next(n for n in ast.walk(ast.parse(source.read_bytes()))
                      if isinstance(n, ast.FunctionDef) and n.name == '_reset_candidate')
        method.decorator_list = []
        ns = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), ns)
        candidate = ns['_reset_candidate']
        self.assertTrue(candidate(self.states))
        self.states['print_stats']['state'] = 'paused'
        self.assertFalse(candidate(self.states))
        self.states['print_stats']['state'] = 'standby'
        self.states['gcode_macro TOOL_STATE'].update(changing=0,active_tool=-1)
        self.assertFalse(candidate(self.states))
        self.states['gcode_macro PREPARE_STATE']['busy'] = 1
        self.assertTrue(candidate(self.states))

    def test_cancel_unverified_return_never_clears(self):
        self.fast.requested = self.fast.critical = True
        self.fast.phase = 'parking'
        self.fast.toolhead_adapter = Obj(fault_wait_position=lambda *a, **kw: True)
        self.states['gcode_macro TOOL_STATE']['active_tool'] = -1
        self.fast.finish(0)
        self.assertNotIn('VARIABLE=changing VALUE=0', '\n'.join(self.fx.log))

    def test_refuse_during_cleanup_or_without_confirmation(self):
        for attr in ('critical', 'requested', 'cleaning', 'mesh_active', 'homing_active'):
            setattr(self.fast, attr, True)
            with self.assertRaises(ValueError):
                self.fast.reset_tool_state(self.cmd)
            setattr(self.fast, attr, False)
        self.cmd.get_int = lambda *a: 0
        with self.assertRaises(ValueError):
            self.fast.reset_tool_state(self.cmd)
        self.assertFalse(self.fx.log)

    def test_reset_button_does_not_repeat_motion(self):
        source = Path(__file__).resolve().parents[1]/'maintenance/design3/panels/tool_prepare.py'
        method = next(n for n in ast.walk(ast.parse(source.read_bytes()))
                      if isinstance(n, ast.FunctionDef) and n.name == '_reset_response')
        ns = {'Gtk': Obj(ResponseType=Obj(YES=1))}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), ns)
        socket = mock.Mock(connected=True)
        ui = Obj(_gtk=mock.Mock(), _screen=Obj(_ws=socket), _active=True, _generation=2,
                 _action_pending=False, _action_query=None, _action_done=mock.Mock())
        for choice, generation in [(0, 2), (1, 1), (1, 2), (1, 2)]:
            ns['_reset_response'](ui, None, choice, generation, socket)
        socket.send_method.assert_called_once_with('printer.gcode.script',
            {'script': 'LUGO_RESET_TOOL_STATE CONFIRM_EMPTY=1'}, ui._action_done)
