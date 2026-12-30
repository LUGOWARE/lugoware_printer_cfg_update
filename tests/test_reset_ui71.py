import ast
import builtins
import gettext
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1] / 'maintenance/design3'


class ResetMessages(unittest.TestCase):
    def test_reset_locales(self):
        with mock.patch.object(sys, 'path', [str(ROOT)] + sys.path):
            from ks_includes import lugo_i18n as lang
            from ks_includes.printer_messages import _reset_messages
            source = ROOT / 'panels/tool_prepare.py'
            tree = ast.parse(source.read_bytes())
            method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_notify')
            ns = {'logging': mock.Mock()}
            exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), ns)
            for code in lang.design3_strings():
                tr = lang.Translations(gettext.NullTranslations(), code).gettext
                with mock.patch.object(builtins, '_', tr, create=True):
                    for raw, key in _reset_messages.items():
                        with self.subTest(code=code, message=raw):
                            if code != 'en':
                                self.assertNotEqual(tr(key), key)
                            ui = mock.Mock()
                            ns['_notify'](ui, 'gcode.CommandError: ' + raw)
                            self.assertIn(tr(key), ui._screen.show_popup_message.call_args.args[0])
                            ui._compact_message.assert_not_called()
                            self.assertEqual(lang.translate_text('!! ' + raw.replace(' ', '\n', 1)), '!! ' + tr(key))
                    self.assertEqual(lang.translate_text('part_01.gcode'), 'part_01.gcode')
