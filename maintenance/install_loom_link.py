"""Provision the CB2 LOOM Link without changing printer or enrollment settings."""
import argparse
import fcntl
import gzip
import hashlib
import os
from pathlib import Path
import platform
import shlex
import signal
import subprocess
import tempfile

SERVER = 'https://loom.lugolabs.xyz'
VERSION = '1.1.0'
DIGEST = '5850c1a32dc2b2b2b61070d84f4e1ec65594aab3c3b988cbc65106130f6f7095'
ASSETS = Path(__file__).with_name('loom_link')
CRON_MARKER = '# LUGOWARE-LOOM-LINK'
SYSTEMCTL = '/usr/bin/systemctl'
CRONTAB = '/usr/bin/crontab'


def supported():
    compatible = Path('/proc/device-tree/compatible')
    return (platform.machine() in ('aarch64', 'arm64')
            and compatible.is_file()
            and b'rockchip,rk3566-biqu-cb2-pc' in compatible.read_bytes().split(b'\0'))


def system_unit_exists():
    result = subprocess.run([SYSTEMCTL, 'show', 'loom-link.service', '--property=LoadState', '--value'],
                            check=True, capture_output=True, text=True)
    state = result.stdout.strip()
    if state not in ('loaded', 'masked', 'not-found'):
        raise RuntimeError('Could not determine existing LOOM Link service state: ' + state)
    return state != 'not-found'


def payload():
    with gzip.open(ASSETS / 'loom-link-arm64.gz', 'rb') as stream:
        data = stream.read(12 * 1024 * 1024)
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError('LOOM Link payload checksum mismatch')
    return data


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


def launch():
    managed = Path(__file__).resolve().parent
    if system_unit_exists():
        return
    with (managed / 'supervisor.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        executable = managed / 'loom-link'
        snapshot = executable.stat().st_ino
        with subprocess.Popen(['/usr/bin/systemd-cat', '-t', 'loom-link', str(executable), 'run',
                               '-server', SERVER], cwd=managed) as child:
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


def provision(check):
    if os.geteuid() == 0:
        raise PermissionError('Run as the non-root printer user')
    if not supported():
        if not check:
            print('[LOOM Link] This host is outside the CB2 ARM64 target')
        return
    if system_unit_exists():
        if not check:
            print('[LOOM Link] Existing system service and registration preserved')
        return
    subprocess.run([SYSTEMCTL, 'is-active', '--quiet', 'cron.service'], check=True)
    for program in (CRONTAB, '/usr/bin/systemd-cat'):
        if not os.access(program, os.X_OK):
            raise RuntimeError('Required LOOM Link service command missing: ' + program)
    data = payload()
    if check:
        return
    os.umask(0o077)
    managed = Path.home() / '.local/share/lugoware/loom-link'
    managed.mkdir(mode=0o700, parents=True, exist_ok=True)
    executable = managed / 'loom-link'
    write_atomic(executable, data, 0o700)
    version = subprocess.check_output([str(executable), 'version'], text=True).strip()
    if version != VERSION:
        raise RuntimeError('Unexpected LOOM Link binary version')
    launcher = managed / 'supervise.py'
    write_atomic(launcher, Path(__file__).read_bytes(), 0o600)
    ensure_cron(launcher)
    print('[LOOM Link] ' + version + ' installed. Starts at boot or within one minute of installation.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--launch', action='store_true')
    args = parser.parse_args()
    if args.launch:
        launch()
    else:
        provision(args.check)
