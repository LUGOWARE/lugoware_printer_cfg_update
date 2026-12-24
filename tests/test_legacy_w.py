import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

M = Path(__file__).resolve().parents[1] / 'maintenance'
sys.path.insert(0, str(M))
import install_toolhead_variant as installer


class LegacyW(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.marker = self.home / '.local/share/lugoware/variant.json'
        self.marker.parent.mkdir(parents=True)
        self.base = self.home / 'printer_data/config/printer_base.cfg'
        self.base.parent.mkdir(parents=True)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('LUGOWARE_PROFILE', None)

    def test_explicit_selection_and_model_guard(self):
        os.environ['LUGOWARE_PROFILE'] = 'w_legacy'
        self.assertTrue(installer.legacy_selected(self.home, 'standard', 'W'))
        for kind, model in [('standard','M'), ('standard','L'), ('toolhead','W')]:
            with self.assertRaises(ValueError):
                installer.legacy_selected(self.home, kind, model)

    def test_marker_loss_and_conflict(self):
        self.base.write_text(installer.LEGACY_TAG)
        with self.assertRaises(ValueError):
            installer.legacy_selected(self.home, 'standard', 'W')
        self.marker.write_bytes(installer.LEGACY_MARK)
        self.assertTrue(installer.legacy_selected(self.home, 'standard', 'W'))
        self.base.write_text('')
        with self.assertRaises(ValueError):
            installer.legacy_selected(self.home, 'standard', 'W')

    def test_pa2_on_install_and_reinstall(self):
        from preserve_sensor_pins import preserve
        os.environ.update(LUGOWARE_PROFILE='w_legacy', LUGOWARE_BRANCH='FLEX4_W',
                          LUGOWARE_VARIANT='standard')
        current = self.base.parent / 'printer.cfg'
        base = ('[stepper_x]\ndir_pin: PB1\n[stepper_y]\ndir_pin: !PB11\n[extruder]\nsensor_pin: PA1\n'
                'min_temp: -10\nmax_temp: 350\npid_kp = 1\npid_ki = 2\npid_kd = 3\n'
                '[adc_temperature pt1000_cal]\nresistance2: 1\nresistance3: 2\nresistance4: 3\n'
                '[tmc2209 extruder]\nrun_current: 0.7\nhold_current: 0.35\n')
        for previous in ('', '[extruder]\nsensor_pin: PA1\n', '[extruder]\nsensor_pin: PA2\n'):
            current.write_text('[mcu]\nserial: /dev/example\n' + previous)
            self.assertIn('sensor_pin: PA2', preserve(base, current))
        self.assertIn('sensor_pin: PA2', installer.legacy_electrical(base, True))
        os.environ['LUGOWARE_PROFILE'] = 'default'
        self.assertIn('sensor_pin: PA2', preserve(base, current))

    def test_legacy_nozzle_overrides(self):
        for prefix in ('', '#*# '):
            header = prefix + '[extruder]\n' + prefix + 'pid_kp = 24.053\n'
            bed = prefix + '[heater_bed]\n' + prefix + 'pid_kp = 62.067\n'
            self.assertEqual(installer.legacy_header(header + bed),
                             header.replace('24.053', '17.427') + bed)

    def test_custom_sensor_conflict(self):
        os.environ['LUGOWARE_PROFILE'] = 'w_legacy'
        custom = self.base.parent / 'printer_custom.cfg'
        custom.write_text('[include local.cfg]\n')
        for name, pin in [('extruder','PA1'),('temperature_sensor chamber','PA2')]:
            (custom.parent/'local.cfg').write_text(f'[{name}]\nsensor_pin: {pin}\n')
            with self.assertRaisesRegex(ValueError, 'printer_custom.cfg'):
                installer.legacy_selected(self.home, 'standard', 'W')

    def test_t3_and_integrity(self):
        assets = M / 'toolhead_variant'
        macros = installer.legacy_payload(assets)
        for n in ['DOCK_2','DOCK_TOOL_2','Prime_Calibrate_2','_TOOL_RETRY_DOCK_XY_T3']:
            self.assertIn('Y109 ', macros[n])

        self.assertIn('variable_retry_y: 109.0', macros['_TOOL_RETRY_DOCK_XY_T3'])
        self.assertIn('Y97 ', macros['_TOOL_RETRY_PARK_XY_T3'])
        (self.home / 'legacy_w.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):
            installer.legacy_payload(self.home)

    def test_legacy_prime_targets(self):
        import re
        macros = installer.legacy_payload(M / 'toolhead_variant')
        for i, y in enumerate((249, 179, 109, 39)):
            dock = macros['DOCK_TOOL_' + str(i)]
            retry = macros['_TOOL_RETRY_DOCK_XY_T' + str(i + 1)]
            for block in (dock, retry):
                self.assertEqual(re.findall(r'G1 Y([\d.]+) F', block)[-1], str(y))
            self.assertIn('variable_retry_y: %d.0' % y, retry)
            check = macros['Prime_Calibrate_' + str(i)]
            self.assertEqual(len(re.findall(r'G1 Y%d F\d+\s+G1 X367\.8 ' % y, check)), 2)
            self.assertNotIn('H_D', dock)
            self.assertEqual(dock.count('FAST_CANCEL_WAIT P=5000'), 1)
            self.assertIn('G1 E{12 if first_use == 1 else 7.5} F50' if i>=2 else 'G1 E7.5 F50', dock)
            self.assertIn('G1 E1 F20', dock)
            self.assertIn('G1 E-1.5 F1000', dock)
            self.assertIn('EXIT_X=367.8', dock)
            self.assertIn('variable_retry_x: 367.8', retry)
            self.assertNotRegex(retry, r'(?m)^\s*G1 .*?\bE[-.0-9]+')
            self.assertIn('Y%d F1000' % (y-12), macros['PARK_TOOL_'+str(i)])
            self.assertIn('Y%d F{' % (y-12), macros['_TOOL_RETRY_PARK_XY_T'+str(i+1)])
            self.assertIn('[normal_temp + 25, 298]|min', dock)
            self.assertEqual(dock.count(', 298]|min'), 2)
