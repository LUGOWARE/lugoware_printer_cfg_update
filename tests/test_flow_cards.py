import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch


class FlowCards(unittest.TestCase):
    def setUp(self):
        class ScreenPanel:
            def __init__(self, screen, title):
                self.content = Mock()
                self._gtk = screen.gtk
                self._screen = screen

        gtk = Mock()
        gtk.Label.side_effect = lambda **kw: Mock()
        gtk.Button.side_effect = lambda: Mock()
        modules = {
            'gi.repository': NS(Gtk=gtk, GLib=Mock(), Pango=Mock()),
            'ks_includes.screen_panel': NS(ScreenPanel=ScreenPanel),
            'ks_includes.widgets.keypad': NS(Keypad=Mock()),
        }
        with patch.dict(sys.modules, modules):
            panel = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                       'maintenance/design3/panels/design3_flow.py'),
                                   init_globals={'_': str})['Panel']
        screen = Mock()
        screen.gtk.Image.side_effect = lambda name, w, h: name
        self.p = panel(screen)
        self.p.active = True
        self.p.rates = (1, 100, 200, 100)
        self.p.rate_socket = screen._ws
        self.p.paint()

    def test_directions(self):
        self.assertEqual(len(self.p.rows), 4)
        self.p.send = Mock()
        for i, (up, value, down) in enumerate(self.p.rows):
            up.set_image.assert_called_once_with('arrow-up')
            down.set_image.assert_called_once_with('arrow-down')
            value.set_label.assert_called_with(f'{self.p.rates[i]}%')
            up.set_sensitive.assert_called_with(i != 2)
            down.set_sensitive.assert_called_with(i != 0)
            for button, delta in ((up,1), (value,0), (down,-1)):
                button.connect.assert_called_once_with('clicked', self.p.change, i, delta)
                if delta and button.set_sensitive.call_args.args[0]:
                    self.p.change(button, i, delta)
                    self.p.send.assert_called_with(f'SET_TOOL_FLOW TOOL={i} RATE={self.p.rates[i]+delta}')

    def test_materials(self):
        self.p.show_materials({'materials':['PLA','PETG','TPU','ABS'], 'used':[True]*3+[False]})
        for label, text in zip(self.p.materials, ('PLA','PETG','TPU','Unused')):
            label.set_text.assert_called_with(text)
        self.p.show_materials({})
        self.p.paint()
        for label, row in zip(self.p.materials, self.p.rows):
            label.set_text.assert_called_with('—')
            row[1].set_sensitive.assert_called_with(True)

    def test_keypad(self):
        self.p.change(None, 1, 0)
        self.assertIsNotNone(self.p.pad)
        for row in self.p.rows:
            for b in row:
                b.set_sensitive.assert_called_with(False)
        self.p.send = Mock()
        self.p.apply_rate(1, 105)
        self.p.send.assert_called_once_with('SET_TOOL_FLOW TOOL=1 RATE=105')
        self.assertIsNone(self.p.pad)
