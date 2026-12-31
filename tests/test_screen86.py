import ast
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock as M

ROOT = Path(__file__).resolve().parents[1] / 'maintenance'


def load(path):
    tree = ast.parse((ROOT/path).read_bytes())
    tree.body = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.Assign))]
    ns = dict(ScreenPanel=object, Gtk=M(), GLib=M(), _=str, monotonic=lambda:0)
    exec(compile(tree,path,'exec'),ns)
    return ns


obs = load('design3/ks_includes/tool_observer.py')
Observer = obs['TestObserver']
PANELS = ('design3/panels/diagnostics.py','diagnostics/diagnostics.py')


def running():
    return dict(active=True,kind='toolchange',tool_supervision_version=1,
                tool_supervised=True,tool_run_id='a'*32,phase='park',
                data=dict(mask=15,count=1000,heat=1,tool=4,done=4000,total=4000))


class TestScreen86(unittest.TestCase):
    def panel(self,path):
        cls = load(path)['Panel']
        p = cls.__new__(cls)
        p.state = running()
        p._screen = NS(_ws=NS(connected=True,send_method=M()))
        p._tool_token = None
        p._rpc = 0
        p.pending = False
        p.timer = p.sensor_timer = p._count_pad = None
        p._tool_page = M()
        p._tool_page.get_visible_child_name.return_value = 'tools'
        return p

    def test_leave(self):
        for path in PANELS:
            for change, stop in [({},False), (dict(tool_supervised=False),True),
                                 (dict(tool_supervision_version=None),True),
                                 (dict(kind='fan'),True),(dict(tool_run_id=''),True)]:
                p = self.panel(path)
                p.state.update(change)
                p.deactivate()
                send = p._screen._ws.send_method
                self.assertEqual(send.called,stop)
                if stop:
                    self.assertEqual(send.call_args.args[1]['action'],'stop')

    def test_progress(self):
        for path in PANELS:
            p = self.panel(path)
            p._tool_settings = []
            p._cleared_test = None
            p._tools = [M() for i in range(4)]
            p._cycles,p._heat,p._tool_status,p._tool_bar,p._tool_start,p._tool_reset,p._tool_open = [M() for i in range(7)]
            p.tool_refresh()
            self.assertEqual(p._tool_count,1000)
            for t in p._tools:
                t.set_active.assert_called_with(True)
            p._heat.set_active.assert_called_with(True)
            p._tool_bar.set_text.assert_called_with('4000 / 4000')
            p.back()
            p.tool_refresh()
            p._tool_page.set_visible_child_name.assert_called_with('list')
            p.request()
            self.assertEqual(p._screen._ws.send_method.call_args.args[1],dict(action='status'))

    def test_ack(self):
        for path in PANELS:
            for leave in [True,False]:
                p = self.panel(path)
                p.state = dict(active=False)
                p._owner_socket = p._screen._ws
                p._tool_token = 'x'*32
                p._accepted = False
                p.response = lambda *a,**kw:setattr(p,'pending',False)
                p.request('tool_start')
                send = p._owner_socket.send_method
                callback = send.call_args.args[2]
                if leave:
                    p.deactivate()
                callback(dict(result=dict(active=True,kind='toolchange')))
                self.assertEqual(send.call_args.args[1]['action'],'stop' if leave else 'tool_poll')

    def test_global(self):
        o = Observer.__new__(Observer)
        ws = NS(connected=True,send_method=M(),tool_epoch=1)
        o.base = NS()
        o.screen = NS(_ws=ws)
        o.ws = None
        o.serial = 0
        o.buttons = [M()]
        o.lock = lambda active:setattr(o,'busy',active)
        o.limit = M()
        o.poll()
        self.assertEqual(ws.send_method.call_args.args[1],dict(action='status'))
        ws.send_method.call_args.args[2](dict(result=running()))
        self.assertTrue(o.busy)
        o.poll()
        self.assertEqual(ws.send_method.call_args.args[1],dict(action='status',view_run_id='a'*32))
        late = ws.send_method.call_args.args[2]
        ws.tool_epoch += 1
        o.poll()
        late(dict(result=dict(active=False)))
        self.assertTrue(o.busy)
        self.assertEqual(ws.send_method.call_args.args[1],dict(action='status'))
        o.stop()
        self.assertEqual(ws.send_method.call_args.args[1],dict(action='stop'))
        o.poll()
        ws.send_method.call_args.args[2](dict(result=dict(active=False)))
        self.assertFalse(o.busy)

    def test_methods(self):
        allowed = obs['allowed']
        for script in ('G28','TURN_OFF_HEATERS\nG28','PREPARE_ACTION','SET_LED'):
            self.assertFalse(allowed('printer.gcode.script',dict(script=script)))
        self.assertFalse(allowed(obs['CONTROL'],dict(action='tool_start')))
        self.assertFalse(allowed('machine.reboot',{}))
        self.assertTrue(allowed('printer.emergency_stop',{}))
        self.assertTrue(allowed('printer.gcode.script',dict(script='TURN_OFF_HEATERS')))
        self.assertTrue(allowed(obs['CONTROL'],dict(action='stop')))


if __name__ == '__main__':
    unittest.main()
