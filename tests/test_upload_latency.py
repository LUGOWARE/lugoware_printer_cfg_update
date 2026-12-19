import ast
import os
import json
import sys
import time
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace as NS
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(ROOT))
import lugoware_updates as updates


class UploadTests(unittest.TestCase):
    def test_staging(self):
        with TemporaryDirectory() as d:
            home=Path(d)
            gc=home/'gcodes'
            gc.mkdir()
            original=Mock(return_value=str(home/'temp.mru'))
            fm=NS(gen_temp_upload_path=original,get_directory=lambda root:str(gc))
            with patch.object(updates,'_needs_staging',return_value=True):
                updates.stage_uploads(fm,home)
                first=fm.gen_temp_upload_path
                updates.stage_uploads(fm,home)
                self.assertIs(first,fm.gen_temp_upload_path)
                a,b=Path(first()),Path(first())
                self.assertNotEqual(a,b)
                self.assertNotEqual(a.parent,gc)
                self.assertEqual(a.parent.stat().st_dev,gc.stat().st_dev)
                a.write_bytes(b'partial')
                b.write_bytes(b'done')
                os.replace(b,gc/'final.gcode')
                self.assertEqual((gc/'final.gcode').read_bytes(),b'done')
                old=a.parent/('moonraker.upload-'+'a'*32+'.mru')
                old.write_bytes(b'stale')
                keep=a.parent/'other.mru'
                keep.touch()
                for p in (keep,old):os.utime(p,(1,1))
                updates.clean_uploads(a.parent)
                self.assertFalse(old.exists())
                self.assertTrue(keep.exists() and a.exists())
            with self.assertLogs(level='WARNING'), patch.object(updates,'_needs_staging',side_effect=OSError):
                self.assertEqual(first(),str(home/'temp.mru'))
            with patch.object(updates,'_needs_staging',return_value=False):
                self.assertEqual(first(),str(home/'temp.mru'))

    def test_latency(self):
        reason="Reactor 106613.047 busy for 0.930 with:"
        lines=[reason,"- 'QueryStatusHelper._do_query (webhooks.py:487)'","private filename",
               "MCU 'mcu' shutdown: Timer too close"]
        report=updates.delay_evidence(lines)
        self.assertIn(reason,report)
        self.assertIn(lines[1],report)
        self.assertNotIn(lines[2],report)
        self.assertIn(lines[3],report)
        self.assertEqual(updates.delay_evidence(['Stats 123']),[])

    def test_mesh_status(self):
        src=ROOT/'print_features/screen_mesh.py'
        if not src.exists():self.skipTest('no screen mesh in this model')
        ns={'os':os}
        tree=ast.parse(src.read_bytes())
        exec(compile(ast.Module(body=[x for x in tree.body if isinstance(x,ast.ClassDef)],type_ignores=[]),'mesh','exec'),ns)
        config=Mock()
        config.get.return_value='missing'
        obj=ns['ScreenMesh'](config)
        with patch.object(os.path,'isfile',side_effect=AssertionError('disk in status query')):
            self.assertFalse(obj.get_status(1.)['stored'])

    def test_disk_boundary(self):
        source=Mock()
        source.parent.stat.return_value.st_dev=1
        folder=Mock()
        gcodes=Mock()
        folder.stat.return_value.st_dev=gcodes.stat.return_value.st_dev=2
        with patch('shutil.disk_usage',return_value=NS(free=500)):
            self.assertTrue(updates._needs_staging(source,folder,gcodes,400))
            self.assertFalse(updates._needs_staging(source,folder,gcodes,600))
            folder.stat.return_value.st_dev=3
            self.assertFalse(updates._needs_staging(source,folder,gcodes,400))
            source.parent.stat.return_value.st_dev=folder.stat.return_value.st_dev=2
            self.assertFalse(updates._needs_staging(source,folder,gcodes,400))

    def test_component_hook(self):
        import asyncio
        with TemporaryDirectory() as d:
            home=Path(d)
            fm=NS(gen_temp_upload_path=lambda:str(home/'temp.mru'),
                  get_directory=lambda key:str(home/'gcodes'))
            server=Mock()
            server.lookup_component.side_effect=lambda key,default=None:fm if key=='file_manager' else default
            with patch.object(Path,'home',return_value=home):
                handler=updates.UpdateStatus(NS(get_server=lambda:server))
                asyncio.run(handler.component_init())
            self.assertTrue(fm.gen_temp_upload_path._lugo_staged)
            self.assertEqual(server.get_event_loop().register_timer.call_count,1)
