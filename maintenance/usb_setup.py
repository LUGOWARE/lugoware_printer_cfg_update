"""Provision only missing USB prerequisites during interactive CB2 installation."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from service_dfu import permitted, rules, EXTRA
from usb_identity import check_port

RULE = ('ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0483", '
        'ATTRS{idProduct}=="df11", MODE="0660", GROUP="plugdev"\n')


def run(args):
    print('[USB]', ' '.join(args), flush=True)
    subprocess.run(args, check=True)


def account():
    import pwd
    user = pwd.getpwuid(os.getuid()).pw_name
    if os.getuid() == 0 or not re.fullmatch('[a-z_][a-z0-9_-]*', user):
        raise RuntimeError('Run install.sh as the printer user')
    return user


def exists(group):
    import grp
    try:
        grp.getgrnam(group)
        return True
    except KeyError:
        return False


def member(user, group):
    import grp, pwd
    return grp.getgrnam(group).gr_gid in os.getgrouplist(user, pwd.getpwnam(user).pw_gid)


def active():
    return Path('/run/udev/control').is_socket() and subprocess.run(
        ['systemctl','is-active','--quiet','systemd-udevd.service']).returncode == 0


def dfu_ok():
    if not shutil.which('dfu-util'):
        return False
    try:
        return subprocess.run(['dfu-util','--version'],timeout=5,
                              stdout=subprocess.DEVNULL).returncode == 0
    except (OSError,subprocess.TimeoutExpired):
        return False


def tty_ok(device):
    return os.access(device, os.R_OK | os.W_OK)


def packages(missing):
    options = ['-o','Acquire::Retries=2','-o','DPkg::Lock::Timeout=90']
    def install():
        run(['sudo','apt-get',*options,'install','-y','--no-remove',
             '--no-install-recommends','--reinstall',*missing])
    try:
        install()
    except subprocess.CalledProcessError:
        # Older CB2 images may only have source-package entries or dead
        # backports. Use a temporary signed package source for dfu-util.
        with tempfile.TemporaryDirectory() as tmp:
            if missing == ['dfu-util'] and 'VERSION_CODENAME=bullseye' in Path('/etc/os-release').read_text().replace('"','').splitlines():
                os.chmod(tmp,0o755)
                source = Path(tmp)/'sources.list'
                source.write_text('deb https://deb.debian.org/debian bullseye main\n')
                options.extend(['-o','Dir::Etc::sourcelist='+str(source),'-o','Dir::Etc::sourceparts=-'])
            run(['sudo','apt-get',*options,'update'])
            install()


def ensure_rule():
    paths = rules()
    if permitted(paths,True) or permitted([EXTRA],True):
        return False
    # Never override administrator masks or nonstandard permissions.
    if os.path.lexists(EXTRA):
        raise RuntimeError('Existing LUGOWARE DFU rule requires inspection')
    for path in paths:
        if os.path.lexists(path):
            if path.is_symlink() or not path.is_file() or not path.read_text().strip():
                raise RuntimeError('DFU rule disabled or masked')
            if any('df11' in line.split('#')[0].lower() for line in path.read_text().splitlines()):
                raise RuntimeError('Custom STM32 DFU rule requires inspection')
            break
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder)/EXTRA.name
        src.write_text(RULE)
        run(['sudo','install','-m','0644',str(src),str(EXTRA)])
    if not permitted([EXTRA],True):
        raise RuntimeError('Failed to verify USB rule')
    return True


def setup(board):
    if os.environ.get('LUGOWARE_SYSTEM_ONLY') == '1':
        raise RuntimeError('USB provisioning is SSH-only')
    user = account()
    missing = []
    if not dfu_ok():
        missing.append('dfu-util')
    if not shutil.which('udevadm'):
        missing.append('udev')
    if missing:
        packages(missing)
    if not dfu_ok() or not shutil.which('udevadm'):
        raise RuntimeError('USB utilities unavailable')
    if not active():
        run(['sudo','systemctl','start','systemd-udevd.service'])
        if not active():
            raise RuntimeError('udev is unavailable')
    groups = ('dialout','plugdev')
    created = False
    for group in groups:
        if not exists(group):
            created = True
            run(['sudo','groupadd','--system',group])
    add = [g for g in groups if not member(user,g)]
    if add:
        run(['sudo','usermod','-aG',','.join(add),user])
        if not all(member(user,g) for g in groups):
            raise RuntimeError('Printer user group verification failed')
    if ensure_rule() or missing or created:
        run(['sudo','udevadm','control','--reload-rules'])
    if not tty_ok(board['device']):
        # Newly assigned groups are visible only to a fresh process.
        for flag in ('-r','-w'):
            run(['sudo','-u',user,'--','/usr/bin/test',flag,board['device']])
    print('[USB] Verified serial access, user groups, DFU tooling and rule. '
          'DFU device access is checked during conversion.',flush=True)


def prepare(board):
    check_port(board)
    try:
        setup(board)
    except (RuntimeError,OSError,subprocess.SubprocessError) as exc:
        if board['action'] not in ('keep','skip'):
            raise
        print('[USB WARNING] Existing MCU retained. USB setup incomplete:',exc,
              file=sys.stderr,flush=True)
    check_port(board)


if __name__ == '__main__':
    prepare(json.loads(Path(sys.argv[1]).read_text()))
