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
        self.cmd = Obj(error=ValueError, get_int=lambda key, default, **kw: 1 if key == "CONFIRM_EMPTY" else default)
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
        ui._tracked_done = lambda: ui._action_done
        for choice, generation, slot in [(0, 2, 0), (1, 1, 0), (1, 2, None), (1, 2, -1)]:
            dialog = ui._confirm_dialog = mock.Mock()
            ns['_reset_response'](ui, dialog, choice, generation, socket, slot)
        ns['_reset_response'](ui, dialog, 1, 2, socket, -1)
        socket.send_method.assert_called_once_with('printer.gcode.script',
            {'script': 'LUGO_RESET_TOOL_STATE CONFIRM_EMPTY=1 EXPECTED_TOOL=-1'}, ui._action_done)

    def test_slot_change_and_switch_bounce(self):
        self.cmd.get_int = lambda key, *a, **kw: 1
        with self.assertRaises(ValueError):
            self.fast.reset_tool_state(self.cmd)
        self.assertFalse(self.fx.log)
        self.cmd.get_int = lambda key,*a,**kw: int(key == 'CONFIRM_EMPTY')
        self.fast.reactor.pause = lambda t: self.states['gcode_macro TOOL_STATE'].update(active_tool=2)
        with self.assertRaises(ValueError):
            self.fast.reset_tool_state(self.cmd)
        self.assertFalse(self.fx.log)

    def test_standard_empty_prompt(self):
        p=Path(__file__).resolve().parents[1]/'maintenance/design3/panels/tool_prepare.py'
        defs=[n for n in ast.walk(ast.parse(p.read_bytes())) if isinstance(n,ast.FunctionDef) and n.name in ('_manual_empty_notice','_reset_candidate')]
        clock=mock.Mock()
        ns={'time':clock}
        exec(compile(ast.Module(body=defs,type_ignores=[]),str(p),'exec'),ns)
        panel=Obj(_reset_candidate=ns['_reset_candidate'], _action_pending=False,_action_query=None,
                  _generation=1,_confirm_dialog=None,_popup_slot=None,_offer_reset=mock.Mock(),_gtk=mock.Mock())
        st=self.states
        st['gcode_macro TOOL_STATE'].update(changing=0,active_tool=2)
        st['filament_switch_sensor toolhead_sensor']=dict(filament_detected=False)
        st['fast_cancel']=dict(requested=False,cleaning=False,phase='normal')
        def poll(t):
            clock.monotonic.return_value=panel._requested_at=t
            ns['_manual_empty_notice'](panel,st)
        for key,flag,v in [('pause_resume','is_paused',True),('print_stats','state','printing'),
                           ('fast_cancel','requested',True),('extruder','target',None),
                           ('filament_switch_sensor toolhead_sensor','filament_detected',True),
                           ('gcode_macro PREPARE_STATE','busy',1),('idle_timeout','state','Printing')]:
            old=st[key][flag]
            st[key][flag]=v
            poll(0);poll(2)
            st[key][flag]=old
        st['extruder']['target'] = 220
        poll(4)
        panel._offer_reset.assert_not_called()
        poll(6);poll(8)
        panel._offer_reset.assert_called_once()
        panel._confirm_dialog=object()
        st['filament_switch_sensor toolhead_sensor']['filament_detected']=True
        poll(10)
        panel._gtk.remove_dialog.assert_called_once()
        self.assertIsNone(panel._confirm_dialog)

        panel._generation += 1
        st['filament_switch_sensor toolhead_sensor'].update(filament_detected=False, source='PA2 thermistor',
            state='disconnected', sensor_connected=False, diagnostic_only=False)
        st['gcode_macro PREPARE_STATE'].update(busy=1, motor_released=1)
        poll(12); poll(14)
        self.assertEqual(panel._offer_reset.call_count, 2)

    def test_exit_trace_no_motion(self):
        sample=mock.Mock()
        self.fast.reactor.register_callback=sample
        self.fast.exit_trace(Obj(get_int=lambda *a,**kw:0,get=lambda k:'0'))
        sample.assert_called_once()
        sample.call_args[0][0](42.)
        self.assertFalse(self.fx.log)

    def test_print_transition_invalidates_pending_empty_check(self):
        source = Path(__file__).resolve().parents[1]/'maintenance/design3/panels/tool_prepare.py'
        methods = [n for n in ast.walk(ast.parse(source.read_bytes()))
                   if isinstance(n, ast.FunctionDef) and n.name in
                   ('process_update', '_confirm_empty_sample', '_manual_empty_notice')]
        ns = {'time': mock.Mock()}
        exec(compile(ast.Module(body=methods, type_ignores=[]),str(source),'exec'),ns)
        panel = type('Panel', (), {f.name: ns[f.name] for f in methods})()
        panel._active = True
        panel._switch_revision = 1
        panel._gtk = mock.Mock()
        panel._poll = mock.Mock()
        for state in ('printing', 'paused', 'error'):
            panel._job_active = False
            panel._auto_reset_slot = 0
            panel._confirm_dialog = object()
            panel._empty_sample = sample = ((1,0), 1.)
            panel.process_update('notify_status_update', {'print_stats': {'state': state}})
            self.assertIsNone(panel._confirm_dialog)
            self.assertIsNone(panel._empty_sample)
            self.assertFalse(panel._confirm_empty_sample(sample, None))
            panel.process_update('notify_status_update', {
                'filament_switch_sensor toolhead_sensor': {'filament_detected': False}})
        panel._poll.assert_not_called()

    def test_confirmation_requires_second_request_after_150ms(self):
        source = Path(__file__).resolve().parents[1]/'maintenance/design3/panels/tool_prepare.py'
        methods = [n for n in ast.walk(ast.parse(source.read_bytes()))
                   if isinstance(n, ast.FunctionDef) and n.name in
                   ('_reset_candidate','_manual_empty_notice')]
        ns = {'time': mock.Mock()}
        exec(compile(ast.Module(body=methods,type_ignores=[]),str(source),'exec'),ns)
        panel = type('Panel', (), {f.name: ns[f.name] for f in methods})()
        panel._action_pending = False
        panel._action_query = panel._confirm_dialog = panel._popup_slot = None
        panel._generation = 1
        panel._offer_reset = mock.Mock()
        self.states['fast_cancel'] = dict(requested=False,cleaning=False,phase='normal')
        self.states['gcode_macro TOOL_STATE']['changing'] = 0
        self.states['filament_switch_sensor toolhead_sensor'].update(sensor_connected=False, diagnostic_only=False)
        for sent, received in [(0.,.010), (.159,.170), (.175,.180), (.250,.260)]:
            panel._requested_at = sent
            ns['time'].monotonic.return_value = received
            panel._manual_empty_notice(self.states)
            self.assertEqual(panel._offer_reset.call_count, int(sent >= .160))
