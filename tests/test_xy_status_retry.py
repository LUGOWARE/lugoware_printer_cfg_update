"""Exercise status retries against both production device layouts with no printer."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

XY = Path(__file__).resolve().parents[1]/'maintenance/toolhead_variant/xy'

def module(name,path):
    spec = importlib.util.spec_from_file_location(name,path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

class Retry(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.q=module('query_test',XY/'common/xy_query.py')
        mods=patch.dict(sys.modules,{'xy_query':self.q,'engine':SimpleNamespace(calibration_temperatures_ok=lambda *a:True)})
        mods.start()
        self.addCleanup(mods.stop)
        clock=patch.object(self.q,'time',SimpleNamespace(monotonic=lambda:42.,clock_gettime=lambda _:1.,CLOCK_MONOTONIC_RAW=4))
        clock.start()
        self.addCleanup(clock.stop)

    def devices(self):
        for layout in ('wide','compact'):
            with patch('socket.AF_UNIX',1,create=True), patch('socket.socket') as sock:
                sock.return_value.recv.side_effect=[b'{"id":1,"result":{}}\x03',b'{"id":1,"result":{"status":{"heaters":{"available_heaters":[]}}}}\x03']
                d=module('device_test',XY/layout/'device.py')
            d.__file__=str(Path(self.tmp.name)/'device.py')
            for pump in (None,Mock()):
                d.query_pump=pump
                d.sensor_changed=False
                d.query_deadline=None
                yield d

    def run_query(self,d,values):
        calls=[]
        def fetch(*a,**kw):
            calls.append(a)
            item=values[len(calls)-1]
            if callable(item):item=item()
            if isinstance(item,Exception):raise item
            return dict(eventtime=1.-item,status={'toolhead':{'position':[1,2,3,4]}})
        d.rpc=lambda *a,**kw:(fetch(*a,**kw),[])
        self.q.read_status=fetch
        self.calls=calls
        return d.query('toolhead')['toolhead']['_eventtime']

    def test_49_50_51ms(self):
        for d in self.devices():
            for delay in (.049,.050,.051):
                stamp=self.run_query(d,[delay,.002])
                self.assertEqual(len(self.calls),1 if delay<.05 else 2)
                self.assertAlmostEqual(stamp,42.-(delay if delay<.05 else .002))
                if d.query_pump:
                    self.assertTrue(all(args[2] is d.query_pump for args in self.calls))
                else:
                    self.assertTrue(all(args==('objects/query',) for args in self.calls))

    def test_no_extra_retry(self):
        for d in self.devices():
            for values in ([.051,.051],[.051,.050],[-.001],[float('nan')],[float('inf')],[TimeoutError()],[.051,TimeoutError()]):
                with self.assertRaises(IOError):self.run_query(d,values)
                self.assertEqual(len(self.calls),len(values))

    def test_cancel_or_contact_before_or_during_retry(self):
        for d in self.devices():
            for count in (1,2):
                for action in ('stop','fault.json','contact'):
                    p=Path(self.tmp.name)/action
                    def change():
                        if action=='contact':d.sensor_changed=True
                        else:p.touch()
                        return .051 if count==1 else .001
                    with self.assertRaises((ValueError,InterruptedError)):
                        self.run_query(d,[change] if count==1 else [.051,change])
                    self.assertEqual(len(self.calls),count)
                    p.unlink(missing_ok=True)
                    d.sensor_changed=False

    def test_missed_window_and_changed_pose(self):
        for d in self.devices():
            with self.q.while_querying(d,Mock(),0):
                with self.assertRaises(ValueError):self.run_query(d,[.051])
            self.assertIsNone(d.query_deadline)
            with self.assertRaises(IOError):d._retry_guard({'toolhead':{'position':[0]}},{'toolhead':{'position':[1]}})
            with self.assertRaises(IOError):d._retry_guard({'pause_resume':{'is_paused':True}},None)
            with self.assertRaises(ValueError):d._retry_guard({d.sensor:{'state':'checking'}},None)
