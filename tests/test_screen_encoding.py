import configparser
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'maintenance/install_screen_config.py'
MARKER = b'#~# --- Do not edit below this line. This section is auto generated --- #~#\n'
PREFS = MARKER + b'#~# [main]\n#~# language = zh_CN\n#~# confirm_estop = True\n'
MENU = b'[menu __print macros]\nenable: True\n'
BAD = (b'# comment \x88\n[preheat 60??\nextruder: 200\n'
       b'[menu __main \xec\xa4\x80\xeb\xb9?T1]\nname: \x88\n'
       b'[menu __main broken\nname: bad\n')
DEVICE = b'[main]\nlanguage: en\n[printer Local]\nmoonraker_host: localhost\n'


class EncodingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.target = folder / 'KlipperScreen.conf'
        self.backup = folder / 'backup' / self.target.name
        self.template = folder / 'template'
        self.template.write_bytes(b'[preheat PLA]\nextruder: 210\n[menu __print macros]\nenable: False\n')

    def invoke(self, *args, success=True):
        result = subprocess.run([sys.executable, '-X', 'utf8', str(SCRIPT), str(self.template),
                                 str(self.target), str(self.backup), *args], capture_output=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)

    def test_damaged_menu_rebuilt_and_original_backed_up_once(self):
        raw = BAD + MENU + PREFS
        self.target.write_bytes(raw)
        self.invoke()
        out = self.target.read_bytes()
        self.assertEqual(self.backup.read_bytes(), raw)
        parser = configparser.RawConfigParser()
        parser.read_string(out.decode())
        self.assertEqual(parser['preheat PLA']['extruder'], '210')
        self.assertTrue(parser.getboolean('menu __print macros', 'enable'))
        self.assertNotIn(b'broken', out)
        if (ROOT / 'maintenance/channel_worker.py').exists():
            self.assertTrue(out.endswith(PREFS))
        self.invoke()
        self.assertEqual(self.target.read_bytes(), out)
        self.assertEqual(self.backup.read_bytes(), raw)

    def test_early_repair_preserves_connection_language_and_valid_sections(self):
        for prefix in (b'', b'\xef\xbb\xbf'):
            with self.subTest(prefix=prefix):
                self.target.write_bytes(prefix + DEVICE + BAD + MENU + PREFS)
                self.invoke('--repair-only')
                self.assertEqual(self.target.read_bytes(), DEVICE + MENU + PREFS)

    def test_clean_crlf_and_missing_files_untouched_in_preflight(self):
        self.invoke('--repair-only')
        self.assertFalse(self.target.exists())
        raw = (DEVICE + MENU + PREFS).replace(b'\n', b'\r\n')
        self.target.write_bytes(raw)
        self.invoke('--repair-only')
        self.assertEqual(self.target.read_bytes(), raw)
        self.assertFalse(self.backup.exists())

    def test_unknown_connection_corruption_never_overwritten(self):
        raw = BAD + b'[printer Remote]\nmoonraker_host: \x88\n'
        self.target.write_bytes(raw)
        self.invoke('--repair-only', success=False)
        self.assertEqual(self.target.read_bytes(), raw)

    def test_utf16_bom_preserves_preferences(self):
        raw = (DEVICE + PREFS).decode().encode('utf-16')
        self.target.write_bytes(raw)
        self.invoke('--repair-only')
        self.assertEqual(self.target.read_bytes(), DEVICE + PREFS)
        self.assertEqual(self.backup.read_bytes(), raw)

    def test_bad_trailing_comment_does_not_reset_hidden_menu_choice(self):
        self.target.write_bytes(DEVICE + MENU + b'# damaged \x88\n' + PREFS)
        self.invoke('--repair-only')
        self.assertEqual(self.target.read_bytes(), DEVICE + MENU + PREFS)

    def test_broken_saved_language_does_not_discard_other_ui_choices(self):
        self.target.write_bytes(DEVICE + MENU + PREFS.replace(b'zh_CN', b'zh\x88'))
        self.invoke('--repair-only')
        self.assertEqual(self.target.read_bytes(),
                         DEVICE + MENU + PREFS.replace(b'#~# language = zh_CN\n', b''))

    def test_bad_saved_printer_setting_causes_no_write(self):
        original = DEVICE + PREFS + b'#~# [printer Local]\n#~# moonraker_host = \x88\n'
        self.target.write_bytes(original)
        self.invoke('--repair-only', success=False)
        self.assertEqual(self.target.read_bytes(), original)
