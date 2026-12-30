"""Exercise the explicit M5P SSH first-install boundary without a printer."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'maintenance'))
import install_xy as xy
import install_printer_header as header
import preserve_sensor_pins as pins

OLD = """[include mainsail.cfg]
[mcu]
serial: /dev/board
[mcu CB2]
serial: /tmp/klipper_host_mcu
[virtual_sdcard]
path: ~/jobs
[printer]
[stepper_x]
[stepper_y]
[stepper_z]
[extruder]
sensor_pin: PA1
[tmc5160 stepper_y]
cs_pin: PB10
sense_resistor: 0.075
run_current: 1.2
[probe]
z_offset: 1.1
""" + header.SAVED + "\n#*# [probe]\n#*# z_offset = 1.33\n"


class FreshM5P(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = self.home/'printer_data/config'
        self.run = self.home/'lugoware_backups/test'
        self.run.mkdir(parents=True)
        self.cfg.mkdir(parents=True)
        self.path = self.cfg/'printer.cfg'
        self.path.write_bytes(OLD.encode())
        (self.cfg/'mainsail.cfg').touch()
        env = patch.dict(os.environ, BACKUP_DIR=str(self.run),
                         LUGOWARE_SENSOR_RUN=str(self.run), LUGOWARE_BRANCH='FLEX4_W',
                         LUGOWARE_VARIANT='toolhead', LUGOWARE_SYSTEM_ONLY='0',
                         LUGOWARE_COMPANY_BACKUP='')
        env.start()
        self.addCleanup(env.stop)

    def test_clean_inputs(self):
        xy.preflight(self.home)
        self.assertEqual(self.path.read_bytes(), OLD.encode())
        source = header.first_install_source(self.path)
        stock = '[extruder]\nsensor_pin: PA2\n[tmc5160 stepper_y]\ncs_pin: PB2\n'
        self.assertEqual(pins.preserve(stock, source), stock)
        template = Path(header.__file__).resolve().parents[1]/'templates/printer_header.cfg'
        header.install(template, self.path, self.run/'before.cfg')
        new = self.path.read_text()
        self.assertEqual((self.run/'before.cfg').read_bytes(), OLD.encode())
        for key in ('/dev/board', '/tmp/klipper_host_mcu', '~/jobs', 'z_offset = 0.000'):
            self.assertIn(key, new)
        for key in ('PA1', 'PB10', '1.33', 'stepper_y'):
            self.assertNotIn(key, new)

    def test_managed_or_partial(self):
        for rel in ['printer_data/config/'+n for n in ('printer_base.cfg', 'printer_custom.cfg',
                    'tool_position.cfg', 'tool_motion_Wtoolhead.cfg', 'toolhead_auxiliary.cfg')] + [
                    '.local/share/lugoware/variant.json', '.local/share/lugoware/motion_Wtoolhead.json',
                    'flex_xy151/xy_motor_calibration_shared.json', xy.MARK]:
            p = self.home/rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
            self.assertEqual(header.first_install_source(self.path, stage=True), self.path)
            p.unlink()
            if p.parent.name == 'flex_xy151':
                p.parent.rmdir()

    def test_update_does_not_adopt(self):
        for key, value in [('LUGOWARE_SYSTEM_ONLY', '1'), ('LUGOWARE_COMPANY_BACKUP', 'snapshot'),
                           ('LUGOWARE_BRANCH', ''), ('LUGOWARE_VARIANT', ''), ('LUGOWARE_SENSOR_RUN', '')]:
            with patch.dict(os.environ, {key: value}), self.assertRaisesRegex(ValueError, 'Review XY'):
                xy.preflight(self.home)

    def test_still_checks_retained_includes(self):
        (self.cfg/'mainsail.cfg').write_text('[tmc5160 stepper_x]\n')
        with self.assertRaisesRegex(ValueError, 'Review XY'):
            xy.preflight(self.home)

    def test_still_checks_recovery(self):
        (self.home/'flex_xy151').mkdir()
        (self.home/'flex_xy151/restore_required.json').touch()
        with self.assertRaisesRegex(ValueError, 'restoration required'):
            xy.preflight(self.home)

    def test_no_mcu(self):
        self.path.write_text(OLD.replace('serial: /dev/board', ''))
        with self.assertRaisesRegex(ValueError, 'MCU connection'):
            xy.preflight(self.home)

    def test_changed_during_install(self):
        xy.preflight(self.home)
        self.path.write_text(OLD + '# edit\n')
        with self.assertRaisesRegex(ValueError, 'Review XY'):
            header.first_install_source(self.path)
