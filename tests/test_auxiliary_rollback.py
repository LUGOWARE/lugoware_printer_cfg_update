import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'maintenance'))
from install_printer_header import install, merge, SAVED
from install_toolhead_variant import commit, restore, capture
from preserve_sensor_pins import sensor_pins


class RollbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = self.home / 'printer_data/config'
        self.cfg.mkdir(parents=True)
        for name in ['mainsail', 'timelapse', 'printer_custom', 'printer_base']:
            (self.cfg / (name + '.cfg')).write_bytes(b'')
        self.marker = self.home / '.local/share/lugoware/variant.json'
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text('{"variant":"toolhead"}')
        self.header = self.cfg / 'printer.cfg'
        self.template = ROOT / 'templates/printer_header.cfg'
        self.old = '[mcu]\nserial: /dev/real\n' + SAVED + '\n#*# [probe]\n#*# z_offset = 1.25\n'
        self.header.write_bytes(self.old.encode())
        self.aux = self.cfg / 'toolhead_auxiliary.cfg'
        self.pin = '[toolhead_auxiliary]\nsensor_pin: custom:PA2 # retained\n[heater_generic Toolhead]\nheater_pin: PB7\n'
        self.aux.write_bytes(self.pin.encode())
        env = patch.dict(os.environ, LUGOWARE_SYSTEM_ONLY='1', LUGOWARE_VARIANT='')
        env.start()
        self.addCleanup(env.stop)

    def refresh(self):
        install(self.template, self.header, self.home / 'old.cfg')

    def check(self):
        text = self.header.read_text()
        self.assertEqual(text.count('[include toolhead_auxiliary.cfg]'), 1)
        self.assertEqual(sensor_pins(self.header)['toolhead_auxiliary'], 'custom:PA2')
        self.assertIn('serial: /dev/real', text)
        self.assertIn('#*# z_offset = 1.25', text)

    def test_system_interruption_and_activation_rollback(self):
        self.assertIn('export LUGOWARE_SYSTEM_ONLY=1', (ROOT/'install.sh').read_text(encoding='utf-8'))
        for profile in ('toolhead_single', 'toolhead'):
            self.marker.write_text(json.dumps({'variant': profile}))
            for old_include in ('', '[include toolhead_auxiliary.cfg]\n'):
                with self.subTest(profile=profile, old_include=old_include):
                    self.header.write_bytes((old_include + self.old).encode())
                    self.refresh()
                    self.check()
                    before = self.header.read_bytes()
                    self.refresh()
                    self.assertEqual(self.header.read_bytes(), before)
                    backup = self.home / (profile + str(len(old_include)))
                    commit({self.header: before.replace(b'[mcu]', b'[fast_cancel]\n[mcu]'),
                            self.aux: self.aux.read_bytes() + b'# updated\n'}, backup)
                    self.check()
                    restore(backup)
                    self.check()
                    self.assertEqual(self.header.read_bytes(), before)
                    self.assertEqual(self.aux.read_bytes(), self.pin.encode())

    def test_standard_ignores_unused_auxiliary_file(self):
        self.marker.write_text('{"variant":"standard"}')
        self.refresh()
        self.assertNotIn('toolhead_auxiliary', self.header.read_text())
        self.assertEqual(self.aux.read_bytes(), self.pin.encode())

    def test_bad_pin_or_file_does_not_replace_header(self):
        for option in ('', 'sensor_pin: # empty', '# sensor_pin: PA2', 'sensor_pin: PA2\nsensor_pin: PA3'):
            self.aux.write_text('[toolhead_auxiliary]\n'+option+'\n[extruder]\nsensor_pin: PA1\n')
            with self.assertRaises(ValueError):
                self.refresh()
        self.aux.unlink()
        with self.assertRaises(FileNotFoundError):
            self.refresh()
        self.assertEqual(self.header.read_bytes(), self.old.encode())

    def test_marker_loss_does_not_silently_convert_to_standard(self):
        self.marker.unlink()
        old = b'[include toolhead_auxiliary.cfg]\n' + self.old.encode()
        self.header.write_bytes(old)
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(self.header.read_bytes(), old)

    def test_legacy_inline(self):
        self.header.write_bytes((self.pin + self.old).encode())
        capture(self.home, self.home / 'capture')
        self.refresh()
        self.check()

    def test_replace_error(self):
        with patch('install_printer_header.os.replace', side_effect=OSError('write failed')):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(self.header.read_bytes(), self.old.encode())
        self.assertFalse(list(self.cfg.glob('.printer-*')))

    def test_config_only_rollback_and_backup(self):
        from install_toolhead_variant import repair_rollback_source
        (self.cfg / 'printer_base.cfg').write_bytes(b'[temperature_toolhead_sensor toolhead_sensor]\n')
        self.header.write_bytes(b'[include printer_base.cfg]\n' + self.old.encode())
        original = self.header.read_bytes()
        repair_rollback_source(self.home, 'standard', self.home/'standard')
        self.assertEqual(original, self.header.read_bytes())
        repair_rollback_source(self.home, 'toolhead', self.home/'original')
        self.assertEqual((self.home/'original/0').read_bytes(), original)
        self.check()
        repair_rollback_source(self.home, 'toolhead', self.home/'again')
        self.assertFalse((self.home/'again').exists())
        commit({self.header: self.header.read_bytes()+b'\n# new\n'}, self.home/'worker')
        restore(self.home/'worker')
        self.check()

    def test_explicit_reinstall_vs_fresh(self):
        with patch.dict(os.environ, LUGOWARE_SYSTEM_ONLY='0', LUGOWARE_VARIANT='toolhead'):
            self.refresh()
            self.check()
            self.marker.unlink()
            self.header.write_bytes(self.old.encode())
            self.aux.unlink()
            self.refresh()
            self.assertNotIn('toolhead_auxiliary', self.header.read_text())

    def test_config_indirect_include(self):
        from install_toolhead_variant import repair_rollback_source
        (self.cfg / 'printer_base.cfg').write_bytes(b'[temperature_toolhead_sensor toolhead_sensor]\n')
        self.header.write_bytes(b'[include toolhead_*.cfg]\n' + self.old.encode())
        original = self.header.read_bytes()
        repair_rollback_source(self.home, 'toolhead_single', self.home/'original')
        self.assertEqual(original, self.header.read_bytes())
