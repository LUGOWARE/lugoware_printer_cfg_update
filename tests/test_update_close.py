"""Exercise the Mainsail full-update Close -> reload -> identify cycle."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from lugoware_updates import UpdateStatus


class CloseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.u = u = UpdateStatus.__new__(UpdateStatus)
        u.folder = Path(tmp.name)
        u.server = Mock()
        u.server.lookup_component.return_value = None
        self.now = time.time()
        self.states = {}
        for i, channel in enumerate(('config', 'system')):
            u.queue_ui('full', 42, channel, self.now - 10)
            data = dict(run_id=str(int(self.now * 1e9) + i), time=self.now,
                        state='complete', detail='test')
            self.states[channel] = data
            self.save(channel)

    def save(self, channel):
        (self.u.folder / (channel + '-status.json')).write_text(json.dumps(self.states[channel]))

    def replay(self):
        c = SimpleNamespace(is_closed=False, call_method=Mock())
        self.u.replay_completion(c)
        if c.call_method.called:
            return c.call_method.call_args.args[1][0]

    def test_close_cannot_loop_on_reload_even_without_browser_helper(self):
        self.u.update_dialog(self.states)
        live = self.u.server.send_event.call_args.args[1]
        self.assertEqual(live['application'], 'full')
        for _ in range(3):
            result = self.replay()
            self.assertNotIn(result['application'].lower(), ('full', 'client', 'mainsail'))
            self.assertTrue(result['complete'] and result['lugoware_replay'])
            self.assertEqual(result['lugoware_run'], live['lugoware_run'])
            self.assertEqual(result['message'], live['message'])

    def test_failure_and_older_status_file(self):
        self.states['config']['state'] = 'failed'
        self.save('config')
        self.u.update_dialog(self.states)
        path = self.u.folder / 'ui-install.json'
        ui = json.loads(path.read_text())
        ui.pop('runs')
        path.write_text(json.dumps(ui))
        result = self.replay()
        self.assertIn('실패', result['message'])
        self.assertNotEqual(result['application'], 'full')

    def test_no_stale_or_busy_replay(self):
        self.u.update_dialog(self.states)
        self.u.server.lookup_component.return_value = Mock()
        self.assertIsNone(self.replay())
        self.u.server.lookup_component.return_value = None
        self.states['config']['time'] -= 901
        self.save('config')
        self.assertIsNone(self.replay())

    def test_live_result_during_reconnect_delay(self):
        c = SimpleNamespace(client_data={'type': 'web'}, is_closed=False, call_method=Mock())
        self.u.client_identified(c)
        _, callback, *args = self.u.server.get_event_loop().delay_callback.call_args.args
        self.u.update_dialog(self.states)
        callback(*args)
        c.call_method.assert_not_called()
        self.assertEqual(self.u.server.send_event.call_args.args[1]['application'], 'full')
