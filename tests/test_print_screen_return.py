import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

PANELS = Path(__file__).resolve().parents[1] / 'maintenance/design3/panels'


def methods(file, names, namespace):
    tree = ast.parse((PANELS / file).read_text(encoding='utf-8'))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), file, 'exec'), namespace)
    return type('PanelStub', (), {name: namespace[name] for name in names})()


class PrintScreenTests(unittest.TestCase):
    def test_idle_timer_resets_and_returns_only_when_safe(self):
        timer = NS(timeout_add=Mock(side_effect=[10, 11, 12]), source_remove=Mock())
        panel = methods('base_panel.py', ('can_return_to_print', 'reset_print_return', 'return_to_print'),
                        {'GLib': timer, 'Gtk': NS(grab_get_current=lambda: None)})
        panel.print_return_timer = None
        screen = panel._screen = NS(
            printer=NS(state='printing'), _cur_panels=['job_status', 'temperature'],
            dialogs=[], keyboard=None, lock_screen=NS(lock_box=None),
            screensaver=NS(is_showing=False), show_panel=Mock())
        panel.reset_print_return()
        timer.timeout_add.assert_called_with(30000, panel.return_to_print)
        panel.reset_print_return()
        timer.source_remove.assert_called_once_with(10)
        screen.dialogs.append(object())
        self.assertFalse(panel.return_to_print())
        self.assertEqual(panel.print_return_timer, 12)
        screen.show_panel.assert_not_called()
        screen.dialogs.clear()
        self.assertFalse(panel.return_to_print())
        screen.show_panel.assert_called_once_with('job_status', remove_all=True)
        screen.printer.state = 'paused'
        self.assertFalse(panel.can_return_to_print())

    def test_resume_uses_fresh_state_and_requires_dock_confirmation(self):
        response_type = NS(YES=1, NO=0, APPLY=2)
        panel = methods('job_status.py', ('resume', '_resume_status', 'resume_dock_confirm'),
                        {'_': lambda text: text, 'Gtk': NS(Label=Mock(), ResponseType=response_type)})
        screen = panel._screen = NS(_ws=NS(send_method=Mock(return_value=True)), dialogs=[],
                                  _send_action=Mock(), show_popup_message=Mock(), show_all=Mock())
        dialog = Mock()
        panel._gtk = NS(Dialog=Mock(return_value=dialog), remove_dialog=Mock())
        panel.resume('button')
        method, params, callback, widget = screen._ws.send_method.call_args.args
        self.assertEqual(method, 'printer.objects.query')
        self.assertIn('fast_cancel', params['objects'])
        self.assertEqual(widget, 'button')
        def reply(fast_cancel):
            callback({'result': {'status': {'pause_resume': {'is_paused': True},
                                            'fast_cancel': fast_cancel}}}, method, params, widget)
        reply({'phase': 'dock_sensor_hold', 'dock_recovery_ready': True, 'dock_recovery_id': 5, 'tool': 2})
        panel._gtk.Dialog.assert_called_once()
        screen._send_action.assert_not_called()
        panel.resume_dock_confirm(dialog, response_type.NO, 5)
        screen._send_action.assert_not_called()
        panel.resume_dock_confirm(dialog, response_type.YES, 5)
        screen._send_action.assert_called_once_with(None, 'printer.gcode.script',
                                                   {'script': 'RESUME DOCK_CONFIRMED=5'})
        screen._send_action.reset_mock()
        panel.resume_dock_confirm(dialog, response_type.APPLY, 5)
        screen._send_action.assert_called_once_with(None, 'printer.gcode.script',
            {'script': 'TOOLHEAD_RESUME_DOCK CONFIRMED=5 PARK_ATTACHED=1'})
        screen._send_action.reset_mock()
        reply({'phase': 'dock_sensor_hold', 'dock_recovery_ready': False, 'dock_recovery_id': 5})
        screen.show_popup_message.assert_called_once()
        screen._send_action.assert_not_called()
        held = {'phase': 'dock_sensor_hold', 'dock_recovery_ready': True, 'dock_recovery_id': 8}
        for condition in ('checking', 'stale', 'invalid', 'short_circuit', 'disconnected'):
            callback({'result': {'status': {'pause_resume': {'is_paused': True},
                      'fast_cancel': held, 'filament_switch_sensor toolhead_sensor':
                      {'state': condition, 'filament_detected': False}}}}, method, params, widget)
        screen._send_action.assert_called_once_with('button', 'printer.gcode.script',
            {'script': 'TOOLHEAD_RESUME_DOCK CONFIRMED=8'})
        screen._send_action.reset_mock()
        reply({'phase': 'docked', 'requested': True})
        screen._send_action.assert_not_called()
        reply({'phase': 'docked'})
        screen._send_action.assert_called_once_with('button', 'printer.print.resume', {})
