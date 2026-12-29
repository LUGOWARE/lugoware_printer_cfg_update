"""Exercise native panel navigation without invoking GTK or the printer."""
import ast
import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / 'maintenance/design3'


def panel(path, methods, base=object):
    tree = ast.parse((ROOT / path).read_text(encoding='utf8'))
    cls = next(c for c in tree.body if isinstance(c, ast.ClassDef) and
               all(any(getattr(n, 'name', '') == m for n in c.body) for m in methods))
    cls.bases = [ast.Name(id='Parent', ctx=ast.Load())]
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in methods]
    ns = dict(Parent=base, logging=logging, _=str, KlippyGcodes=NS(MOVE_ABSOLUTE='G90'))
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), path, 'exec'), ns)
    return ns[cls.name]


class Navigation(unittest.TestCase):
    def setUp(self):
        base = panel('ks_includes/screen_panel.py', ['back'])
        self.p = p = panel('panels/move.py', ['show_position_keypad', 'hide_numpad',
                            'submit_position', 'back', 'deactivate'], base)()
        self.bar = bar = panel('panels/base_panel.py', ['home', 'back', '_leave_finished_job'])()
        bar.current_panel = p
        p._screen = bar._screen = Mock(_cur_panels=['main', 'move'])
        p._screen._menu_go_back.side_effect = lambda *args: p.deactivate()
        p.numpad_target = p._position_session = None
        p.menu = ['move_menu']
        p.labels = {'move_menu': object()}
        self.visible = [p.labels['move_menu']]
        p.content = NS(get_children=self.visible.copy, remove=self.visible.remove,
                       add=self.visible.append, show_all=Mock())
        p._position_box = object()
        p._position_title, p._position_value, p._position_keypad = Mock(), Mock(), Mock()
        p._printer = Mock()
        p._printer.get_stat.side_effect = lambda obj, key: 'xyz' if obj=='toolhead' else [1,2,3]
        p._printer.get_config_section.return_value = {'max_velocity': 100}
        p.ks_printer_cfg = Mock()
        p.ks_printer_cfg.getint.return_value = 5
        self.waiting = []
        advanced = panel('panels/move_advanced.py', ['submit_position'])
        modules = patch.dict(sys.modules, {
            'ks_includes.widgets.keypad': NS(Keypad=Mock()),
            'ks_includes.lugo_layout': NS(identified_motion=lambda s,w,f: self.waiting.append(f)),
            'panels.move_advanced': NS(Panel=advanced)})
        modules.start()
        self.addCleanup(modules.stop)

    def restored(self):
        self.assertIsNone(self.p.numpad_target)
        self.assertIsNone(self.p._position_session)
        self.assertEqual(self.visible, [self.p.labels['move_menu']])

    def test_back_twice(self):
        for axis in 'XYZ':
            self.p._screen._menu_go_back.reset_mock()
            self.p.show_position_keypad(None, axis)
            self.p._position_keypad.clear.reset_mock()
            self.bar.back()
            self.p._screen._menu_go_back.assert_not_called()
            self.p._position_keypad.clear.assert_called_once()
            self.restored()
            self.bar.back()
            self.p._screen._menu_go_back.assert_called_once_with()
            self.restored()

    def test_cached_reentry(self):
        for axis in 'XYZ':
            for close in (self.bar.home, self.p.deactivate, self.p.hide_numpad):
                self.p.show_position_keypad(None, axis)
                close()
                self.restored()
                self.p.deactivate()
                self.restored()
        self.p._screen._send_action.assert_not_called()

    def test_late_check_after_reopen(self):
        for axis in 'XYZ':
            for close in (self.bar.back, self.bar.home):
                self.p.show_position_keypad(None, axis)
                self.p.submit_position(8)
                close()
                self.p.show_position_keypad(None, axis)
                self.waiting.pop()()
                self.p._screen._send_action.assert_not_called()
                self.assertEqual(self.visible, [self.p._position_box])
                self.bar.back()

    def test_confirmed_position(self):
        for axis in 'XYZ':
            self.p.show_position_keypad(None, axis)
            self.p.submit_position(12)
            self.waiting.pop()()
            self.assertIn('G0 '+axis+'12 ', self.p._screen._send_action.call_args.args[2]['script'])
            self.restored()
        self.assertEqual(self.p._screen._send_action.call_count, 3)
