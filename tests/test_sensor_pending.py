import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'maintenance'))
import sensor_pending as sp
import install_screen_config as screen

class PendingTests(unittest.TestCase):
    def test_only_sensor_faults(self):
        for state, reason in [('shutdown', "MCU 'mcu' shutdown: ADC out of range"),
                              ('error', "Unknown temperature sensor 'pt1000_cal'"),
                              ('error', "Option 'sensor_pin' in section 'extruder' must be specified"),
                              ('error', "Pin 'PA2' is not a valid pin name on mcu 'mcu'")]:
            info = dict(state=state, state_message=reason)
            self.assertEqual(bool(sp.reason(info)), not reason.startswith('Pin '))
        for state in ('ready','startup','error','shutdown'):
            for message in ('Heater extruder not heating at expected rate', 'Timer too close',
                            'MCU shutdown: ADC out of range\nheater safety stop',
                            'Unable to connect', 'MCU Protocol error', 'pin PA2 used multiple times in config'):
                self.assertFalse(sp.reason(dict(state=state, state_message=message)))

    def test_pending_is_distinct_and_clears_after_verified_run(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder)/'sensor-pending.json'
            info = dict(state='shutdown', state_message="MCU 'mcu' shutdown: ADC out of range")
            self.assertFalse(sp.finish(info, marker, False))
            self.assertFalse(json.loads(marker.read_text())['ready'])
            with self.assertRaises(RuntimeError):
                sp.finish({'state':'ready'}, marker, True)
            self.assertTrue(marker.exists())
            self.assertTrue(sp.finish({'state':'ready'}, marker, False))
            self.assertFalse(marker.exists())

    def test_no_ambiguous_flash_or_wrong_chip(self):
        info = dict(state='error', state_message="Unknown temperature sensor 'bad'")
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', LUGOWARE_SENSOR_RUN=tmp):
            def query(**mcu):
                return lambda path: dict(status=dict(mcu=mcu))
            with self.assertRaises(ValueError):
                sp.defer_runtime(info, query(mcu_constants=dict(MCU='other')), 'target', 'v')
            with self.assertRaises(ValueError):
                sp.defer_runtime(info, query(mcu_version='old'), 'target', 'v')
            self.assertTrue(sp.defer_runtime(info, query(), 'target', 'v'))
            (Path(tmp)/'require-live-mcu').touch()
            self.assertFalse(sp.defer_runtime(info, query(), 'target', 'v'))

    def test_early_repair_replaces_only_damaged_managed_block(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'KlipperScreen.conf'
            template = Path(folder)/'clean'
            backup = Path(folder)/'backup'
            template.write_bytes(b'[preheat PLA]\nextruder: 210\n[preheat ABS]\nextruder: 240\n')
            original = b'[main]\nlanguage: en\n[preheat PLA]\nname: \x81\n'
            path.write_bytes(original)
            screen.install(template, path, backup, repair_only=True)
            self.assertEqual(backup.read_bytes(), original)
            self.assertIn(b'extruder: 210', path.read_bytes())
            self.assertNotIn(b'ABS', path.read_bytes())

    def test_sensor_pin_must_match_active_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, 'home', return_value=Path(tmp)):
            p = Path(tmp)/'printer_data/config/printer.cfg'
            p.parent.mkdir(parents=True)
            p.write_bytes(b'[extruder]\nsensor_pin: PA2\nheater_pin: PA3\n')
            for pin in ('PA2', 'PA3'):
                info = dict(state='error', config_file=str(p),
                            state_message="Pin '%s' is not a valid pin name on mcu 'mcu'" % pin)
                self.assertEqual(bool(sp.reason(info)), pin == 'PA2')

    def test_language_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'KlipperScreen.conf'
            path.write_bytes(b'[main]\nlanguage: \x81\ntheme: dark\n[printer A]\nmoonraker_host: local\n')
            clean, changed = screen.read_existing(path)
            self.assertTrue(changed)
            self.assertNotIn('language:', clean)
            self.assertIn('theme: dark', clean)
            self.assertIn('moonraker_host: local', clean)
            path.write_bytes(b'[printer A]\nlanguage: \x81\n')
            with self.assertRaises(ValueError):
                screen.read_existing(path)
