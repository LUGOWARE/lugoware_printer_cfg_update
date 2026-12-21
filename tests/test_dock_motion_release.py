import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

M = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(M))
import install_xy as xy
import install_toolhead_variant as variant


class DockRelease(unittest.TestCase):
    def test_rack_clearance_all_slots_and_retry(self):
        data = json.loads((M/'toolhead_variant/dock_retry_paths.json').read_bytes())
        for slot, y in enumerate((247, 177, 107, 37)):
            for x in (367.5, 263.5):
                source = (f'[gcode_macro PARK_{slot}]\ngcode:\n    G1 X{x} Y{y+1}.5 F10000\n'
                          f'[gcode_macro DOCK_TOOL_{slot}]\ngcode:\n    G1 Y{y+1}.5 F6000\n'
                          f'    G1 Y{y+1}.7 F1000\n    G1 X{x} Y{y+1}.7 F6000\n')
                for aux in (True, False):
                    out = variant.dock_motion_update(source, aux)
                    self.assertIn(f'G1 X{x} Y{y} F10000', out)
                    self.assertIn(f'G1 Y{y} F6000', out)
                    self.assertIn(f'G1 Y{y}.5 F1000', out)
                    self.assertIn(f'G1 X{x} Y{y+1}.7 F6000', out)
                    self.assertEqual(out, variant.dock_motion_update(out, aux))
            routes = data['paths'][slot]
            self.assertIn(f'G1 Y{y} F2400', routes['park'])
            self.assertIn(f'G1 Y{y}.5 F1000', routes['dock'])
            self.assertEqual(routes['dock'][-2], f'G1 Y{y} F2400')

    def test_strokes_preserve_approach_and_non_tool_speeds(self):
        for slot, bottom in enumerate((236,166,96,26)):
            source = ('[gcode_macro CHANGE_TOOL]\ngcode:\n    M220 S50\n    M220 S{(sf * 100)|round(1)}\n'
                      '[gcode_macro PREPARE_ACTION]\ngcode:\n    M220 S100\n'
                      f'[gcode_macro DOCK_TOOL_{slot}]\ngcode:\n    G1 X334 F45000\n'
                      f'    G1 Y{bottom+2} F3000\n' +
                      f'    G1 Y{bottom+6} F6000\n    G1 Y{bottom+2} F2000\n'*8 +
                      f'[gcode_macro PARK_{slot}]\ngcode:\n    G1 Y{bottom+2} F3000\n'
                      f'[gcode_macro Prime_Calibrate_{slot}]\ngcode:\n    G1 X334 F45000\n    G1 Y{bottom+2} F6000\n'
                      '[gcode_macro OTHER]\ngcode:\n    G1 X50 F45000\n')
            result = variant.dock_motion_update(source,True)
            self.assertEqual(result,variant.dock_motion_update(result,True))
            standard = variant.dock_motion_update(result,False)
            self.assertEqual(standard.count(f'G1 Y{bottom+2} F2000'),8)
            self.assertNotIn(f'G1 Y{bottom} F',standard)
            self.assertIn('M220 S80\n    M220 S{(sf * 100)', result)
            self.assertIn("80 if action in ['DOCK', 'PARK'] or (action == 'PRIME' and not sensed) else 100", result)
            self.assertIn('G1 X334 F30000',result)
            self.assertIn(f'G1 Y{bottom} F2000',variant.section(result,f'gcode_macro Prime_Calibrate_{slot}')[0])
            self.assertIn(f'G1 Y{bottom+2} F6000',variant.section(standard,f'gcode_macro Prime_Calibrate_{slot}')[0])
            self.assertIn('G1 X50 F45000',result)
            self.assertIn(f'G1 Y{bottom+2} F3000',result)
            self.assertEqual(result.count(f'G1 Y{bottom} F2000'),9)
            self.assertIn(f'G1 Y{bottom} F3000',result)

    def test_calibration_parks_at_final_commanded_y(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = Path(tmp)
            cfg = h/'printer_data/config'
            cfg.mkdir(parents=True)
            (cfg/'printer.cfg').write_text('[include printer_base.cfg]\n')
            (cfg/'printer_base.cfg').write_text(''.join(
                f'[tmc5160 stepper_{a}]\ncs_pin: {pin}\nrun_current: 2.5\nsense_resistor: 0.033\n'
                for a,pin in zip('xy',('PA6','PB2'))))
            changes = {}
            xy.integrate(h,changes,'W',False)
            d = h/'flex_xy151'
            d.mkdir()
            for p,data in changes.items():
                if p.parent == d:
                    p.write_bytes(data)
            with patch.dict(sys.modules), patch.object(sys,'path',[str(d)]+sys.path):
                import xy151 as x
                for i,y in enumerate((236,166,96,26)):
                    x.policy.AUXILIARY = True
                    dev = MagicMock()
                    with patch.object(x,'guard_ready'), patch.object(x,'permit'), patch.object(x,'cancel'), \
                         patch.object(x.time,'sleep'), patch.object(x,'route',return_value=247.0-70*i):
                        x.park(dev,x.TOOLS[i])
                    self.assertEqual([call.args[1] for call in dev.at.call_args_list][1:-1],[(x.policy.PARK,y)]*4)

    def test_company_inventory_and_first_current_only(self):
        for existing in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp).resolve()
                backup = home/'backup'
                directory = backup/'profile-original'
                directory.mkdir(parents=True)
                manifest = directory/'files.json'
                manifest.write_text('[]')
                marker = home/xy.MARK
                marker.parent.mkdir(parents=True)
                if existing:
                    marker.write_bytes(b'1\n')
                xy.company_snapshot(home,backup)
                listed = dict(json.loads(manifest.read_bytes()))
                self.assertEqual(listed[xy.MARK],existing)
                self.assertIn('flex_xy151/route_pins.py',listed)
                self.assertIn('klipper/klippy/extras/flex_xy_guard.py',listed)
                self.assertNotIn('flex_xy151/xy_motor_calibration_shared.json',listed)
                marker.write_bytes(b'1\n')
                base = home/'printer_data/config/printer_base.cfg'
                base.parent.mkdir(parents=True)
                base.write_text(''.join(
                    f'[tmc5160 stepper_{a}]\ncs_pin: {pin}\nrun_current: 1.5\nhold_current: 0.75\nsense_resistor: 0.033\n'
                    for a,pin in zip('xy',('PA6','PB2'))))
                xy.company_currents(home,backup)
                self.assertEqual(base.read_text().count('hold_current: '+('0.75' if existing else '1.5')),2)
