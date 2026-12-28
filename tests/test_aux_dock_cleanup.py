import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'maintenance'
sys.path.insert(0, str(ROOT))
import install_toolhead_variant as v


class AuxiliaryDockCleanup(unittest.TestCase):
    def test_profiles_and_partial_upgrades(self):
        db = json.loads((ROOT/'toolhead_variant/dock_retry_paths.json').read_bytes())['installed_stock']
        for key, table in db['profiles'].items():
            source = ''.join(db['blocks'][h] for h in table.values())
            for i in range(4):
                block = v.section(source, 'gcode_macro DOCK_TOOL_%d' % i)[0]
                if not key.endswith('toolhead'):
                    self.assertEqual(block, v.clean_aux_dock(block))
                    continue
                expected = block.replace(v._DOCK_SET_COMMENT, '').replace(v._DOCK_WAIT_COMMENT, '')
                self.assertEqual(len(block.splitlines()) - len(expected.splitlines()), 2)
                for old in (block, block.replace(v._DOCK_SET_COMMENT, ''),
                            block.replace(v._DOCK_WAIT_COMMENT, ''), expected):
                    self.assertEqual(expected, v.clean_aux_dock(old))
                    self.assertEqual(block, v.restore_dock_anchors(old, i))

    def test_custom_coordinates_survive(self):
        db = json.loads((ROOT/'toolhead_variant/dock_retry_paths.json').read_bytes())['installed_stock']
        stock = '# FLEX4_W_V3.6.3\n'+''.join(db['blocks'][h] for h in db['profiles']['Wtoolhead'].values())
        old = v.section(stock, 'gcode_macro DOCK_TOOL_0')[0]
        edited = old.replace('G1 X334 Y241 F30000', 'G1 X333.9 Y241 F30000')
        self.assertNotEqual(old, edited)
        local = v.LocalDock(stock.replace(old, edited), 'Wtoolhead')
        merged = local.merge(stock.replace(old, v.clean_aux_dock(old)))
        self.assertEqual(v.section(merged, 'gcode_macro DOCK_TOOL_0')[0], v.clean_aux_dock(edited))
