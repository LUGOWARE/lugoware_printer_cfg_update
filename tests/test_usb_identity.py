from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'maintenance'))
import usb_identity as u


class Identity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root/'printer.cfg'
        self.chip = 'stm32g0b1xx'
        self.old = u.address(self.chip, '12345')
        self.new = u.address(self.chip, 'LUGOLABS')
        self.body = '[mcu CB2]\nserial: /tmp/klipper_host_mcu\n[mcu] # primary\nserial = '+self.old+' # board\nrestart_method: command\n#*# SAVE_CONFIG\n'
        self.cfg.write_text(self.body)
        self.d = dict(device=self.old, port='1-1.3', serial='12345')

    def plan(self, action='skip', devices=None, ready=True):
        with patch.object(u,'devices', return_value=[self.d] if devices is None else devices):
            return u.plan(self.root, self.chip, action, ready)

    def test_preserve(self):
        for act in ('skip','keep','flash'):
            self.assertEqual(self.plan(act)['action'], 'flash')
        self.assertEqual(self.plan()['action'],'flash')
        self.d.update(device=self.new,serial='LUGOLABS')
        self.cfg.write_text(self.body.replace(self.old,self.new))
        self.assertEqual(self.plan()['action'],'skip')

    def test_restricted_service_stops_before_dfu(self):
        with patch.dict(u.os.environ, {'LUGOWARE_SYSTEM_ONLY':'1'}):
            with patch.object(u,'preflight',create=True,side_effect=ValueError('USB access')):
                with self.assertRaisesRegex(ValueError, 'USB access'):
                    self.plan()
            self.d.update(device=self.new,serial='LUGOLABS')
            self.assertEqual(self.plan('flash',ready=False)['action'],'keep')

    def test_no_change_after_failed_conversion(self):
        p = self.plan()
        with patch.object(u,'devices',return_value=[self.d]), patch('time.sleep'):
            with self.assertRaises(RuntimeError):
                u.finish(p,self.root,self.root)
        self.assertEqual(self.cfg.read_text(),self.body)

    def test_ambiguous(self):
        for matches in ([],[self.d,self.d]):
            with self.assertRaises(ValueError):
                self.plan(devices=matches)
        self.cfg.write_text(self.body+'\n[mcu]\nserial: other\n')
        with self.assertRaises(ValueError):self.plan()

    def test_rebind_and_repeat(self):
        self.d.update(device=self.new,serial='LUGOLABS')
        p=self.plan('flash',ready=False)
        self.assertEqual(p['action'],'keep')
        with patch.object(u,'devices',return_value=[self.d]):
            u.finish(p,self.root,self.root)
            self.assertEqual(self.cfg.read_text(),self.body.replace(self.old,self.new))
            u.finish(self.plan(),self.root,self.root)
        self.assertEqual((self.root/'printer.before-serial.cfg').read_text(),self.body)

    def test_wrong_port_and_missing(self):
        p=self.plan('flash')
        new=dict(self.d,serial='LUGOLABS',device=self.new)
        with patch.object(u,'devices',return_value=[dict(new,port='2-1')]),patch('time.sleep'):
            with self.assertRaises(RuntimeError):u.finish(p,self.root,self.root)
        self.assertEqual(self.cfg.read_text(),self.body)
        with patch.object(u,'devices',side_effect=[[],[new]]),patch('time.sleep'):
            u.finish(p,self.root,self.root)
        self.assertEqual(self.cfg.read_text(),self.body.replace(self.old,self.new))

    def test_factory_replacement(self):
        self.cfg.write_text(self.body.replace(self.old,self.new))
        self.assertEqual(self.plan('flash',ready=False)['action'],'flash')
        with self.assertRaises(ValueError):self.plan()
        self.cfg.write_text(self.body.replace(self.old,'/dev/serial/by-id/unrelated'))
        with self.assertRaises(ValueError):self.plan(ready=False)

    def test_config_race(self):
        p=self.plan('flash')
        self.cfg.write_text(self.body.replace(self.old,'/dev/ttyS1'))
        with patch.object(u,'devices',return_value=[dict(self.d,serial='LUGOLABS',device=self.new)]):
            with self.assertRaises(ValueError):u.finish(p,self.root,self.root)

    def test_wrong_chip(self):
        for chip in ['stm32g0b1xx','stm32h723xx']:
            self.chip=chip
            self.cfg.write_text(self.body.replace(self.old,u.address(chip,'12345')))
            self.d.update(device=u.address(chip,'12345'))
            self.assertEqual(self.plan()['action'],'flash')
            self.chip='stm32f103xx'
            with self.assertRaises(ValueError):self.plan()

    def test_physical_usb_discovery(self):
        # Synthetic sysfs layout with a real parent tree and simulated device nodes.
        for i in (1,2):
            port='1-1.'+str(i)
            node=self.root/port
            leaf=node/'interface'
            leaf.mkdir(parents=True)
            for key,value in [('idVendor','1d50'),('manufacturer','Klipper'),('product',self.chip),('serial','12345')]:
                (node/key).write_text(value+'\n')
            tty=self.root/('ttyACM'+str(i))
            tty.mkdir()
            resolved=Path.resolve
            def resolve(path,*a,**kw):
                if str(path).replace('\\','/')==self.old:
                    return tty
                if path.name=='device':
                    return self.root/('1-1.'+path.parent.name[-1])/'interface'
                return resolved(path,*a,**kw)
            with patch.object(Path,'resolve',resolve),patch.object(Path,'is_char_device',return_value=True):
                if i==1:
                    self.assertEqual(u.devices(self.chip,self.root)[0]['port'],port)
                    self.assertFalse(u.devices('stm32h723xx',self.root))
                else:
                    with self.assertRaises(RuntimeError):u.devices(self.chip,self.root)

    def test_missing_identity_and_failure_before_replace(self):
        for bad in ('[mcu CB2]\nserial: /tmp/klipper_host_mcu\n','[mcu]\ncanbus_uuid: abc\n',
                    '[mcu]\nserial: a\nserial: b\n'):
            with self.assertRaises(ValueError):u.locate(bad)
        p=self.plan('flash')
        with patch.object(u,'devices',return_value=[dict(self.d,serial='LUGOLABS',device=self.new)]), \
                patch.object(u.os,'replace',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):u.finish(p,self.root,self.root)
        self.assertEqual(self.cfg.read_text(),self.body)

    def test_nonstandard_working_board_and_override(self):
        self.d.update(serial='ABC',device=u.address(self.chip,'ABC'))
        self.cfg.write_text(self.body.replace(self.old,self.d['device']))
        self.assertEqual(self.plan('keep')['action'],'keep')
        with self.assertRaises(ValueError):self.plan('flash')
        with patch.dict(u.os.environ,{'FLASH_DEVICE':'/dev/other'}):
            with self.assertRaises(ValueError):self.plan()

    def test_install_order(self):
        root = Path(__file__).resolve().parents[1]
        script=(root/'install.sh').read_text(encoding='utf8')
        if (root/'maintenance/m8p_runtime.py').exists():
            seq=['m8p_runtime.py" prepare','split_config.py"', 'usb_identity.py" prestop',
                 'sudo systemctl stop klipper\n','flash_m8p.sh"', 'usb_identity.py" finish',
                 'm8p_runtime.py" wait']
        else:
            self.assertLess(script.index('firmware_action.py'),script.index('upgrade_klipper.py" 2>'))
            script=(root/'maintenance/apply.sh').read_text(encoding='utf8')
            seq=['check_idle.py','firmware_action.py','usb_identity.py" prestop',
                 'sudo systemctl stop klipper\n','flash_firmware.sh"', 'usb_identity.py" finish',
                 'sudo systemctl start klipper\n','wait_ready.py','usb_identity.py" verify']
        positions=[script.index(item) for item in seq]
        self.assertEqual(positions,sorted(positions))

    def test_release_planner_and_restart(self):
        import json
        import os
        import runpy
        import check_idle
        import upgrade_klipper
        import verify_firmware
        repo = Path(__file__).resolve().parents[1]
        binary = repo/'firmware/firmware.bin'
        version = verify_firmware.inspect(binary.read_bytes())['version']
        m8 = (repo/'maintenance/m8p_runtime.py').exists()
        chip = 'stm32h723xx' if m8 else self.chip
        config = self.root/'printer_data/config'
        config.mkdir(parents=True)
        current = config/'printer.cfg'
        file = self.root/'plan.json'
        for old, live, ready, system, expected in [
            ('12345','12345',True,False,'flash'),
            ('12345','12345',True,True,'flash'),
            ('LUGOLABS','12345',False,True,'flash'),
            ('LUGOLABS','LUGOLABS',True,True,'skip'),
            ('LUGOLABS','LUGOLABS',True,False,'skip'),
            ('LUGOLABS','12345',False,False,'flash'),
            ('12345','LUGOLABS',False,False,'keep')]:
            with self.subTest(old=old, live=live, system=system):
                original = self.body.replace(self.old,u.address(chip,old))
                current.write_text(original)
                file.unlink(missing_ok=True)
                device = dict(self.d,serial=live,device=u.address(chip,live))
                info = dict(state='ready' if ready else 'error',software_version='v0.13.0-770-gce7002be',klipper_path='fake')
                mcu = dict(mcu_version=version,mcu_constants={'MCU':chip})
                def request(url):
                    return info if url=='/printer/info' else {'status':{'mcu':mcu}}
                with patch.object(u,'devices',return_value=[device]),patch.object(Path,'home',return_value=self.root), \
                     patch.dict(os.environ,{'LUGOWARE_SYSTEM_ONLY':'1' if system else ''}), \
                     patch.object(u,'preflight',create=True), patch.object(check_idle,'request',request):
                    if m8:
                        import m8p_runtime
                        with patch.object(m8p_runtime,'request',request):
                            m8p_runtime.prepare(config,file)
                    else:
                        with patch.object(upgrade_klipper,'output',return_value=upgrade_klipper.BASELINE), \
                              patch.object(sys,'argv',['firmware_action',str(binary),str(file)]):
                            for _ in range(3):
                                runpy.run_path(str(repo/'maintenance/firmware_action.py'),run_name='__main__')
                    p=json.loads(file.read_text())
                    self.assertEqual(expected,p['action'])
                    self.assertEqual(current.read_text(),original)
                    if expected=='flash':
                        device.update(serial='LUGOLABS',device=u.address(chip,'LUGOLABS'))
                    u.finish(p,config,self.root)
                    info['state']='ready'
                    if m8:
                        with patch.object(m8p_runtime,'request',request):
                            m8p_runtime.wait_ready(p)
                    else:
                        with patch.object(sys,'argv',['wait_ready','--ready-only' if expected=='keep' else str(binary)]):
                            runpy.run_path(str(repo/'maintenance/wait_ready.py'),run_name='__main__')
                    u.check_port(p, True)
                    self.assertEqual(current.read_text(),self.body.replace(self.old,device['device']))

    def test_service_old_lugolabs(self):
        import os, json, runpy, check_idle, upgrade_klipper, verify_firmware
        repo = Path(__file__).resolve().parents[1]
        binary = repo/'firmware/firmware.bin'
        expected = verify_firmware.inspect(binary.read_bytes())['version']
        config = self.root/'printer_data/config'
        config.mkdir(parents=True)
        (config/'printer.cfg').write_text(self.body.replace(self.old, self.new))
        board = dict(device=self.new, port='5-1.1', serial='LUGOLABS')
        target = self.root/'plan.json'
        mcu = dict(mcu_constants={'MCU':self.chip})
        def request(url):
            if url == '/printer/info':
                return dict(state='ready', software_version='v0.13.0-770-gce7002bed-dirty', klipper_path='fake')
            return {'status':{'mcu':mcu}}
        def prepare():
            runpy.run_path(str(repo/'maintenance/firmware_action.py'), run_name='__main__')
            return json.loads(target.read_text())
        with patch.object(u,'devices',return_value=[board]), patch.object(Path,'home',return_value=self.root), \
             patch.dict(os.environ,{'LUGOWARE_SYSTEM_ONLY':'1'}), patch.object(u,'preflight') as pre, \
             patch.object(check_idle,'request',request), patch.object(upgrade_klipper,'output',return_value=upgrade_klipper.BASELINE), \
             patch.object(sys,'argv',['firmware_action',str(binary),str(target)]):
            for version,action in [('v0.12.0-249-ga19d64fe','flash'), ('v0.13.0-700-gabcdef12','flash'),
                                   (expected,'skip'), ('v0.13.0-800-gabcde123','keep'),
                                   ('v0.12.0-1263-gce7002bed','keep'), ('v0.14.0-1-gabc1234','keep')]:
                target.unlink(missing_ok=True)
                mcu['mcu_version'] = version
                pre.reset_mock()
                for _ in range(3):
                    plan = prepare()
                    self.assertEqual(plan['action'], action, version)
                    self.assertEqual(plan['current'], plan['target'])
                self.assertEqual(pre.call_count, 3 if action=='flash' else 0)
            target.unlink()
            mcu['mcu_version'] = 'v0.12.0-249-ga19d64fe'
            pre.side_effect = ValueError('USB access')
            with self.assertRaisesRegex(ValueError, 'USB access'):
                prepare()
            self.assertFalse(target.exists())
            pre.side_effect = None
            prepare()
            board['port'] = '5-1.2'
            with self.assertRaisesRegex(ValueError, 'USB MCU changed'):
                prepare()

    def test_factory_only_service(self):
        with patch.dict(u.os.environ, {'LUGOWARE_SYSTEM_ONLY':'1'}), patch.object(u,'preflight',create=True) as pre:
            self.assertEqual(self.plan()['action'],'flash')
            pre.assert_called_once()
            self.d.update(device=self.new,serial='LUGOLABS')
            self.cfg.write_text(self.body.replace(self.old,self.new))
            self.assertEqual(self.plan()['action'],'skip')
            self.assertEqual(self.plan('flash')['action'],'keep')
            pre.assert_called_once()
