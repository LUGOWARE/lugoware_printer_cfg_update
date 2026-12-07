"""Provision the CB2 LOOM Link without changing printer or enrollment settings."""
import argparse
import fcntl
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shlex
import signal
import subprocess
import tempfile

SERVER = 'https://loom.lugolabs.xyz'
VERSION = '1.3.0'
FRP_VERSION = '0.72.0'
MANAGED_DROPIN = '/etc/systemd/system/loom-link.service.d/90-lugoware-managed.conf'
ASSETS = Path(__file__).with_name('loom_link')
CRON_MARKER = '# LUGOWARE-LOOM-LINK'
SYSTEMCTL = '/usr/bin/systemctl'
CRONTAB = '/usr/bin/crontab'


def supported():
    compatible = Path('/proc/device-tree/compatible')
    return (platform.machine() in ('aarch64', 'arm64')
            and compatible.is_file()
            and b'rockchip,rk3566-biqu-cb2-pc' in compatible.read_bytes().split(b'\0'))


def system_unit_mode():
    result = subprocess.run([SYSTEMCTL, 'show', 'loom-link.service', '--property=LoadState', '--value'],
                            check=True, capture_output=True, text=True)
    state = result.stdout.strip()
    if state not in ('loaded', 'masked', 'not-found'):
        raise RuntimeError('Could not determine existing LOOM Link service state: ' + state)
    if state == 'not-found':
        return 'cron'
    dropins = subprocess.check_output(
        [SYSTEMCTL, 'show', 'loom-link.service', '--property=DropInPaths', '--value'], text=True)
    if state == 'loaded' and MANAGED_DROPIN in dropins.split():
        return 'managed'
    return 'legacy'


def payloads():
    digests = json.loads((ASSETS / 'manifest.json').read_text())
    binaries = {}
    for name in ('loom-link', 'loom-frpc'):
        with gzip.open(ASSETS / (name + '-arm64.gz'), 'rb') as stream:
            data = stream.read(24 * 1024 * 1024 + 1)
        if len(data) > 24 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != digests[name]:
            raise ValueError(name + ' payload checksum mismatch')
        binaries[name] = data
    return binaries


def write_atomic(path, data, mode):
    if path.is_file() and path.read_bytes() == data and path.stat().st_mode & 0o777 == mode:
        return
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def ensure_cron(launcher):
    env = {**os.environ, 'LC_ALL': 'C'}
    current = subprocess.run([CRONTAB, '-l'], env=env, capture_output=True, text=True)
    if current.returncode and not (current.returncode == 1 and current.stderr.startswith('no crontab for ')):
        raise RuntimeError('Cannot read the printer user crontab')
    # Cron interprets % before the shell sees quoting. The fixed installation
    # path normally contains only ASCII, but reject control characters too.
    if any(char in str(launcher) for char in '\r\n'):
        raise ValueError('Unsupported LOOM Link installation path')
    command = shlex.join(['/usr/bin/python3', str(launcher), '--launch']).replace('%', r'\%')
    command += ' </dev/null >/dev/null 2>&1 ' + CRON_MARKER
    lines = [line for line in current.stdout.splitlines() if not line.endswith(' ' + CRON_MARKER)]
    lines.extend(('@reboot ' + command, '* * * * * ' + command))
    updated = '\n'.join(lines) + '\n'
    if current.stdout != updated:
        subprocess.run([CRONTAB, '-'], env=env, check=True, text=True, input=updated)


def launch(systemd=False):
    managed = Path(__file__).resolve().parent
    if system_unit_mode() != ('managed' if systemd else 'cron'):
        return
    private = Path.home() / '.loom-link'
    private.mkdir(mode=0o700, exist_ok=True)
    with ((private if systemd else managed) / 'supervisor.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        executable = managed / 'loom-link'
        snapshot = executable.stat().st_ino
        with subprocess.Popen(['/usr/bin/systemd-cat', '-t', 'loom-link', str(executable), 'run',
                               '-server', os.environ.get('LOOM_LINK_SERVER', SERVER),
                               '-frpc', str(managed / 'loom-frpc')], cwd=managed) as child:
            previous_handler = signal.signal(signal.SIGTERM, lambda *_: child.terminate())
            try:
                while True:
                    try:
                        return_code = child.wait(timeout=5)
                        if return_code and return_code != -signal.SIGTERM:
                            raise RuntimeError('LOOM Link exited with status ' + str(return_code))
                        return
                    except subprocess.TimeoutExpired:
                        if executable.stat().st_ino != snapshot:
                            return
            finally:
                signal.signal(signal.SIGTERM, previous_handler)
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()


def lcd_patch():
    screen = Path(os.environ.get('KLIPPERSCREEN_DIR', Path.home() / 'KlipperScreen'))
    path = screen / 'panels/network.py'
    spec = importlib.util.spec_from_file_location('loom_network_panel', ASSETS / 'patch_network_panel.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return path, module.patch(path.read_text(encoding='utf-8')).encode('utf-8')


def provision(check, stage_legacy=False):
    if os.geteuid() == 0:
        raise PermissionError('Run as the non-root printer user')
    if not supported():
        if not check:
            print('[LOOM Link] This host is outside the CB2 ARM64 target')
        return
    mode = system_unit_mode()
    if mode == 'legacy' and not stage_legacy:
        if not check:
            print('[LOOM Link] Legacy system service needs one-time authorized migration; registration preserved')
        return
    if mode == 'cron':
        subprocess.run([SYSTEMCTL, 'is-active', '--quiet', 'cron.service'], check=True)
        if not os.access(CRONTAB, os.X_OK):
            raise RuntimeError('Required LOOM Link crontab command missing')
    if not os.access('/usr/bin/systemd-cat', os.X_OK):
        raise RuntimeError('Required LOOM Link journal command missing')
    binaries = payloads()
    panel = None
    try:
        panel = lcd_patch()
    except (FileNotFoundError, ValueError) as exc:
        if not check:
            print('[LOOM Link] LCD panel patch skipped: ' + type(exc).__name__)
    if check:
        return
    os.umask(0o077)
    managed = Path.home() / '.local/share/lugoware/loom-link'
    managed.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='loom-check-', dir=managed) as directory:
        for name, flag, expected in (('loom-link', 'version', VERSION), ('loom-frpc', '--version', FRP_VERSION)):
            candidate = Path(directory) / name
            write_atomic(candidate, binaries[name], 0o700)
            if subprocess.check_output([str(candidate), flag], text=True, timeout=10).strip() != expected:
                raise RuntimeError('Unexpected ' + name + ' binary version')
    write_atomic(managed / 'loom-frpc', binaries['loom-frpc'], 0o700)
    write_atomic(managed / 'LICENSE.frp', (ASSETS / 'LICENSE.frp').read_bytes(), 0o600)
    launcher = managed / 'supervise.py'
    write_atomic(launcher, Path(__file__).read_bytes(), 0o600)
    if panel:
        path, data = panel
        if path.read_bytes() != data:
            if 'BACKUP_DIR' in os.environ:
                backup = Path(os.environ['BACKUP_DIR']) / 'loom-link'
                backup.mkdir(mode=0o700, parents=True, exist_ok=True)
                write_atomic(backup / 'network.py', path.read_bytes(), 0o600)
            write_atomic(path, data, path.stat().st_mode & 0o777)
    # The previous supervisor uses this inode change to replace its running child.
    write_atomic(managed / 'loom-link', binaries['loom-link'], 0o700)
    if mode == 'cron':
        ensure_cron(launcher)
    print('[LOOM Link] ' + VERSION + ' / frpc ' + FRP_VERSION + ' prepared; registration retained')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--launch', action='store_true')
    mode.add_argument('--systemd', action='store_true')
    mode.add_argument('--stage-legacy', action='store_true')
    args = parser.parse_args()
    if args.launch or args.systemd:
        launch(args.systemd)
    else:
        provision(args.check, args.stage_legacy)
