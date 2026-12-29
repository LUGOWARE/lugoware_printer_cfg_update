"""Offline LCD tests. No printer and no GTK session needed."""
import ast
import logging
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / 'maintenance/design3'


def methods(file, *names):
    tree = ast.parse((ROOT / (file+'.py')).read_text(encoding='utf8'))
    body = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = dict(logging=logging, time=time, _=str, GLib=Mock(), Gtk=Mock(),
              mesh_language=lambda *a: '', wrap_label=Mock())
    exec(compile(ast.Module(body=body, type_ignores=[]), file, 'exec'), ns)
    return ns


class Ui(unittest.TestCase):
    def setUp(self):
        self.p = Mock(_active=True, _action_pending=False, _confirm_dialog=None, _generation=1,
                      _status_time=time.monotonic(), _start_request=None, _action_query=None)
        self.p._screen._ws.connected = True
        self.sock = self.p._screen._ws

    def test_print_ack(self):
        ns = methods('panels/gcodes', 'confirm_print_response')
        p = self.p
        for case in ('swapped', 'timeout', 'error', 'ok'):
            p._screen._ws = self.sock
            ns['confirm_print_response'](p, NS(), ns['Gtk'].ResponseType.OK, 'a.gcode')
            cb = self.sock.send_method.call_args.args[2]
            if case == 'swapped':
                p._screen._ws = Mock()
            if case == 'timeout':
                ns['GLib'].timeout_add_seconds.call_args.args[1]()
            cb({'result': 'ok' if case != 'error' else 'no'})
            if case == 'ok':
                cb({'result': 'ok'})
            if case != 'ok':
                self.sock.api.print_start.assert_not_called()
        self.sock.api.print_start.assert_called_once()

    def test_manual(self):
        ns = methods('panels/tool_prepare', '_execute_action', '_manual_tool_confirm', 'action_warning')
        p = self.p
        p.action_warning = ns['action_warning'].__func__
        p._manual_tool_confirm = lambda *args: ns['_manual_tool_confirm'](p, *args)
        p._status = {'webhooks': {'state': 'ready'}, 'print_stats': {'state': 'standby'},
                     'filament_switch_sensor toolhead_sensor': {'filament_detected': True},
                     'gcode_macro TOOL_STATE': {'active_tool': -1, 'changing': 0}}
        for a in ('prime', 'park'):
            for t in range(4):
                p._action_pending = False
                self.sock.reset_mock()
                p._action_clicked.reset_mock()
                for response in ('NO', 'YES'):
                    ns['_execute_action'](p, None, a, t, None)
                    self.sock.send_method.assert_not_called()
                    answer = p._gtk.Dialog.call_args.args[3]
                    answer(p._confirm_dialog, getattr(ns['Gtk'].ResponseType, response))
                    if response == 'NO':
                        p._action_clicked.assert_not_called()
                p._action_clicked.assert_called_once_with(None, a, t, None, (a,t))
                ns['_execute_action'](p, None, a, t, None, (a, (t+1)%4))
                self.sock.send_method.assert_not_called()
                ns['_execute_action'](p, None, a, t, None, (a,t))
                self.assertEqual(self.sock.send_method.call_args.args[1]['script'],
                                 f'PREPARE_ACTION ACTION={a.upper()} TOOL={t} CONFIRM_TOOL=1')

    def test_motion(self):
        ns = methods('ks_includes/lugo_layout', 'identified_motion')
        screen = self.p._screen
        screen._mount_query = None
        lib = Mock()
        with patch.dict('sys.modules', {'gi.repository': NS(GLib=lib)}):
            for case in ('missing','unidentified','late','swapped','busy','empty','normal'):
                screen._ws = self.sock
                run = Mock()
                ns['identified_motion'](screen, Mock(), run)
                cb = self.sock.send_method.call_args.args[2]
                if case == 'late':
                    lib.timeout_add.call_args.args[1]()
                if case == 'swapped':
                    screen._ws = Mock()
                state = {'gcode_macro TOOL_STATE': {'active_tool': -1 if case in ('empty','unidentified') else 0,
                                                     'changing': int(case == 'busy')},
                         'filament_switch_sensor toolhead_sensor': {'filament_detected': case != 'empty'}}
                for _ in range(2):
                    cb({'result': {'status': state}} if case != 'missing' else {})
                self.assertEqual(run.call_count, int(case in ('empty','normal')), case)

    def test_rates(self):
        ns = methods('panels/design3_flow', 'apply_rate', 'send', 'change')
        p = self.p
        p.active, p.writing, p.pad = True, False, None
        p.send = lambda *args: ns['send'](p,*args)
        p.apply_rate = lambda *args: ns['apply_rate'](p,*args)
        for i in range(4):
            for delta in (-1,1):
                p.send()
                cb = self.sock.send_method.call_args.args[2]
                cb({'result': {'status': {'print_stats': {'state': 'paused'},
                      'lugo_tool_temperature': {'flow_rates':[100]*4}}}})
                self.sock.reset_mock()
                for bad in (0, 201, 99.5):
                    p.apply_rate(i,bad)
                self.sock.send_method.assert_not_called()
                ns['change'](p,None,i,delta)
                self.assertEqual(self.sock.send_method.call_args.args[1]['script'],
                                 f'SET_TOOL_FLOW TOOL={i} RATE={100+delta}')
                self.sock.send_method.call_args.args[2]({'result':'ok'})
                self.assertIsNone(p.rates)
        p.send()
        self.sock.send_method.call_args.args[2]({'result':{'status':{}}})
        self.assertIsNone(p.rates)

    def test_pending(self):
        ns = methods('panels/tool_prepare','_tracked_done')
        p = self.p
        p._action_pending = True
        done = ns['_tracked_done'](p)
        done()
        done({'result': 'ok'})
        p._action_done.assert_not_called()
        self.assertFalse(p._action_pending)

    def test_cancel(self):
        ns = methods('panels/job_status','cancel_confirm')
        p = self.p
        ns['cancel_confirm'](p, Mock(), ns['Gtk'].ResponseType.OK)
        self.sock.send_method.call_args.args[2]({'result':'ok'})
        self.assertTrue(p._screen._lugo_cancel_pending)
        ns['GLib'].timeout_add_seconds.call_args.args[1]()
        self.assertFalse(p._screen._lugo_cancel_pending)
