import ast
import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'maintenance'))
import install_design3 as design
import install_print_features as features
import install_recovery_factory as recovery
import install_tool_temperature as temperature
import install_print_controls as controls
import final_print_ui
import install_filament_details as filament
import home_lighting


class UpdateCompatibility(unittest.TestCase):
    def source(self, relative):
        return (ROOT/'maintenance/design3'/relative).read_text(encoding='utf-8')

    def test_existing_phase1_panels_and_repeat_install(self):
        for name, relative in [('job_status.py','panels/job_status.py'),
                               ('gcodes.py','panels/gcodes.py'),
                               ('screen_panel.py','ks_includes/screen_panel.py')]:
            original=self.source(relative)
            result=features.patch_ui(original,name)
            self.assertEqual(original,result)
            self.assertEqual(result,features.patch_ui(result,name))
            if name!='screen_panel.py':
                result=recovery.patch_ui(result,name,ROOT/'maintenance/recovery')
                self.assertEqual(result,original)

    def test_earlier_migrations_preserve_design_and_actions(self):
        original=self.source('panels/job_status.py')
        for fn in (temperature.job_patch,controls.panel_patch,final_print_ui.job_status):
            self.assertEqual(fn(original),original)
        for relative,fn in [('panels/gcodes.py',filament.patch),('panels/main_menu.py',home_lighting.home_panel)]:
            original=self.source(relative)
            self.assertEqual(fn(fn(original)),original)

    def test_unknown_source_still_rejected(self):
        self.assertIsNone(design.existing_ui('class Panel: pass','panels/job_status.py'))
        with self.assertRaises(ValueError):features.patch_ui('class Panel: pass','job_status.py')

    def test_payload_hash_checked(self):
        with patch.object(design.hashlib,'sha256') as digest:
            digest.return_value.hexdigest.return_value='invalid'
            with self.assertRaisesRegex(ValueError,'integrity'):
                design.existing_ui(self.source('panels/job_status.py'),'panels/job_status.py')

    def test_both_auxiliary_headers_keep_font_and_equal_insets(self):
        tree=ast.parse(self.source('ks_includes/design3_native.py'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='configure_header')
        gtk=SimpleNamespace(Align=SimpleNamespace(FILL=1,CENTER=2),PackType=SimpleNamespace(START=0,END=1),Label=type(MagicMock()))
        namespace={'Gtk':gtk,'Pango':SimpleNamespace(EllipsizeMode=SimpleNamespace(NONE=0))}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'header','exec'),namespace)
        for profile in ('standard','toolhead','toolhead_single'):
            panel=SimpleNamespace(_printer=MagicMock(),titlebar=MagicMock(),titlelbl=MagicMock(),_d3_header_boot_aux=False,
                                  control={k:MagicMock() for k in ('item_box','time_box','time')},
                                  titlebar_labels={'heater_generic Toolhead':MagicMock()})
            panel._printer.get_config_section.return_value={} if profile=='standard' else {'heater_pin':'PB7' if profile=='toolhead' else 'PA7'}
            panel._printer.get_stat.return_value=300
            namespace['configure_header'](panel)
            if profile=='standard':
                panel.titlebar.set_homogeneous.assert_not_called()
            else:
                panel.control['item_box'].set_size_request.assert_called_with(-1,-1)
                panel.titlebar.set_margin_start.assert_called_with(10)
                panel.titlebar.set_margin_end.assert_called_with(10)
                panel.titlebar_labels['heater_generic Toolhead'].set_text.assert_called_with('300°')
                panel._printer.get_stat.return_value=None
                namespace['configure_header'](panel)
                panel.titlebar_labels['heater_generic Toolhead'].set_text.assert_called_with('—')
                panel.titlelbl.set_attributes.assert_not_called()
                panel._d3_header_widths=(131,50)
                panel.control['item_box'].get_children.return_value=[]
                panel._printer.get_config_section.return_value={}
                namespace['configure_header'](panel)
                panel.control['item_box'].set_size_request.assert_called_with(131,-1)
                panel.control['time_box'].set_size_request.assert_called_with(50,-1)


if __name__=='__main__':unittest.main()
