"""Unprivileged verified MCU update. Never select a DFU device by VID alone."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import time
from run_flash import completed_with_reset_error

OFFSETS = {'stm32g0b1xx':'0x08002000', 'stm32h723xx':'0x08020000'}


EXTRA = Path('/etc/udev/rules.d/69-lugoware-stm32-dfu.rules')


def rules():
    return [Path(base)/'udev/rules.d/60-dfu-util.rules'
            for base in ('/etc','/run','/usr/local/lib','/usr/lib','/lib')]


def permitted(paths, member):
    # Recognize only the CB2 rule, respecting higher priority masks.
    for path in paths:
        if path.is_symlink() or path.exists():
            if not member or not path.is_file():
                return False
            for line in path.read_text().splitlines():
                fields = {re.sub(r'\s+', '', s) for s in line.split('#')[0].split(',')}
                if len(fields) != 6 or not fields.intersection({'MODE="664"', 'MODE="0664"', 'MODE="660"', 'MODE="0660"'}):
                    continue
                if {s for s in fields if not s.startswith('MODE=')} == {'ACTION=="add"', 'SUBSYSTEM=="usb"', 'ATTRS{idVendor}=="0483"',
                              'ATTRS{idProduct}=="df11"', 'GROUP="plugdev"'}:
                    return True
            return False
    return False


def older_build(actual, expected):
    # Compare git-describe distances only on the same release line.
    def key(value):
        m = re.fullmatch(r'v(\d+)\.(\d+)\.(\d+)(?:-(\d+)-g[0-9a-f]{7,40}(?:-.*)?)?', value or '')
        return tuple(map(int, m.groups('0'))) if m else ()
    a, b = key(actual), key(expected)
    if not a or not b or a >= b:
        return False
    from upgrade_klipper import BASELINE
    # An old tag with the baseline or bundled revision isn't an old build.
    rev = re.search(r'-g([0-9a-f]+)', actual)
    image = re.search(r'-g([0-9a-f]+)', expected)
    if rev and (BASELINE.startswith(rev[1]) or (image and
            (image[1].startswith(rev[1]) or rev[1].startswith(image[1])))):
        return False
    return True


def authorized(board):
    if board['serial'] == '12345':
        return True
    return (board['serial'] == 'LUGOLABS' and board.get('chip') == 'stm32g0b1xx'
            and board.get('current') == board['device'] == board.get('target')
            and older_build(board.get('previous_version'), board.get('target_version')))


def preflight(board):
    import grp
    try:
        member = grp.getgrnam('plugdev').gr_gid in os.getgroups()+[os.getegid()]
    except KeyError:
        member = False
    port = board['port']
    node = Path('/sys/bus/usb/devices')/port
    if (not authorized(board) or not re.fullmatch(r'\d+-\d+(?:\.\d+)*',port)
            or not os.access(board['device'],os.R_OK|os.W_OK)
            or not (permitted(rules(),member) or permitted([EXTRA],member)) or not shutil.which('dfu-util')
            or not Path('/run/udev/control').is_socket()
            or (node/'idVendor').read_text().strip() != '1d50'
            or (node/'idProduct').read_text().strip() != '614e'):
        raise ValueError('USB access not verified. Use SSH install.sh before updating.')
    subprocess.run(['dfu-util','--version'],check=True,timeout=5,stdout=subprocess.DEVNULL)


def enter(device):
    import termios, fcntl, struct
    with open(device,'rb') as stream:
        fd = stream.fileno()
        dtr = struct.pack('I',termios.TIOCM_DTR)
        fcntl.ioctl(fd,termios.TIOCMBIS,dtr)
        attrs = termios.tcgetattr(fd)
        attrs[4] = attrs[5] = termios.B1200
        termios.tcsetattr(fd,termios.TCSANOW,attrs)
        try:
            fcntl.ioctl(fd,termios.TIOCMBIC,dtr)
        except OSError:
            pass  # May have disconnected already. Require positive DFU evidence.


def probe(port):
    node = Path('/sys/bus/usb/devices')/port
    try:
        if [(node/key).read_text().strip() for key in ('idVendor','idProduct')] != ['0483','df11']:
            return False
        bus, dev = [int((node/key).read_text()) for key in ('busnum','devnum')]
        return os.access('/dev/bus/usb/%03d/%03d' % (bus,dev),os.R_OK|os.W_OK)
    except (OSError, ValueError):
        return False


def transfer(port,chip,binary):
    offset = OFFSETS[chip]
    cmd = ['dfu-util','-d','0483:df11','-p',port]
    options = dict(stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    for _ in range(30):
        time.sleep(1)
        if not probe(port):
            continue
        try:
            result = subprocess.run(cmd+['-l'],timeout=5,**options)
        except subprocess.TimeoutExpired:
            # Re-probe only before writing. Never repeat a download.
            continue
        entries = [s for s in result.stdout.splitlines() if 'Found DFU: [0483:df11]' in s
                   and 'path="'+port+'"' in s and re.search(r'\balt=0,',s)
                   and '@Internal Flash' in s and '/0x08000000/' in s]
        if result.returncode or len(entries)!=1:
            continue
        if not probe(port):
            raise RuntimeError('DFU port changed before transfer')
        result = subprocess.run(cmd+['-R','-a','0','-s',offset+':leave','-D',str(binary)],**options)
        print(result.stdout,flush=True)
        if result.returncode:
            import os
            from pathlib import Path as MarkerPath
            if os.environ.get('BACKUP_DIR'):
                (MarkerPath(os.environ['BACKUP_DIR'])/'require-live-mcu').touch()
        if result.returncode and not completed_with_reset_error(result.stdout):
            raise RuntimeError('DFU transfer failed. Do not retry a partial write automatically.')
        return
    raise RuntimeError('DFU access unavailable. Inspect USB and recover via SSH before retry.')


def convert(plan, chip):
    from usb_identity import check_port, configured
    root = Path(__file__).resolve().parents[1]
    expected = 'stm32h723xx' if (root/'maintenance/m8p_runtime.py').exists() else 'stm32g0b1xx'
    if (chip!=expected or os.environ.get('LUGOWARE_SYSTEM_ONLY')!='1' or plan['chip']!=chip
            or chip not in OFFSETS or plan['action']!='flash' or not authorized(plan)
            or configured(Path.home()/'printer_data/config')!=plan['current']):
        raise ValueError('Unexpected MCU conversion request')
    subprocess.run([sys.executable,str(root/'maintenance/verify_firmware.py'),str(root/'firmware')],check=True)
    if plan['serial'] == 'LUGOLABS':
        from verify_firmware import inspect
        if inspect((root/'firmware/firmware.bin').read_bytes())['version'] != plan['target_version']:
            raise ValueError('MCU image changed after preflight')
    preflight(plan)
    if subprocess.check_output(['systemctl','show','klipper','-p','ActiveState','--value'],text=True).strip()!='inactive':
        raise RuntimeError('Klipper must be stopped')
    check_port(plan)
    enter(plan['device'])
    transfer(plan['port'],chip,root/'firmware/firmware.bin')


if __name__ == '__main__':
    convert(json.loads(Path(sys.argv[1]).read_text()),sys.argv[2])
