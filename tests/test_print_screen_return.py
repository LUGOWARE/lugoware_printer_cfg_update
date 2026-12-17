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

    def setUp(self):
        self.gtk = Mock()
        self.timers = Mock()
        self.p = methods('job_status.py', ('resume','_dock_hold','_query_resume','_resume_status',
                         'resume_dock_confirm','_clear_resume'),
                         {'_':str,'Gtk':self.gtk,'Pango':Mock(),'GLib':self.timers})
        self.p.state = 'paused'
        self.p.filename = 'test.gcode'
        self.p._gtk = Mock()
        self.p._gtk.Dialog.side_effect = lambda *args: Mock()
        self.p._printer = Mock()
        self.fast = dict(phase='dock_sensor_hold', dock_recovery_ready=True,
                         dock_recovery_id=8, cleaning=False, requested=False)
        self.p._printer.get_stat.return_value = self.fast
        self.sensor = dict(state='disconnected',filament_detected=False)
        self.status = {'pause_resume':dict(is_paused=True),'fast_cancel':self.fast,
                       'filament_switch_sensor toolhead_sensor':self.sensor}
        self.screen = self.p._screen = Mock(dialogs=[],_lugo_cancel_pending=False)
        self.send = self.screen._ws.send_method

    def answer(self):
        method, query, callback = self.send.call_args.args
        self.assertEqual(method,'printer.objects.query')
        self.assertIn('filament_switch_sensor toolhead_sensor',query['objects'])
        callback({'result':{'status':self.status}})
        return callback

    def confirm(self):
        self.p.resume('button')
        self.answer()
        self.screen._send_action.assert_not_called()
        d = self.p._resume_dock_dialog
        self.assertIsNotNone(d)
        self.p.resume_dock_confirm(d,self.gtk.ResponseType.YES,8)
        self.p.resume_dock_confirm(d,self.gtk.ResponseType.YES,8)
        self.assertEqual(self.send.call_count,2)
        self.screen._send_action.assert_not_called()

    def test_confirm_then_fresh_detached_only_once(self):
        self.confirm()
        callback=self.answer()
        callback({'result':{'status':self.status}})
        self.screen._send_action.assert_called_once_with(None,'printer.gcode.script',
            {'script':'TOOLHEAD_RESUME_DOCK CONFIRMED=8'})

    def test_retry_on_ambiguous_sensor(self):
        for state,detected in [('checking',False),('stale',False),('connected',True),
                               ('invalid',False),('disconnected',True),('disconnected',None)]:
            with self.subTest(state=state,detected=detected):
                self.setUp()
                self.sensor.update(state=state,filament_detected=detected)
                self.confirm()
                self.answer()
                self.screen._send_action.assert_not_called()
                self.assertEqual(self.p._gtk.Dialog.call_count,2)
                self.sensor.update(state='disconnected',filament_detected=False)
                self.p.resume_dock_confirm(self.p._resume_dock_dialog,self.gtk.ResponseType.YES,8)
                self.answer()
                self.screen._send_action.assert_called_once()

    def test_cancelled_or_changed_record(self):
        for attr in [dict(requested=True),dict(cleaning=True),dict(dock_recovery_id=9),
                     dict(dock_recovery_ready=False), dict(phase='normal'),dict(cleaning=None)]:
            with self.subTest(attr=attr):
                self.setUp()
                self.confirm()
                self.fast.update(attr)
                self.answer()
                self.screen._send_action.assert_not_called()

    def test_unpaused(self):
        self.confirm()
        self.status['pause_resume']['is_paused']=False
        self.answer()
        self.screen._send_action.assert_not_called()

    def test_timeout_then_late_answer(self):
        self.confirm()
        _,cb,arg=self.timers.timeout_add_seconds.call_args.args
        cb(arg)
        self.answer()
        self.screen._send_action.assert_not_called()

    def test_cancel_dialog(self):
        self.p.resume(None)
        self.answer()
        self.p.resume_dock_confirm(self.p._resume_dock_dialog,self.gtk.ResponseType.NO,8)
        self.screen._send_action.assert_not_called()
        self.assertEqual(self.send.call_count,1)

    def test_normal_pause(self):
        self.fast['phase']='normal'
        self.p.resume('button')
        self.answer()
        self.screen._send_action.assert_called_once_with('button','printer.print.resume',{})

    def test_footer(self):
        tree=ast.parse((PANELS.parent/'ks_includes/design3_job.py').read_text(encoding='utf8'))
        ns={'Gtk':Mock(),'detach':Mock(),'bounded':Mock(),'_':str}
        exec(compile(ast.Module(body=[n for n in tree.body if getattr(n,'name',None)=='footer'],type_ignores=[]),'footer','exec'),ns)
        self.p.buttons={k:Mock() for k in ('button_grid','resume','cancel','design3_adjust','design3_exclude')}
        self.p._config=Mock()
        self.p._config.get_main_config.return_value={"language":"ko"}
        grid=self.p.buttons['button_grid']
        grid.get_children.return_value=[]
        for phase,expected in [('dock_sensor_hold',['resume','cancel','design3_adjust','design3_exclude']),('normal',['resume','cancel','design3_adjust','design3_exclude'])]:
            grid.reset_mock()
            self.fast['phase']=phase
            ns['footer'](self.p)
            self.assertEqual([c.args[0] for c in grid.attach.call_args_list],[self.p.buttons[k] for k in expected])
