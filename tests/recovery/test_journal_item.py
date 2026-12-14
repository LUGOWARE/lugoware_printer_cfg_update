import copy
import queue
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'maintenance/recovery'))
from lugo_recovery import Recovery, journal_item


class JournalTests(unittest.TestCase):
    def test_inflight_data_matches_legacy_after_next_tick(self):
        snap = {'toolhead': {'position': [1, 2, 3]}, 'exclude_object': {'objects': list(range(5000))}}
        record = {'snapshot': snap, 'checkpoint': {'snapshot': snap, 'offset': 55},
                  'history': [{'layer': i} for i in range(120)],
                  'stop_position': {'z': 3}, 'review': {'tool': 2}, 'status': 'recording'}
        expected = copy.deepcopy(record)
        saved = journal_item(record)
        self.assertIs(saved['snapshot'], snap)
        self.assertIs(saved['checkpoint']['snapshot'], snap)
        record['checkpoint']['offset'] = 100
        record['snapshot'] = {}
        record['history'].append({'layer': 120})
        del record['history'][:-120]
        record['stop_position']['z'] = 4
        record['review']['tool'] = 1
        record['status'] = 'completed'
        self.assertEqual(saved, expected)

    def test_shutdown_replaces_queued_save_with_latest_sample(self):
        r = Recovery.__new__(Recovery)
        r.boot = 'boot'
        r.running = True
        r.reactor = SimpleNamespace(monotonic=lambda: 10.)
        r.printer = SimpleNamespace(get_state_message=lambda: ('Timer too close',))
        r.pending = queue.Queue(1)
        r.record = {'boot': r.boot, 'status': 'recording', 'stop_position': {'z': 3},
                    'checkpoint': {'offset': 55, 'snapshot': {'tool': 2}}}
        r.submit()
        r.record['stop_position'] = {'z': 4}
        r.shutdown()
        saved = r.pending.get_nowait()
        self.assertEqual(saved['status'], 'interrupted')
        self.assertEqual(saved['stop_position']['z'], 4)
        self.assertEqual(saved['checkpoint']['offset'], 55)
        self.assertEqual(saved['shutdown_detail'], 'Timer too close')
