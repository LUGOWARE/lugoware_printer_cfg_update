from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from preserve_sensor_pins import preserve, preserve_motor_currents


class DriverUpdateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = Path(folder.name) / 'printer.cfg'

    def test_full_settings_and_implicit_defaults(self):
        original = ('[tmc5160 stepper_x]\ncs_pin: PA3\nspi_software_miso_pin: PB1\n'
                    'run_current: 1.9\nsense_resistor: 0.051\ndriver_TBL: 1\n'
                    '[tmc5160 stepper_y]\ndriver_PWM_AUTOGRAD: False\nrun_current: 1.4\n'
                    '[tmc2209 stepper_z]\nuart_pin: PB3\nstealthchop_threshold: 0\nrun_current: 1.1\n'
                    '[tmc2209 extruder]\ninterpolate: False\nrun_current: 0.5\nhold_current: 0.2\n')
        self.cfg.write_text(original)
        template = ('[tmc5160 stepper_x]\nstealthchop_threshold: 99999\ncs_pin: PA0\n'
                    '[tmc5160 stepper_y]\nrun_current: 2\nhold_current: 1\n'
                    '[tmc2209 stepper_z]\nuart_pin: PB1\n'
                    '[tmc2209 extruder]\ninterpolate: True\n')
        other = '[printer]\nmax_velocity: 300\n'
        for update in (preserve, preserve_motor_currents):
            result = update(template + other, self.cfg)
            self.assertEqual(result, original + other)
            self.assertEqual(update(result, self.cfg), result)

    def test_nested_last_override(self):
        self.cfg.write_text('[include cfg/*.cfg]\n#*# driver_SGT: 4\n')
        d = self.cfg.parent / 'cfg'
        d.mkdir()
        (d / '1.cfg').write_text('[tmc2209 stepper_x]\nrun_current: 1.3\ndriver_SGT: 3\n')
        (d / '2.cfg').write_text('[tmc2209 stepper_x]\nDRIVER_sgt = 0 # last\n')
        self.assertEqual(preserve('[tmc2209 stepper_x]\r\nhold_current: 1\r\n', self.cfg),
                         '[tmc2209 stepper_x]\r\nrun_current: 1.3\r\nDRIVER_sgt = 0 # last\r\n')

    def test_incompatible_profiles(self):
        header = '[tmc5160 stepper_x]\n'
        self.cfg.write_text(header + 'run_current: 1.2\n')
        for template in ('[printer]\n', '[tmc2209 stepper_x]\n',
                         header + '[tmc2209 stepper_x]\n', header * 2):
            with self.assertRaises(ValueError):
                preserve(template, self.cfg)

    def test_new_install_and_secondary_motor(self):
        template = '[tmc2209 extruder]\nrun_current: 0.8\n'
        self.cfg.write_text('[printer]\n')
        self.assertEqual(preserve(template, self.cfg), template)
        self.cfg.write_text('[tmc2209 stepper_z1]\nrun_current: 1\nuart_pin: PA1\n')
        result = preserve(template + '[tmc2209 stepper_z1]\nuart_pin: PA2\n', self.cfg)
        self.assertEqual(result, template + '[tmc2209 stepper_z1]\nuart_pin: PA2\nrun_current: 1\n')
