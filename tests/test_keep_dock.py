import json
from pathlib import Path
import sys
import unittest

DIR = Path(__file__).resolve().parents[1] / 'maintenance'
sys.path.insert(0, str(DIR))
import install_toolhead_variant as v


class TestLocalDock(unittest.TestCase):
    def examples(self):
        db = json.loads((DIR/'toolhead_variant/dock_retry_paths.json').read_bytes())['installed_stock']
        self.assertEqual(len(db['profiles']), 7)
        for key, refs in db['profiles'].items():
            version = 3 if key.endswith('toolhead') else 2
            head = f'# FLEX4_{key[0]}_V{version}.6.3\n'
            if key == 'Wlegacy':
                head += '# LUGOWARE_W_LEGACY\n'
            for name, code in refs.items():
                self.assertEqual(code, v.dock_digest(db['blocks'][code]))
            yield key, head + ''.join(db['blocks'][code] for code in refs.values())

    def test_clean_and_repeat(self):
        for key, stock in self.examples():
            self.assertFalse(v.LocalDock(stock, key).edits)
            updated = stock.replace('gcode:', 'gcode:\n    # custom feed', 1)
            saved = v.LocalDock(updated, key)
            self.assertEqual(saved.merge(stock), updated)
            self.assertEqual(saved.merge(saved.merge(stock)), updated)
            self.assertEqual(saved.prepare(updated), stock)

    def test_other_profile(self):
        for key, stock in self.examples():
            updated = stock.replace('gcode:', 'gcode:\n    # custom', 1)
            for other, text in self.examples():
                if key != other:
                    self.assertFalse(v.LocalDock(updated, other).edits)
                    self.assertEqual(v.LocalDock(updated, key).merge(text), text)

    def test_protection_and_unrelated_sections(self):
        for key, stock in self.examples():
            updated = stock.replace('FAST_CANCEL_PHASE', 'REMOVED', 1)
            self.assertNotEqual(stock, updated)
            self.assertEqual(v.LocalDock(updated, key).merge(stock), stock)
            self.assertFalse(v.LocalDock(stock + '[extruder]\nmin_temp: 0\n', key).edits)

    def test_custom_speed_and_coordinates(self):
        import re
        for key, stock in self.examples():
            for name in ('DOCK_TOOL_0', 'PARK_TOOL_3','_TOOL_RETRY_DOCK_XY_T2'):
                part = next(m[0] for m in v.DOCK_BLOCK.finditer(stock) if m[1] == name)
                edit = re.sub(r'(?m)^([ \t]*G1 .*?)([XY])[-.\d]+', r'\g<1>\g<2>111.25', part, count=1)
                self.assertNotEqual(part, edit)
                full = stock.replace(part, edit)
                self.assertEqual(v.LocalDock(full, key).merge(stock), full)
