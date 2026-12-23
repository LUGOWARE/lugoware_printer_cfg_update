import asyncio, tempfile, unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock
import sys
M = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(M))
import install_mainsail_xy as build
from xy_web.lugoware_xy import XY, TOOL, SENSOR, AUX, motors


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.unit = self.root/'xy_unit.py'
        self.unit.write_text("MODEL='W'\nAUXILIARY=True\n")
        self.server = Mock()
        self.server.error.side_effect = lambda msg, code: ValueError(msg)
        self.xy = XY(self.server, self.root)
        self.data = {
            'print_stats':dict(state='standby'), 'webhooks':dict(state='ready'),
            'virtual_sdcard':dict(is_active=False), 'pause_resume':dict(is_paused=False),
            'flex_xy_guard':dict(state='needs_calibration'),
            TOOL:dict(active_tool=-1, changing=0), SENSOR:dict(filament_detected=False,state='disconnected',sensor_connected=False),
            'extruder':dict(target=0, temperature=25),'heater_bed':dict(target=0, temperature=24),
            AUX:dict(target=0,temperature=None,power=0,reconnect_pending=False,sensor_state='disconnected'),
            **{n:dict(run_current=2.49,hold_current=1.48) for n in motors}}
        self.api = self.server.lookup_component.return_value
        self.api.query_objects = AsyncMock(return_value=self.data)
        self.xy.cli = AsyncMock(return_value=dict(state='ready',enabled=True,available_tools=['T1','T3']))
        self.r = Mock()
        self.r.get_ip_address.return_value='local'
        self.r.get_args.return_value=dict(tool='T1', confirmed=True)

    async def prepare(self):
        result = await self.xy.prepare(self.r)
        self.r.get_args.return_value.update(token=result['token'])

    async def test_passive(self):
        for model in 'MLW':
            self.unit.write_text(f"MODEL='{model}'\nAUXILIARY=False\n")
            self.data.pop(AUX,None)
            self.assertEqual((await self.xy.status(self.r))['model'],model)
        self.xy.cli.assert_not_called()

    async def test_invalid(self):
        for obj,key,v in [('webhooks','state','shutdown'),('print_stats','state','printing'),
                          ('virtual_sdcard','is_active',True),('pause_resume','is_paused',True),
                          (TOOL,'changing',1),(TOOL,'active_tool',1),(SENSOR,'filament_detected',True),
                          ('flex_xy_guard','state','monitoring'),('flex_xy_guard','state','observe_only'),
                          ('extruder','temperature',80),('heater_bed','temperature',50),
                          (SENSOR,'state','checking'),(SENSOR,'sensor_connected',True),('extruder','target',210),(AUX,'power',.1),(AUX,'reconnect_pending',True)]:
            old=self.data[obj][key]
            self.data[obj][key]=v
            with self.subTest(obj=obj,key=key), self.assertRaises(ValueError):
                await self.prepare()
            self.data[obj][key]=old
        self.xy.cli.assert_not_called()

    async def test_return_and_replay(self):
        await self.prepare()
        await self.xy.start(self.r)
        self.xy.cli.assert_awaited_with('start','--tool','T1','--return-to-origin')
        with self.assertRaises(ValueError): await self.xy.start(self.r)

    async def test_mounted(self):
        self.data[TOOL]['active_tool']=0
        self.data[SENSOR].update(filament_detected=True,state='connected',sensor_connected=True)
        self.data[AUX].update(sensor_state='connected',temperature=20)
        self.xy.cli.return_value.update(mounted=True,confirm_slot=False,available_tools=[],groups={'장착 툴':'T1'})
        await self.prepare()
        await self.xy.start(self.r)
        self.xy.cli.assert_awaited_with('start','--mounted','T1')

    async def test_recheck(self):
        await self.prepare()
        self.data['heater_bed']['target']=60
        with self.assertRaises(ValueError): await self.xy.start(self.r)
        self.xy.cli.assert_awaited_once_with('status')

    async def test_routes(self):
        for t in ('T1;G28','T0','T2','T5',None):
            self.r.get_args.return_value['tool']=t
            with self.assertRaises(ValueError): await self.prepare()

    async def test_confirmation(self):
        for key,value in [('confirmed',1),('token','fake'),('tool','T3')]:
            self.r.get_args.return_value=dict(tool='T1',confirmed=True)
            await self.prepare()
            self.r.get_args.return_value[key]=value
            with self.assertRaises(ValueError): await self.xy.start(self.r)

    async def test_busy_and_stop(self):
        self.xy.busy=lambda:True
        (self.root/'status.json').write_text('{"state":"measuring","progress":37}')
        self.assertEqual((await self.xy.status(self.r))['job']['progress'],37)
        with self.assertRaises(ValueError): await self.prepare()
        await self.xy.stop(self.r)
        self.xy.cli.assert_awaited_once_with('stop')

    async def test_no_double_start(self):
        await self.prepare()
        res=await asyncio.gather(self.xy.start(self.r),self.xy.start(self.r),return_exceptions=True)
        self.assertEqual(sum(isinstance(x,ValueError) for x in res),1)
        self.assertEqual(self.xy.cli.await_count,2)

    async def test_expiry(self):
        await self.prepare()
        self.xy.ticket=(*self.xy.ticket[:2],0)
        with self.assertRaises(ValueError): await self.xy.start(self.r)

    async def test_engine_cooldown(self):
        import os
        path=self.root/'status.json'
        path.write_text('{"state":"done"}')
        with self.assertRaises(ValueError): await self.prepare()
        os.utime(path,(100,100))
        await self.prepare()

    async def test_other_client(self):
        await self.prepare()
        self.r.get_ip_address.return_value='different'
        with self.assertRaises(ValueError): await self.xy.start(self.r)

    async def test_abandoned_or_invalid_job(self):
        for raw in ('{"state":"measuring"}','{','{}'):
            (self.root/'status.json').write_text(raw)
            with self.subTest(raw=raw),self.assertRaises(ValueError): await self.prepare()

    async def test_profile_preserved(self):
        path=self.root/'xy_motor_calibration_shared.json'
        path.write_bytes(b'unchanged')
        for file in ['restore_required.json','fault.json','recovery-pending.json','xy_motor_calibration_shared.pending']:
            (self.root/file).touch()
            with self.assertRaises(ValueError): await self.prepare()
            (self.root/file).unlink()
        await self.xy.report(self.r)
        self.assertEqual(path.read_bytes(),b'unchanged')

    async def test_held_lock(self):
        import sys
        from unittest.mock import patch
        (self.root/'run.lock').touch()
        module=Mock(LOCK_SH=1,LOCK_NB=4)
        with patch.dict(sys.modules,fcntl=module):
            module.flock.side_effect=BlockingIOError()
            self.assertTrue(self.xy.busy())
            module.flock.side_effect=None
            self.assertFalse(self.xy.busy())

    async def test_failed_or_recently_finished_preflight(self):
        for state in ('blocked','done','stopped','error','measuring'):
            self.xy.cli.return_value.update(state=state,enabled=False)
            with self.assertRaises(ValueError): await self.prepare()

    async def test_variants(self):
        for model in 'MLW':
            for aux in (False,True):
                self.unit.write_text(f"MODEL='{model}'\nAUXILIARY={aux}\n")
                for slot in range(-1,4):
                    on=slot>=0
                    link='connected' if on else 'disconnected'
                    self.data[SENSOR].update(filament_detected=on,state=link,sensor_connected=on)
                    self.data[AUX].update(sensor_state=link,temperature=20 if on else None)
                    self.data[TOOL]['active_tool']=slot
                    name='T'+str(slot+1) if on else 'T3'
                    self.xy.cli.return_value.update(mounted=on,groups={'장착 툴':name})
                    self.r.get_args.return_value=dict(tool=name,confirmed=True)
                    await self.prepare()
                    query=self.api.query_objects.await_args.args[0]
                    self.assertEqual(AUX in query,aux)
                    self.assertEqual('sensor_connected' in query[SENSOR],aux)
                    await self.xy.start(self.r)
                    expected=('--mounted',name) if on else ('--tool',name,'--return-to-origin')
                    self.xy.cli.assert_awaited_with('start',*expected)

    async def test_stop_during_prepare(self):
        async def cancel(*args):
            if args==('status',):
                await self.xy.stop(self.r)
                return dict(state='ready',enabled=True,available_tools=['T1'])
        self.xy.cli.side_effect=cancel
        with self.assertRaises(ValueError):
            await self.prepare()
        self.assertIsNone(self.xy.ticket)

    def test_install_restore(self):
        from install_toolhead_variant import commit,restore
        h=self.root
        folder=h/'mainsail'
        cfg=h/'printer_data/config/moonraker.conf'
        root=h/'flex_xy151'
        self.assertEqual(build.plan(h,folder),{})
        for p in (folder,cfg.parent,root):
            p.mkdir(parents=True)
        index=folder/'index.html'
        html='<body><script src="./lugoware-mesh.js"></script></body>'
        index.write_text(html)
        cfg.write_bytes(b'[server]\nport: 7125\n')
        with self.assertRaises(ValueError):
            build.plan(h,folder)
        for n in ('xy151.py','xy_unit.py'):
            (root/n).touch()
        first=build.plan(h,folder)
        commit(first,h/'backup')
        self.assertEqual(first,build.plan(h,folder))
        self.assertIn('lugoware-mesh.js',index.read_text())
        self.assertEqual((folder/'lugoware-xy.js').read_bytes(),build.bundle())
        self.assertEqual(cfg.read_text().count('[lugoware_xy]'),1)
        restore(h/'backup')
        self.assertEqual(cfg.read_bytes(),b'[server]\nport: 7125\n')
        self.assertEqual(index.read_text(),html)
        self.assertFalse((folder/'lugoware-xy.js').exists())

    def test_staging(self):
        files=build.stage('<body>abc</body>','[server]\nport: 7125\n')
        self.assertEqual(build.stage(*files),files)
        self.assertIn('port: 7125',files[1])
        self.assertEqual(files[0].count('lugoware-xy.js'),1)
        self.assertEqual(files[1].count('[lugoware_xy]'),1)

    async def test_mounted_changed_during_prepare(self):
        self.data[TOOL]['active_tool']=0
        self.data[SENSOR].update(filament_detected=True,state='connected',sensor_connected=True)
        self.data[AUX].update(sensor_state='connected',temperature=20)
        self.xy.cli.return_value.update(mounted=True,groups={'장착 툴':'T2'})
        with self.assertRaises(ValueError): await self.prepare()

    async def test_stop_in_start_preflight(self):
        await self.prepare()
        async def race(command,*args):
            if command=='start':
                marker=self.root/self.xy.pending_start
                self.assertTrue(marker.is_file())
                await self.xy.stop(self.r)
                self.assertFalse(marker.exists())
            return dict(state='stopped')
        self.xy.cli.side_effect=race
        await self.xy.start(self.r)
        self.assertIsNone(self.xy.pending_start)
        self.assertEqual(list(self.root.glob('.web-start-*')),[])

    async def test_stop_from_other_client_after_prepare(self):
        await self.prepare()
        (self.root/'stop.epoch').write_text('changed')
        with self.assertRaises(ValueError):
            await self.xy.start(self.r)
        self.xy.cli.assert_awaited_once_with('status')

    async def test_new_launch_requires_own_ack(self):
        import json
        from unittest.mock import patch
        self.xy.launch_epoch='previous'
        self.xy.pending_start='unique'
        for state,identity,tool in [('done','fresh','T1'),('starting','old','T1'),
                                    ('starting','fresh','T2'),('starting','fresh','T1')]:
            async def spawn(*a,**kw):
                env=kw['env']
                self.assertEqual(env['FLEX_XY_EPOCH'],'previous')
                data=dict(state=state,start_id=env['LUGO_WEB_START'] if identity=='fresh' else identity,
                          target_tool=tool)
                return Mock(returncode=0,communicate=AsyncMock(return_value=(json.dumps(data),None)))
            with patch.object(asyncio,'create_subprocess_exec',spawn):
                cli=XY.cli(self.xy,'start','--mounted','T1')
                if state=='starting' and identity=='fresh' and tool=='T1':
                    self.assertEqual((await cli)['state'],'starting')
                else:
                    with self.assertRaises(ValueError):
                        await cli

    async def test_all_tools(self):
        self.xy.cli.return_value.update(available_tools=['T1','T2','T3','T4'])
        for t in ('T1','T2','T3','T4'):
            self.r.get_args.return_value=dict(tool=t,confirmed=True)
            await self.prepare()
            await self.xy.start(self.r)
            self.xy.cli.assert_awaited_with('start','--tool',t,'--return-to-origin')


if __name__=='__main__':
    unittest.main()
