import ast, os, sys, tempfile, unittest, json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
M=Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(M))
import install_mainsail_xy as build
from install_toolhead_variant import desired_mode

class Races(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root=Path(t.name)
        self.root=root
        (root/'.local/share/lugoware').mkdir(parents=True)
        self.f=Mock(LOCK_EX=1,LOCK_NB=2,LOCK_SH=4)
        self.launch=Mock()
        for p in (patch.object(Path,'home',return_value=root),
                  patch.dict(sys.modules,fcntl=self.f,device=Mock())):
            p.start()
            self.addCleanup(p.stop)
        def save(p,v):p.write_text(json.dumps(v))
        self.n=dict(ROOT=root,STOP=root/'stop',STATUS=root/'status.json',os=os,sys=sys,json=json,
            Path=Path,save=save,__file__=str(root/'xy151.py'),TOOLS=['T1','T2','T3','T4'],
            subprocess=NS(Popen=self.launch,DEVNULL=None),xy_focus=NS(MODES=[]),
            info=lambda state,message:dict(state=state,message=message),
            paths=NS(Workflow=lambda a:NS(fields=lambda:{})),ParkRequired=ValueError,
            start_preflight=Mock(return_value=('empty',{},{})))
        src=ast.parse((M/'toolhead_variant/xy/common/xy151.py').read_bytes())
        exec(compile(ast.Module([f for f in src.body if getattr(f,'name','') in
             ('cli','locked_cli','mounted_args','request','stop_epoch')],[]),'xy','exec'),self.n)
        self.start=lambda:self.n['cli']('start',['--mounted','T1'])
    def test_busy_old_result(self):
        self.f.flock.side_effect=BlockingIOError
        for state in ['done','starting','measuring']:
            self.n['save'](self.n['STATUS'],dict(state=state))
            self.assertEqual(self.start()['state'],'blocked')
        self.launch.assert_not_called()
    def test_stop_preflight(self):
        self.n['start_preflight'].side_effect=lambda *args: (self.n['STOP'].touch(),'fp','x')
        self.assertEqual(self.start()['state'],'stopped')
        self.launch.assert_not_called()
    def test_stop_before_lock(self):
        with patch.dict(os.environ,FLEX_XY_EPOCH=''):
            self.n['cli']('stop')
            self.assertEqual(self.start()['state'],'stopped')
        self.launch.assert_not_called()
    def test_stale_stop_then_fresh_start(self):
        self.n['STOP'].touch()
        (self.root/'fresh').touch()
        with patch.dict(os.environ,LUGO_WEB_START='fresh'):
            result=self.start()
        self.assertEqual((result['state'],result['start_id']),('starting','fresh'))
        self.assertFalse(self.n['STOP'].exists())
        self.launch.assert_called_once()

    def test_stop_during_reset(self):
        real=Path.unlink
        def racing_unlink(p,**kw):
            self.n['save'](self.root/'stop.epoch','cancelled')
            return real(p,**kw)
        with patch.object(Path,'unlink',racing_unlink):
            self.assertEqual(self.start()['state'],'stopped')
        self.launch.assert_not_called()
        self.assertTrue(self.n['STOP'].exists())

    def test_custom(self):
        h=self.root
        web=h/'custom-web'
        moon=h/'custom-moon'
        for p in (web,moon/'moonraker/components',h/'printer_data/config',h/'flex_xy151'):
            p.mkdir(parents=True)
        (web/'index.html').write_text('<body></body>')
        for f in ('printer_data/config/moonraker.conf','flex_xy151/xy151.py','flex_xy151/xy_unit.py'):
            (h/f).touch()
        with patch.dict(os.environ,MAINSAIL_DIR=str(web),MOONRAKER_DIR=str(moon)):
            changes=build.plan(h,web)
            self.assertIn(moon/'moonraker/components/lugoware_xy.py',changes.keys())
            self.assertEqual(desired_mode(web/'lugoware-xy.js'),0o644)
            self.assertEqual(desired_mode(h/'printer_data/config/lugoware-xy.js'),0o600)
