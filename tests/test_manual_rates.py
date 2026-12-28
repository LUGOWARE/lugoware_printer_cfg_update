import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'maintenance'
sys.path.insert(0, str(ROOT))
import install_toolhead_variant as v


class ManualRates(unittest.TestCase):
    def test_stock_profiles_only_change_manual_rates(self):
        db = json.loads((ROOT / 'toolhead_variant/dock_retry_paths.json').read_bytes())['installed_stock']
        for key, table in db['profiles'].items():
            source = ''.join(db['blocks'][code] for code in table.values())
            changed = v.manual_feeds(source)
            self.assertEqual(changed, v.manual_feeds(changed))
            x, entry = (320, 334) if key.startswith('W') else (220, 230)
            self.assertEqual(changed, source.replace(f'G1 X{x} F5000\n', f'G1 X{x} F15000\n')
                             .replace('G1 X334 Y101 F40000', 'G1 X334 Y101 F30000'), key)
            for slot in range(4):
                self.assertIn(f'G1 X{x} F15000', v.section(changed, f'gcode_macro DOCK_{slot}')[0])
                self.assertIn(f'G1 X{entry} Y{241-70*slot} F30000',
                              v.section(changed, f'gcode_macro Prime_Calibrate_{slot}')[0])

    def test_manual_exit_does_not_accelerate_service(self):
        for x, center in [(320, 165), (220, 115)]:
            for slot in (1, 2):
                text = (f'[gcode_macro DOCK_{slot-1}]\ngcode:\n    G1 X10 F3000\n'
                        f'    G1 X{x} F5000\n    G1 X{center} Y115 F30000\n')
                changed = v.manual_feeds(text)
                self.assertIn('F15000', changed)
                self.assertEqual(v.preparation_feeds(changed, 'dock', slot, ['G1 X10 F3000'])[1], 5000)
                custom = text.replace('F5000', 'F7000')
                self.assertEqual(custom, v.manual_feeds(custom))
