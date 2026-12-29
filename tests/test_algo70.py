import asyncio, unittest, os
from unittest.mock import AsyncMock,Mock,patch
import test_aux_drop_hold as heat, test_mainsail_xy as web, test_contact_resume as contact

class Timing(unittest.TestCase):
    def waiting(self):
        f=heat.DropTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.trigger()
        f.step(49)
        f.lock.test=lambda:True
        f.step(2)
        return f

    def test_busy_then_clear(self):
        f=self.waiting()
        self.assertFalse(f.v.shutdown)
        self.assertTrue(f.v.pause.is_paused)
        f.lock.test=lambda:False
        f.step(1)
        self.assertEqual(f.h.phase,'inspection')
        f.v.pause.cmd_RESUME.assert_not_called()

    def test_busy_timeout(self):
        f=self.waiting()
        f.step(4)
        self.assertTrue(f.v.shutdown)

    def test_busy_motion(self):
        f=self.waiting()
        f.h.sd.file_position+=1
        f.step(1)
        self.assertTrue(f.v.shutdown)

    def test_manual_failure(self):
        f=contact.Manual()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.failure='prime'
        with self.assertRaises(RuntimeError): f.resume()
        self.assertTrue(f.f.h.service_required)
        self.assertFalse(f.rec.available())
        self.assertTrue(f.rec.record['unsafe_replay'])
        f.v.pause.cmd_RESUME.assert_not_called()

class Web(unittest.IsolatedAsyncioTestCase):
    async def test_end(self):
        f=web.Tests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for state in ('complete','cancelled'):
            f.data['virtual_sdcard']['file_path']=None
            f.data.update(print_stats={'state':state},idle_timeout={'state':'Ready'},motion_report={'live_velocity':0,'live_extruder_velocity':0})
            self.assertFalse((await f.xy.status(f.r))['blocked'])
            f.data['motion_report']['live_velocity']=1
            self.assertTrue((await f.xy.status(f.r))['blocked'])
            f.data['motion_report']['live_velocity']=0
            f.data['idle_timeout']['state']='Printing'
            self.assertTrue((await f.xy.status(f.r))['blocked'])

    async def test_timeout_reaps_status_only(self):
        f=web.Tests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for op in ('status','start','stop'):
            proc=Mock(returncode=None)
            proc.communicate=AsyncMock(side_effect=asyncio.TimeoutError)
            async def wait(coro,timeout):
                await coro
            proc.communicate.side_effect=[asyncio.TimeoutError(),(b'',None)]
            with patch.object(asyncio,'create_subprocess_exec',AsyncMock(return_value=proc)), patch.object(asyncio,'wait_for',wait):
                with self.assertRaises(ValueError):
                    await web.XY.cli(f.xy,op)
                await asyncio.sleep(0)
            self.assertEqual(proc.kill.call_count,int(op=='status'))

class Command(unittest.TestCase):
    def test_expired(self):
        import test_xy_web_races as races
        f=races.Races()
        f.setUp()
        self.addCleanup(f.doCleanups)
        import time
        f.n['time']=time
        (f.root/'live').touch()
        with patch.dict(os.environ,LUGO_WEB_START='live',LUGO_XY_LAUNCH_BEFORE='0'):
            self.assertEqual(f.start()['state'],'stopped')
            f.launch.assert_not_called()

    def test_queries(self):
        import ast
        src=web.M/'toolhead_variant/xy/common/xy151.py'
        ns=dict(TOOLS=['T1','T2','T3','T4'],route=Mock(),check_motion=Mock())
        fn=next(n for n in ast.parse(src.read_bytes()).body if getattr(n,'name','')=='available')
        exec(compile(ast.Module([fn],[]),'query','exec'),ns)
        d=Mock()
        d.rpc.return_value=[{'status':{'configfile':{}}}]
        self.assertEqual(ns['available'](d),ns['TOOLS'])
        d.rpc.assert_called_once()
        self.assertEqual(len(d.rpc.call_args.kwargs['objects']),10)
        self.assertEqual(ns['route'].call_count,4)

    def test_terminal_job(self):
        import ast
        for model in ('compact','wide'):
            src=web.M/'toolhead_variant/xy'/model/'device.py'
            ns={}
            fn=next(n for n in ast.parse(src.read_bytes()).body if getattr(n,'name','')=='calibration_job')
            exec(compile(ast.Module([fn],[]),'job','exec'),ns)
            for job in ('cancelled','complete','paused','printing','error'):
                s=dict(print_stats=dict(state=job),virtual_sdcard=dict(file_path=None,is_active=False),pause_resume=dict(is_paused=False))
                self.assertEqual(ns['calibration_job'](s),job in ('cancelled','complete'))
                for key,v in [('file_path','test.gcode'),('is_active',True)]:
                    s['virtual_sdcard']=dict(file_path=None,is_active=False)
                    s['virtual_sdcard'][key]=v
                    self.assertFalse(ns['calibration_job'](s))

    def test_all_terminal_preflight_guards(self):
        import ast
        from types import SimpleNamespace as N
        src=web.M/'toolhead_variant/xy/common/xy151.py'
        ns=dict(ROOT=Mock(),DIRTY=Mock(),policy=N(AUXILIARY=False),calibration_temperatures_ok=Mock(return_value=False))
        ns['ROOT']=unittest.mock.MagicMock()
        (ns['ROOT']/'fault.json').exists.return_value=False
        ns['DIRTY'].exists.return_value=False
        fn=next(n for n in ast.parse(src.read_bytes()).body if getattr(n,'name','')=='preflight')
        exec(compile(ast.Module([fn],[]),'preflight','exec'),ns)
        for job in ('complete','cancelled'):
            for changed in ({},{'motion_report':{'live_velocity':.1}},
                            {'virtual_sdcard':dict(file_path='pending',is_active=False)},
                            {'pause_resume':dict(is_paused=True)},{'idle_timeout':dict(state='Printing')}):
                d=Mock(heaters=[])
                s=dict(print_stats=dict(state=job),webhooks=dict(state='ready'),
                    motion_report=dict(live_velocity=0,live_extruder_velocity=0),
                    virtual_sdcard=dict(file_path=None,is_active=False),
                    pause_resume=dict(is_paused=False),idle_timeout=dict(state='Ready'))
                s.update(changed)
                d.query.return_value=s
                ns['calibration_temperatures_ok'].reset_mock()
                with self.assertRaises(ValueError):
                    ns['preflight'](d,allow_home=True)
                self.assertEqual(ns['calibration_temperatures_ok'].called,not changed)
                d.gc.assert_not_called()
