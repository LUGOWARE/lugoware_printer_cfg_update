import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / 'maintenance'
sys.path.insert(0, str(ROOT))
import lugoware_updates as updates
import install_screen_session as session


class IncidentTests(unittest.TestCase):
    def test_normal_path_never_collects(self):
        server = Mock()
        with tempfile.TemporaryDirectory() as d, patch.object(Path, 'home', return_value=Path(d)), \
                patch.object(updates, 'start_recorder') as start:
            instance = updates.UpdateStatus(NS(get_server=lambda: server))
            hooks = dict(c.args for c in server.register_event_handler.call_args_list)
            self.assertEqual(server.get_event_loop().register_timer.call_count, 1)
            start.assert_not_called()
            hooks['server:klippy_shutdown']()
            hooks['server:klippy_disconnect']()
            hooks['server:klippy_disconnect']()
            self.assertEqual([c.args[0] for c in start.call_args_list], ['shutdown','disconnect'])
            start.side_effect = OSError('not installed')
            instance._incident_times.clear()
            with self.assertLogs(level='ERROR'):
                hooks['server:klippy_disconnect']()

    def test_storage_and_missing_sources(self):
        with patch.dict(sys.modules, fcntl=Mock()), tempfile.TemporaryDirectory() as d, patch.object(updates, '_command', return_value='unavailable'):
            root = Path(d)
            logs = root/'printer_data/logs'
            logs.mkdir(parents=True)
            (logs/'klippy.log').write_text('private\nStats 10.0: memavail=124\nTransition to shutdown state: stale\n')
            for j in range(15):
                updates.record_incident(root,'disconnect')
            records = sorted((logs/'lugoware_incidents').glob('event-*.json'))
            self.assertEqual(len(records), 12)
            data = json.loads(records[-1].read_bytes())
            self.assertIn('stale', str(data))
            self.assertNotIn('private', str(data))
            self.assertEqual(data['event'],'disconnect')
            self.assertEqual(data['service'],'unavailable')
            self.assertEqual((logs/'klippy.log').read_text().splitlines()[0],'private')

    def test_screen(self):
        tree = ast.parse((ROOT/'design3/ks_includes/widgets/screensaver.py').read_text(encoding='utf8'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name=='ScreenSaver')
        ns = {'GLib': Mock(), 'logging': Mock()}
        exec(compile(ast.Module(body=[cls],type_ignores=[]),'screen','exec'),ns)
        screen = Mock(blanking_time=60, use_dpms=True, printer=NS(state='ready'))
        saver = ns['ScreenSaver'](screen)
        saver.reset_timeout()
        ns['GLib'].timeout_add_seconds.assert_called_once()
        ns['GLib'].timeout_add_seconds.reset_mock()
        for state in ('shutdown','error','disconnected'):
            screen.printer = NS(state=state)
            saver.reset_timeout()
            self.assertFalse(saver.show())
            self.assertIsNone(saver.screensaver_timeout)
        screen.power_devices.assert_not_called()
        screen.uninhibit_idle.assert_not_called()
        ns['GLib'].timeout_add_seconds.assert_not_called()
        screen.printer.state='paused'
        for item in ({'print_stats': {'state':'error'}}, {'fast_cancel': {'phase':'dock_sensor_hold'}}):
            screen.printer.data=item
            self.assertFalse(saver.show())
        screen.printer.data={}
        self.assertFalse(saver.fault_active())
        screen.printer.state='ready'
        saver.reset_timeout()
        ns['GLib'].timeout_add_seconds.assert_called_once()

    def test_dpms_and_socket(self):
        code = ('class Screen:\n    def close_connection(self):\n        self.printer.state = "disconnected"\n    def set_screenblanking_timeout(self, time):\n'
                '        self.timeout = time\n    def socket_disconnected(self, status):\n'
                '        self.printer.state = "disconnected"\n')
        patched = session.guard_screen(code)
        self.assertEqual(session.guard_screen(patched),patched)
        ns = {}
        exec(patched,ns)
        s = ns['Screen']()
        s.printer=NS(state='ready')
        s.screensaver=Mock()
        s.screensaver.fault_active.side_effect=lambda:s.printer.state!='ready'
        s.set_screenblanking_timeout('3600')
        self.assertEqual(s.timeout,'3600')
        s.socket_disconnected(None)
        self.assertEqual(s.timeout,'off')
        s.screensaver.close.assert_called()
        s.printer.state='ready'
        s.set_screenblanking_timeout('3600')
        self.assertEqual(s.timeout,'3600')

    def test_failure_evidence(self):
        with patch.dict(sys.modules, fcntl=Mock()), tempfile.TemporaryDirectory() as d, patch.object(
                updates, '_command', side_effect=['Result=signal\nExecMainStatus=9',
                'usb disconnect\nOut of memory: Killed process\nunrelated', 'klipper exited']):
            updates.record_incident(Path(d),'shutdown')
            report=json.loads(next(Path(d).rglob('event-*.json')).read_bytes())
            self.assertIn('ExecMainStatus=9',report['service'])
            self.assertEqual(len(report['kernel']),2)
            self.assertIn('klipper exited', report['journal'])

    def test_timeout(self):
        import asyncio
        async def simulate():
            proc = Mock()
            proc.wait.side_effect = [asyncio.sleep(0),asyncio.sleep(0)]
            async def spawn(*args, **kwargs):
                self.assertIn('--incident',args)
                return proc
            async def timeout(coro, seconds):
                await coro
                raise asyncio.TimeoutError
            with patch.object(asyncio,'create_subprocess_exec',spawn), patch.object(asyncio,'wait_for',timeout):
                await updates._capture('shutdown')
            proc.kill.assert_called_once()
        asyncio.run(simulate())
