import re
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from patch_print_controls import end_print_autosave, macros, save_config_patch
from install_print_controls import config_patch, panel_patch, screen_patch, MHZ_PATTERN


class Tests(unittest.TestCase):
    def test_save_config_restarts_only_after_successful_write(self):
        from types import SimpleNamespace
        source = """class AutoSave:
    def cmd_SAVE_CONFIG(self, gcmd):
        if not self.pending:
            return
        os.rename(temp_name, cfgname)
        gcode = self.printer.get_gcode()
        gcode.request_restart('restart')
"""
        patched = save_config_patch(source)
        self.assertEqual(save_config_patch(patched), patched)
        with self.assertRaises(ValueError):
            save_config_patch(source.replace('os.rename(temp_name, cfgname)', 'pass'))
        events = []
        def write(*args):
            events.append('write')
            if fail:
                raise OSError('save failed')
        namespace = {'os': SimpleNamespace(rename=write), 'temp_name': 'tmp', 'cfgname': 'cfg'}
        exec(patched, namespace)
        autosave = namespace['AutoSave']()
        autosave.printer = SimpleNamespace(
            get_gcode=lambda: SimpleNamespace(request_restart=events.append),
            is_shutdown=lambda: shutdown)
        for flag, pending, shutdown, fail, expected in (
                (0, True, False, False, ['write', 'restart']),
                (1, True, False, False, ['write', 'firmware_restart']),
                (1, False, False, False, []),
                (1, True, True, False, ['write']),
                (1, True, False, True, ['write'])):
            with self.subTest(flag=flag, pending=pending, shutdown=shutdown, fail=fail):
                autosave.pending = pending
                events.clear()
                gcmd = SimpleNamespace(get_int=lambda *args, **kwargs: flag)
                if fail:
                    with self.assertRaises(OSError):
                        autosave.cmd_SAVE_CONFIG(gcmd)
                else:
                    autosave.cmd_SAVE_CONFIG(gcmd)
                self.assertEqual(events, expected)

    def test_end_print_autosave_leaves_manual_save_alone(self):
        source = ('[gcode_macro END_PRINT]\ngcode:\n  Z_OFFSET_APPLY_PROBE\n  SAVE_CONFIG\n'
                  '[gcode_macro MANUAL_SAVE]\ngcode:\n  Z_OFFSET_APPLY_PROBE\n  SAVE_CONFIG\n')
        result = end_print_autosave(source)
        self.assertIn('  SCREEN_MESH_SAVE_OFFSET\n  {% else %}\n  Z_OFFSET_APPLY_PROBE\n  SAVE_CONFIG LUGO_FIRMWARE_RESTART=1\n  {% endif %}\n[gcode_macro MANUAL_SAVE]', result)
        self.assertTrue(result.endswith('  SAVE_CONFIG\n'))
        self.assertEqual(end_print_autosave(result), result)

    def test_final_macros_are_preserved_and_legacy_is_rejected(self):
        source = ''.join('[gcode_macro '+name+']\ngcode:\n    G1 X334\n' for name in
                         ['CANCEL_PRINT','_FAST_CANCEL_MOTION','_FAST_CANCEL_RETURN','_FAST_CANCEL_FINALIZE','PAUSE','RESUME'])
        for tool in range(4):
            source += f'    FAST_CANCEL_PRIME STATE=begin TOOL={tool}\n    FAST_CANCEL_PRIME STATE=end TOOL={tool} EXIT_X=366\n    FAST_CANCEL_PHASE PHASE=docked TOOL={tool}\n'
        self.assertEqual(macros(source),source)
        self.assertEqual(macros(macros(source)),source)
        with self.assertRaises(ValueError): macros('[gcode_macro START_PRINT]\ngcode:\n    G28\n')
        with self.assertRaises(ValueError): macros(source+'    LUGO_CANCEL_PHASE PHASE=normal\n')

    def test_config_before_save_and_repeat(self):
        source = '[lugo_tool_temperature]\n#*# <---------------------- SAVE_CONFIG ---------------------->\n#*# z_offset = 1\n'
        result = config_patch(source)
        self.assertEqual(config_patch(result),result)
        self.assertLess(result.index('[fast_cancel]'),result.index('#*#'))
        self.assertTrue(result.endswith('#*# z_offset = 1\n'))

    def test_screen_popup_filter_selective(self):
        source = 'class Screen:\n    def state_paused(self):\n        self.state_printing()\n        if self._config.get_main_config().getboolean("auto_open_extrude", fallback=True):\n            self.show_panel("extrude")\n    def state_ready(self, wait=True):\n        pass\n    def show_popup_message(self, message, level=3, from_ws=False):\n        pass\n'
        source += '    def state_shutdown(self):\n        msg = self.printer.get_stat("webhooks", "state_message")\n        self.result = "shutdown: " + msg\n'
        result = screen_patch(source)
        compile(result,'screen.py','exec')
        namespace = {}
        exec(result, namespace)
        from types import SimpleNamespace
        obj = namespace['Screen']()
        panels = []
        obj.state_printing = lambda: panels.append('job_status')
        obj.show_panel = lambda panel: panels.append(panel)
        obj.state_paused()
        self.assertEqual(panels, ['job_status'])
        for payload in ('Timer too close', {'message':'Timer too close'}, {'reason':'fault'}, None):
            obj = namespace['Screen']()
            obj.printer = SimpleNamespace(get_stat=lambda *args: payload)
            obj.state_shutdown()
            self.assertIsInstance(obj.result, str)
            if payload:
                self.assertTrue('Timer too close' in obj.result or 'fault' in obj.result)
        self.assertEqual(screen_patch(result),result)
        self.assertTrue(re.fullmatch(MHZ_PATTERN,"Klipper: MCU 'CB2' configured for 50MHz but running at 46MHz!"))
        self.assertTrue(re.fullmatch(MHZ_PATTERN,"Klipper: MCU 'CB2' configured for 50Mhz but running at 46Mhz!"))
        self.assertTrue(re.fullmatch(MHZ_PATTERN,"Klipper: MCU 'CB2' configured for 50mhz but running at 46mhz!"))
        legacy = result.replace(repr(MHZ_PATTERN), repr(MHZ_PATTERN[4:]))
        self.assertEqual(screen_patch(legacy), result)
        self.assertFalse(re.fullmatch(MHZ_PATTERN,"MCU 'CB2' shutdown: Timer too close"))
        self.assertFalse(re.fullmatch(MHZ_PATTERN,"MCU 'CB2' configured for 50MHz but running at 46MHz! Other error"))

    def test_cancel_route_no_success_popup(self):
        result=panel_patch('class Panel:\n    def cancel(self):\n        self._screen._ws.api.print_cancel()\n')
        compile(result,'job_status.py','exec')
        self.assertEqual(panel_patch(result),result)
        self.assertIn('printer.fast_cancel.request',result)
        self.assertIn('_lugo_cancel_pending = False',result)
        with self.assertRaises(ValueError):
            panel_patch('unsupported')


if __name__ == '__main__':
    unittest.main()
