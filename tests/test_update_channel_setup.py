import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from update_channel_setup import git_tracking, repair_units, service_units, verify_units


class UpdateChannelSetupTests(unittest.TestCase):
    def git(self, repo, *args):
        result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_company_style_repository_keeps_pinned_head_and_gains_upstream(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root = Path(tmp)
            upstream = root / 'official'
            upstream.mkdir()
            self.git(upstream, 'init', '-b', 'main')
            for version in ('old', 'new'):
                (upstream / 'version').write_text(version)
                self.git(upstream, 'add', 'version')
                self.git(upstream, '-c', 'user.name=Test', '-c', 'user.email=test@example.org',
                         'commit', '-m', version)
            old = self.git(upstream, 'rev-parse', 'HEAD^')
            latest = self.git(upstream, 'rev-parse', 'HEAD')
            for branch in ('main', 'FLEX4_W'):
                with self.subTest(branch=branch):
                    if branch != 'main':
                        self.git(upstream, 'branch', branch)
                    device = root / branch
                    device.mkdir()
                    self.git(device, 'init')
                    self.git(device, 'remote', 'add', 'origin', str(upstream))
                    self.git(device, 'fetch', '--no-tags', str(upstream), 'refs/heads/' + branch)
                    self.git(device, 'checkout', '-b', branch, old)
                    self.assertNotIn('refs/remotes/origin/', self.git(device, 'show-ref'))
                    git_tracking(device, branch, str(upstream))
                    self.assertEqual(self.git(device, 'rev-parse', 'HEAD'), old)
                    self.assertEqual(self.git(device, 'rev-parse', '@{upstream}'), latest)
                    self.assertEqual((device / 'version').read_text(), 'old')
                    config = (device / '.git/config').read_bytes()
                    git_tracking(device, branch, str(upstream))
                    self.assertEqual((device / '.git/config').read_bytes(), config)
                    self.git(device, 'config', 'branch.' + branch + '.remote', 'custom')
                    with self.assertRaisesRegex(ValueError, 'Existing upstream'):
                        git_tracking(device, branch, str(upstream))
                    self.assertEqual(self.git(device, 'config', 'branch.' + branch + '.remote'), 'custom')

    def test_bootstrap_fills_only_missing_services_and_checks_every_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / 'lugoware_config.service'
            existing.write_text('local unit')
            reload = Mock()
            verify = Mock()
            args = ('biqu', '/home/biqu', root, lambda path, data: path.write_bytes(data), reload)
            repair_units(*args, verify=verify)
            self.assertEqual(existing.read_text(), 'local unit')
            for path, source in service_units('biqu', '/home/biqu', 'system').items():
                self.assertEqual((root / path).read_bytes(), source.encode())
            reload.assert_called_once()
            self.assertEqual(set(verify.call_args.args[0]), {path.name for path in root.iterdir()})
            repair_units(*args, verify=verify)
            reload.assert_called_once()

    def test_inactive_ok_but_missing_or_masked_unit_is_rejected(self):
        states = {'loaded.service': 'loaded', 'masked.service': 'masked', 'missing.service': 'not-found'}
        def systemctl(args, **kwargs):
            self.assertEqual(args[2:4], ['--property=LoadState', '--value'])
            return SimpleNamespace(returncode=0, stdout=states[args[-1]] + '\n')
        verify_units(['loaded.service'], run=systemctl)
        with self.assertRaisesRegex(RuntimeError, 'masked.service, missing.service'):
            verify_units(states.keys(), run=systemctl)


if __name__ == '__main__':
    unittest.main()
