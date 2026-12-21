import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'maintenance'))
import service_dfu as d

class ServiceDFU(unittest.TestCase):
    def test_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            rule=Path(tmp)/'60-dfu-util.rules'
            rule.write_text('ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="df11", MODE="664", GROUP="plugdev"')
            self.assertTrue(d.permitted([rule],True))
            self.assertFalse(d.permitted([rule],False))
            self.assertFalse(d.permitted([rule.parent/'other',rule],False))
            rule.write_text('# '+rule.read_text())
            self.assertFalse(d.permitted([rule],True))

    def test_dfu(self):
        port='5-1.1'
        listing='Found DFU: [0483:df11] ver=2200, devnum=5, cfg=1, intf=0, path="5-1.1", alt=0, name="@Internal Flash /0x08000000/"'
        for chip,offset in [('stm32g0b1xx','0x08002000'),('stm32h723xx','0x08020000')]:
            with patch.object(d,'probe',side_effect=[False,True,True]),patch.object(d.time,'sleep'),patch.object(d.subprocess,'run') as run:
                run.return_value.stdout=listing
                run.return_value.returncode=0
                d.transfer(port,chip,'image.bin')
                args=run.call_args.args[0]
                self.assertEqual(args[0],'dfu-util')
                self.assertEqual(args[args.index('-p')+1],port)
                self.assertIn(offset+':leave',args)
                self.assertEqual(run.call_count,2)
            for bad in [listing.replace(port,'5-1.12'),listing.replace('alt=0','alt=1'),listing.replace('df11','df12'),listing+'\n'+listing]:
                with patch.object(d,'probe',return_value=True),patch.object(d.time,'sleep'),patch.object(d.subprocess,'run') as run:
                    run.return_value.stdout=bad
                    run.return_value.returncode=0
                    with self.assertRaises(RuntimeError):d.transfer(port,chip,'image.bin')
                    self.assertTrue(all('-D' not in c.args[0] for c in run.call_args_list))
            with patch.object(d,'probe',return_value=True),patch.object(d.subprocess,'run') as run:
                from subprocess import CompletedProcess
                run.side_effect=[CompletedProcess([],0,listing),CompletedProcess([],1,'Erasing failed')]
                with self.assertRaises(RuntimeError):d.transfer(port,chip,'image.bin')
                self.assertEqual(run.call_count,2)

    def test_denied(self):
        with patch.object(d,'probe',return_value=False),patch.object(d.time,'sleep'),patch.object(d.subprocess,'run') as run:
            with self.assertRaises(RuntimeError):d.transfer('5-1.1','stm32g0b1xx','image.bin')
            run.assert_not_called()

    def test_conversion_checks_real_payload_and_klipper_state(self):
        import usb_identity as u
        import subprocess
        chip='stm32h723xx' if (Path(d.__file__).parent/'m8p_runtime.py').exists() else 'stm32g0b1xx'
        plan=dict(chip=chip,port='5-1.1',action='flash',serial='12345',device=u.address(chip,'12345'),current='old')
        with patch.dict(d.os.environ,{'LUGOWARE_SYSTEM_ONLY':'1'}),patch.object(d,'preflight'),patch.object(u,'configured',return_value='old'),patch.object(u,'check_port'),patch.object(d,'enter') as enter,patch.object(d,'transfer') as write,patch.object(subprocess,'check_output',return_value='active') as state:
            with self.assertRaises(RuntimeError):d.convert(plan,chip)
            enter.assert_not_called()
            state.return_value='inactive'
            with self.assertRaises(ValueError):d.convert(dict(plan,serial='LUGOLABS'),chip)
            enter.assert_not_called()
            d.convert(plan,chip)
            enter.assert_called_once_with(plan['device'])
            write.assert_called_once_with(plan['port'],chip,Path(d.__file__).resolve().parents[1]/'firmware/firmware.bin')

    def test_old_m5p_verified_transfer(self):
        import usb_identity as u
        import subprocess
        from verify_firmware import inspect
        binary = Path(d.__file__).resolve().parents[1]/'firmware/firmware.bin'
        chip = 'stm32g0b1xx'
        dev = u.address(chip,'LUGOLABS')
        plan = dict(chip=chip, port='5-1.1', action='flash', serial='LUGOLABS',
                    current=dev, target=dev, device=dev, previous_version='v0.12.0-249-ga19d64fe',
                    target_version=inspect(binary.read_bytes())['version'])
        with patch.dict(d.os.environ,{'LUGOWARE_SYSTEM_ONLY':'1'}), patch.object(d,'preflight'), \
             patch.object(u,'configured',return_value=dev), patch.object(u,'check_port'), \
             patch.object(d,'enter') as enter, patch.object(d,'transfer') as write, \
             patch.object(subprocess,'check_output',return_value='inactive'):
            for change in (dict(previous_version=plan['target_version']), dict(current='wrong'),
                           dict(target_version='v0.14.0'), dict(serial='UNKNOWN')):
                with self.assertRaises(ValueError):
                    d.convert(dict(plan,**change),chip)
            enter.assert_not_called()
            d.convert(plan,chip)
            enter.assert_called_once_with(dev)
            write.assert_called_once_with('5-1.1',chip,binary)

    def test_preflight_cb2(self):
        import types
        fake=types.SimpleNamespace(getgrnam=lambda name:types.SimpleNamespace(gr_gid=46))
        with patch.dict(sys.modules,{'grp':fake}),patch.object(d.os,'getgroups',return_value=[46],create=True),patch.object(d.os,'getegid',return_value=1000,create=True),patch.object(d.os,'access',return_value=True),patch.object(d,'permitted',side_effect=lambda paths,member:member),patch.object(d.shutil,'which',return_value='dfu-util'),patch.object(Path,'is_socket',return_value=True),patch.object(Path,'read_text',side_effect=['1d50','614e']),patch.object(d.subprocess,'run') as run:
            board=dict(serial='12345',port='5-1.1',device='verified')
            d.preflight(board)
            run.assert_called_once()
            with patch.object(d.os,'getgroups',return_value=[]):
                with self.assertRaises(ValueError):d.preflight(board)

    def test_worker_entry(self):
        root=Path(d.__file__).resolve().parents[1]
        script=(root/'maintenance/flash_firmware.sh').read_text(encoding='utf8')
        keys=['usb_identity.py" before','LUGOWARE_SYSTEM_ONLY','service_dfu.py" "$1" stm32g0b1xx','exit 0','run_flash.py']
        positions=[script.index(k) for k in keys]
        self.assertEqual(positions,sorted(positions))
