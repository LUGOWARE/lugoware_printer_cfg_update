import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from types import SimpleNamespace as N

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'maintenance'))
import usb_setup as u
import service_dfu as d


class Setup(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.rule=self.root/'69-lugoware-stm32-dfu.rules'
        self.board=dict(device='/dev/serial/by-id/usb-Klipper_stm32g0b1xx_12345-if00',port='1-1',action='flash')
        self.commands=[]
        self.groups={'dialout','plugdev'}
        self.members=self.groups.copy()
        self.ok=True
        def command(args,**kw):
            self.commands.append(args)
            if 'usermod' in args:self.members.update(args[-2].split(','))
            if 'groupadd' in args:self.groups.add(args[-1])
            if 'apt-get' in args and 'install' in args:self.ok=True
            if 'install' in args and 'apt-get' not in args:self.rule.write_bytes(Path(args[-2]).read_bytes())
        for key,val in dict(run=command,member=lambda user,g:g in self.members,exists=lambda g:g in self.groups,
                            dfu_ok=lambda:self.ok,active=lambda:True,tty_ok=lambda device:True,
                            rules=lambda:[self.root/'60-dfu-util.rules'],EXTRA=self.rule,account=lambda:'biqu',
                            check_port=Mock()).items():
            ctx=patch.object(u,key,val)
            ctx.start();self.addCleanup(ctx.stop)
        ctx=patch.object(u.shutil,'which',return_value='/usr/bin/udevadm')
        ctx.start();self.addCleanup(ctx.stop)
        self.rule.write_text(u.RULE)

    def test_healthy(self):
        for serial in ('12345','LUGOLABS'):
            u.setup(dict(self.board,serial=serial))
        self.assertFalse(self.commands)

    def test_recover_and_repeat(self):
        self.groups.clear();self.members.clear();self.ok=False
        self.rule.unlink()
        u.setup(self.board)
        self.assertEqual(self.members,{'dialout','plugdev'})
        self.assertTrue(d.permitted([self.rule],True))
        self.assertTrue(any('dfu-util' in a and '--no-remove' in a for a in self.commands))
        self.assertTrue(any('--reload-rules' in a for a in self.commands))
        self.assertFalse(any('trigger' in a or 'restart' in a for a in self.commands))
        self.commands.clear()
        u.setup(self.board)
        self.assertEqual(self.commands,[])

    def test_stock_and_mask(self):
        self.rule.unlink()
        stock=self.root/'60-dfu-util.rules'
        stock.write_text('ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", ATTRS{idProduct}=="df11", MODE="664", GROUP="plugdev"')
        u.setup(self.board)
        self.assertFalse(self.commands)
        stock.write_text('')
        with self.assertRaises(RuntimeError):u.setup(self.board)
        self.assertFalse(self.commands)

    def test_preserve_custom(self):
        self.rule.write_text('custom')
        with self.assertRaises(RuntimeError):u.setup(self.board)
        self.assertEqual(self.rule.read_text(),'custom')
        self.assertFalse(self.commands)

    def test_missing_membership_only(self):
        self.members.remove('plugdev')
        u.setup(self.board)
        self.assertEqual(self.commands,[['sudo','usermod','-aG','plugdev','biqu']])

    def test_service_denied(self):
        with patch.dict(u.os.environ,{'LUGOWARE_SYSTEM_ONLY':'1'}):
            with self.assertRaises(RuntimeError):u.setup(self.board)
        self.assertFalse(self.commands)

    def test_failure_policy(self):
        with patch.object(u,'setup',side_effect=RuntimeError('unavailable')):
            with self.assertRaises(RuntimeError):u.prepare(self.board)
            u.prepare(dict(self.board,action='keep'))
            u.prepare(dict(self.board,action='skip'))

    def test_no_swallowing_wrong_board(self):
        u.check_port.side_effect=RuntimeError('changed device')
        with self.assertRaisesRegex(RuntimeError,'changed device'):u.prepare(dict(self.board,action='skip'))
        self.assertFalse(self.commands)

    def test_fresh_session(self):
        with patch.object(u,'tty_ok',return_value=False):
            u.prepare(self.board)
        self.assertEqual([a[-2] for a in self.commands],['-r','-w'])
        self.assertTrue(all(a[1:3]==['-u','biqu'] for a in self.commands))

    def test_missing_udev(self):
        with patch.object(u,'active',side_effect=[False,True]):
            u.prepare(self.board)
        self.assertEqual(self.commands,[['sudo','systemctl','start','systemd-udevd.service']])

    def test_apt_recovery(self):
        import subprocess
        with patch.object(u,'run',side_effect=[subprocess.CalledProcessError(1,'apt-get'),None,None]) as run,patch.object(Path,'read_text',return_value='VERSION_CODENAME=bullseye'):
            u.packages(['dfu-util'])
            self.assertEqual(run.call_count,3)
            self.assertEqual(run.call_args_list[1].args[0][-1],'update')
            self.assertIn('Dir::Etc::sourceparts=-',run.call_args.args[0])
            self.assertIn('--no-remove',run.call_args.args[0])

    def test_order(self):
        text=(ROOT/'install.sh').read_text(encoding='utf8')
        m8=(ROOT/'maintenance/m8p_runtime.py').exists()
        order=['check_idle.py"', 'm8p_runtime.py" prepare' if m8 else 'firmware_action.py"',
               'usb_setup.py"', 'split_config.py"' if m8 else 'upgrade_klipper.py" 2>']
        positions=[text.index(key) for key in order]
        self.assertEqual(positions,sorted(positions))
        if not m8:
            self.assertIn('if (( ! SYSTEM_ONLY )); then',text[positions[1]:positions[2]])
