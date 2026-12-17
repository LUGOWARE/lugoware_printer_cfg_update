import ast
import os
from pathlib import Path
import unittest
from unittest.mock import Mock

PANELS=Path(__file__).resolve().parents[1]/'maintenance/design3/panels'

class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.gtk=Mock()
        self.timer=Mock()
        ns={'Gtk':self.gtk,'Pango':Mock(),'GLib':self.timer,'_':str,'os':os}
        tree=ast.parse((PANELS/'gcodes.py').read_text(encoding='utf8'))
        nodes=[n for n in ast.walk(tree) if getattr(n,'name',None) in ('_delete_status_ok','_can_delete','confirm_delete_file')]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'gcodes','exec'),ns)
        p=self.panel=type('Panel',(),{n.name:ns[n.name] for n in nodes})()
        p._delete_words=lambda:tuple('abcde')
        p._gtk=Mock()
        p.cur_directory='gcodes'
        p._printer=Mock()
        p._printer.get_stat.return_value={'state':'standby'}
        p._screen=Mock()
        p.delete_from_list=Mock()
        p.design3_files=Mock()
        self.send=p._screen._ws.send_method

    def confirm(self):
        p=self.panel
        p.confirm_delete_file(None,'gcodes/a.gcode')
        cb=p._gtk.Dialog.call_args.args[-1]
        cb(None,self.gtk.ResponseType.OK)
        cb(None,self.gtk.ResponseType.OK)
        self.assertEqual(self.send.call_count,1)
        method,params,query=self.send.call_args.args
        self.assertEqual(method,'printer.objects.query')
        self.assertIn('print_stats',params['objects'])
        return query

    def test_local_missing(self):
        self.panel._printer.get_stat.return_value={}
        self.panel.confirm_delete_file(None,'gcodes/a.gcode')
        self.panel._gtk.Dialog.assert_not_called()

    def test_block_missing_busy_or_duplicate(self):
        for stats in [None,{},dict(state='standby'),dict(state='printing'),dict(state='paused',filename='a.gcode'),
                      dict(state='printing',filename='gcodes/a.gcode'),dict(state='unknown')]:
            with self.subTest(stats=stats):
                self.setUp()
                cb=self.confirm()
                cb({'result':{'status':{'print_stats':stats}}})
                cb({'result':{'status':{'print_stats':{'state':'standby','filename':''}}}})
                self.assertEqual(self.send.call_count,1)

    def test_timeout(self):
        cb=self.confirm()
        self.timer.timeout_add_seconds.call_args.args[1]()
        cb({'result':{'status':{'print_stats':{'state':'standby','filename':''}}}})
        self.assertEqual(self.send.call_count,1)

    def test_fresh_idle_once(self):
        cb=self.confirm()
        for _ in range(2):
            cb({'result':{'status':{'print_stats':{'state':'standby','filename':''}}}})
        self.assertEqual(self.send.call_count,2)
        method,params,finish=self.send.call_args.args
        self.assertEqual((method,params),('server.files.delete_file',{'path':'gcodes/a.gcode'}))
        for _ in range(2):
            finish({'result':{'action':'delete_file'}})
        self.panel.delete_from_list.assert_called_once_with('a.gcode')
