"""Independent supervision, UI restart, shutdown and stale event regression."""
from unittest.mock import Mock
import test_toolchange76 as fixture
import unittest


class WatchTest(unittest.TestCase):
    def setUp(self):
        case = fixture.ToolTestCase()
        case.setUp()
        self.addCleanup(case.doCleanups)

    def run_test(self, aux, mask=7, count=2, heat=1):
        r = fixture.Run(aux)
        r.f.gcode.get_status = lambda t: {'commands': {'M112': {}, 'LUGO_DIAGNOSTICS_STOP': {}}}
        r.call(supervised=1, mask=mask, count=count, heat=heat)
        rack = r.h.rack
        child = Mock()
        child.poll.return_value = None
        rack.watch_start = lambda: setattr(rack, 'watch', child)
        r.call('tool_poll')
        return r

    def advance(self, r, n, view=True, hot=False):
        x = r.h.rack
        for i in range(n):
            if not r.h.active:
                return
            if i % 15 == 0:
                x.beat(x.watch_seq, .02)
            if view and i % 20 == 0:
                r.call('status', view_run_id=x.run_id)
            if hot and r.n.target_temp:
                r.n.temp = r.a.temp = 200.
            r.tick(False)

    def test_rejoin(self):
        for aux in (False, True):
            for heat in (0, 1):
                r = self.run_test(aux, 15, 32, heat)
                self.advance(r, 400, False, True)
                state = r.h.get_status(r.f.now)
                self.assertTrue(state['tool_supervised'])
                self.assertEqual(state['data']['total'], 128)
                self.assertGreater(state['data']['done'], 0)
                self.advance(r, 9000, hot=True)
                self.assertEqual(r.h.phase, 'passed')
                self.assertEqual([(i,b) for _,i,b in r.log], [(i,b) for i in range(4) for b in (True,False)]*32)
                self.assertEqual(r.f.scripts.count('G28'), 1)
                self.assertEqual(r.h.result['tool_run_id'],state['tool_run_id'])
                self.assertFalse(r.h.get_status(r.f.now)['tool_supervised'])

    def test_no_monitor(self):
        for aux in (True, False):
            r = self.run_test(aux)
            for _ in range(90):
                r.tick()
            self.assertFalse(r.h.active)
            self.assertFalse(r.f.scripts)

    def test_lost(self):
        for aux in (True,False):
            for why in ('stale','lost','late','stop','wrong_seq','missing_stop','dead'):
                r = self.run_test(aux)
                x = r.h.rack
                self.advance(r, 55)
                self.assertTrue(r.n.target_temp)
                path = list(r.log)
                if why == 'stop':
                    r.call('stop')
                if why == 'dead':
                    x.watch.poll.return_value = 1
                if why == 'missing_stop':
                    r.f.gcode.get_status = lambda t: {'commands': {}}
                if why == 'late':
                    r.f.now = x.until
                for _ in range(90):
                    if not r.h.active:break
                    r.call('status', view_run_id=x.run_id)
                    if why != 'lost':
                        x.beat(x.watch_seq - int(why=='wrong_seq'), 1. if why=='stale' else .02)
                    r.tick()
                self.assertFalse(r.h.active,why)
                self.assertEqual([r.n.target_temp,r.a.target_temp],[0,0])
                self.assertEqual(path,r.log)

    def test_lost_display(self):
        for aux in (True,False):
            r = self.run_test(aux, 15, 1000)
            for _ in range(63):
                r.call('status', view_run_id='old-session')
                self.advance(r,20,False,True)
                if not r.h.active:break
            self.assertFalse(r.h.active)
            self.assertLessEqual(r.f.now,60.1)
            self.assertEqual([r.n.target_temp,r.a.target_temp],[0,0])

    def test_wrong_token(self):
        for aux in (True,False):
            r = fixture.Run(aux)
            r.call(supervised=1)
            for _ in range(90):
                r.call('tool_poll',token='b'*32)
                r.tick(False)
            self.assertFalse(r.f.scripts)
            self.assertFalse(r.h.active)
