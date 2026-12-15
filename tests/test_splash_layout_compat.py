import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1] / "maintenance"


class SplashCompatibility(unittest.TestCase):
    def test_recovery_buttons(self):
        gi = MagicMock()
        gtk = gi.repository.Gtk
        includes = MagicMock()
        modules = {"gi": gi, "gi.repository": gi.repository, "ks_includes": includes,
                   "ks_includes.functions": MagicMock(), "ks_includes.KlippyGtk": MagicMock(),
                   "ks_includes.screen_panel": ModuleType("screen_panel")}
        modules["ks_includes.screen_panel"].ScreenPanel = object
        with patch.dict(sys.modules, modules):
            panel = runpy.run_path(str(ROOT / "design3/panels/splash_screen.py"))["Panel"]
            for source in (None, ROOT / "lugo_layout.py", ROOT / "design3/ks_includes/lugo_layout.py"):
                layout = ModuleType("lugo_layout")
                if source:
                    layout.__dict__.update(runpy.run_path(str(source)))
                    self.assertTrue(callable(layout.single_line))
                sys.modules["ks_includes.lugo_layout"] = layout
                for caption in ("重新连接", "다시 연결", "Reconnect", "再接続", "Volver a conectar"):
                    button = MagicMock()
                    button._d3_recovery_row = False
                    modules["ks_includes.KlippyGtk"].find_widget.return_value.get_text.return_value = caption
                    label = gtk.Label.return_value = MagicMock()
                    label._lugo_fit_connected = False
                    panel.format_action(MagicMock(), button)
                    self.assertEqual(gtk.Label.call_args.kwargs["label"], caption)
                    label.set_lines.assert_called_once_with(1)
                    label.set_line_wrap.assert_called_once_with(False)
                    button.add.assert_called_once()
                    if source:
                        label.connect.assert_any_call("size-allocate", layout._fit_caption)
