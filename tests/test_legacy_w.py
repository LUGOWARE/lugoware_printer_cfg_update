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

    def test_t3_and_integrity(self):
        assets = M / 'toolhead_variant'
        macros = installer.legacy_payload(assets)
        for n in ['DOCK_2','DOCK_TOOL_2','Prime_Calibrate_2','_TOOL_RETRY_DOCK_XY_T3']:
            self.assertIn('Y108.5 ', macros[n])
            self.assertNotIn('Y107', macros[n])
        self.assertIn('variable_retry_y: 108.5', macros['_TOOL_RETRY_DOCK_XY_T3'])
        self.assertIn('Y107 ', macros['_TOOL_RETRY_PARK_XY_T3'])
        (self.home / 'legacy_w.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):
            installer.legacy_payload(self.home)
