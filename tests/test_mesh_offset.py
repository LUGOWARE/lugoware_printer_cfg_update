"""Only verified, successfully persisted print adjustments may rebind a mesh."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS, ModuleType
import unittest
from unittest.mock import patch


def load():
    name = 'mesh_offset_tests'
    sys.modules[name] = ModuleType(name)
    sys.modules[name+'.bed_mesh'] = NS(ZMesh=object)
    path = Path(__file__).resolve().parents[1]/'maintenance/print_features/screen_mesh.py'
    spec = importlib.util.spec_from_file_location(name+'.screen_mesh', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mesh = load()


class MeshOffset(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'mesh.json'
        self.settings = dict(stepper_z=dict(endstop_pin='probe:z_virtual_endstop'),
                             probe=dict(z_offset=.022), bed_mesh={}, axis_twist_compensation={})
        if sys.platform == 'win32':
            # Windows cannot open directories for fsync. Keep the file fsync and atomic replace.
            original = mesh.os.open
            def portable(name, flags, *args, **kwargs):
                if Path(name) == self.path.parent and flags == mesh.os.O_RDONLY:
                    name, flags = self.path, mesh.os.O_RDWR
                return original(name, flags, *args, **kwargs)
            wrapper = patch.object(mesh.os, 'open', portable)
            wrapper.start()
            self.addCleanup(wrapper.stop)
        self.data = dict(version=1, points=[[.01, .02]], signature=copy.deepcopy(self.settings))
        self.path.write_bytes(json.dumps(self.data).encode())
        self.sd = NS(current_file=object(), is_cmd_from_sd=lambda: self.reading,
                     is_active=lambda: True)
        self.config = dict(settings=self.settings, save_config_pending=False, save_config_pending_items={})
        self.reading = True
        self.z = 0.
        self.calls = []
        self.handlers = {'SET_GCODE_OFFSET': self.adjust}
        self.objects = {
            'gcode': NS(ready_gcode_handlers=self.handlers, register_command=lambda *a: None,
                        run_script_from_command=self.command),
            'virtual_sdcard': self.sd,
            'configfile': NS(get_status=lambda t: self.config),
            'gcode_move': NS(get_status=lambda: dict(homing_origin=[0, 0, self.z])),
            'print_stats': NS(get_status=lambda t: dict(state='printing')),
            'gcode_macro Z_OFFSET_TRACKER': NS(get_status=lambda t: dict(initial_z_offset=0))}
        self.printer = NS(run_result=None, lookup_object=self.objects.get, is_shutdown=lambda: False,
                          get_reactor=lambda: NS(monotonic=lambda: 0))
        self.obj = mesh.ScreenMesh(NS(get_printer=lambda: self.printer, get=lambda k: str(self.path)))
        self.obj.mesh_bytes = self.path.read_bytes()
        self.obj.observe_offsets()
        self.obj.remember()
        self.reading = False
        self.pending = {'probe': {'z_offset': '0.172'}}
        self.restart = 'firmware_restart'

    def command(self, line):
        self.calls.append(line)
        if line == 'Z_OFFSET_APPLY_PROBE':
            self.config.update(save_config_pending=True, save_config_pending_items=self.pending)
        elif line == 'SAVE_CONFIG LUGO_FIRMWARE_RESTART=1':
            self.printer.run_result = self.restart

    def adjust(self, cmd):
        self.z += float(cmd.get_command_parameters()['Z_ADJUST'])

    def tune(self, value='-.15'):
        self.handlers['SET_GCODE_OFFSET'](NS(get_command_parameters=lambda: dict(Z_ADJUST=value, MOVE='1')))

    def save(self, expected=.022, cancel=False):
        self.reading = True
        job = None
        if cancel:
            job, self.sd.current_file = self.sd.current_file, None
        self.obj.auto_save(cancelled_file=job)
        self.assertEqual(self.calls, ['Z_OFFSET_APPLY_PROBE', 'SAVE_CONFIG LUGO_FIRMWARE_RESTART=1'])
        self.data['signature']['probe']['z_offset'] = expected
        self.assertEqual(json.loads(self.path.read_bytes()), self.data)

    def test_complete(self):
        self.tune('-.10')
        self.tune('-.05')
        self.save(.172)

    def test_cancel(self):
        self.tune()
        self.save(.172, True)

    def test_no_adjustment_command(self):
        self.z = -.15
        self.save()

    def test_file_changed(self):
        self.tune()
        self.sd.current_file = object()
        self.save()

    def test_previous_pending(self):
        self.tune()
        self.config['save_config_pending'] = True
        self.save()

    def test_second_pending(self):
        self.tune()
        self.pending['other'] = {}
        self.save()

    def test_mismatch(self):
        self.tune()
        self.pending['probe']['z_offset'] = '0.173'
        self.save()

    def test_missing_restart(self):
        self.tune()
        self.restart = None
        self.save()

    def test_sd_macro(self):
        self.reading = True
        self.tune()
        self.save()

    def test_new_origin(self):
        self.tune()
        self.z = -.16
        self.save()

    def test_changed_probe(self):
        self.tune()
        self.settings['probe']['x_offset'] = 2.
        self.save()

    def test_separate_endstop(self):
        self.tune()
        self.data['signature']['stepper_z']['endstop_pin'] = 'PC0'
        self.settings = self.config['settings'] = self.data['signature']
        self.obj.mesh_bytes = json.dumps(self.data).encode()
        self.path.write_bytes(self.obj.mesh_bytes)
        self.save()

    def test_replaced_file(self):
        self.tune()
        self.data['points'] = [[.03, .04]]
        self.path.write_bytes(json.dumps(self.data).encode())
        self.save()

    def test_io_failure(self):
        self.tune()
        with patch.object(mesh.os, 'replace', side_effect=OSError), self.assertLogs(level='ERROR'):
            self.save()

    def test_failed_save(self):
        self.tune()
        self.obj.gcode.run_script_from_command = lambda s: self.command(s) if s.startswith('Z_') else self.fail(s)
        self.reading = True
        with self.assertRaisesRegex(AssertionError, 'SAVE_CONFIG'):
            self.obj.auto_save()
        self.assertEqual(json.loads(self.path.read_bytes()), self.data)
