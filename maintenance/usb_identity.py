"""Bind one primary MCU to a USB port, without guessing a tty number."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from service_dfu import preflight, older_build
import time

PRIMARY = re.compile(r'(?ms)^\[mcu\][^\n]*\n(.*?)(?=^\[|\Z)')
SERIAL = re.compile(r'(?m)^[ \t]*serial[ \t]*[:=][ \t]*([^ \t\r\n#;]+)')
KNOWN = ('12345', 'LUGOLABS')


def address(chip, serial):
    return '/dev/serial/by-id/usb-Klipper_%s_%s-if00' % (chip, serial)


def locate(text):
    sections = list(PRIMARY.finditer(text))
    if len(sections) != 1:
        raise ValueError('Expected one primary [mcu] connection')
    section = sections[0]
    fields = list(SERIAL.finditer(section[1]))
    if len(fields) != 1 or re.search(r'(?m)^\s*canbus_uuid\s*[:=]', section[1]):
        raise ValueError('Missing or ambiguous USB serial in [mcu]')
    field = fields[0]
    start = section.start(1) + field.start(1)
    return field[1], start, start + len(field[1])


def configured(config):
    main = (config/'printer.cfg').read_text(encoding='utf-8-sig')
    if not PRIMARY.search(main) and (config/'printer_base.cfg').exists():
        main = (config/'printer_base.cfg').read_text(encoding='utf-8-sig')
    return locate(main)[0]


def devices(chip, sys_tty=Path('/sys/class/tty')):
    # Count physical devices even if two boards share one by-id symlink.
    found = []
    for tty in sys_tty.glob('ttyACM*'):
        link = (tty/'device').resolve(strict=True)
        node = next((p for p in link.parents if (p/'idVendor').exists()), None)
        if not node or not (node/'product').exists():
            continue
        if (node/'product').read_text().strip() != chip:
            continue
        if (node/'manufacturer').read_text().strip() != 'Klipper':
            continue
        serial = (node/'serial').read_text().strip()
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', serial):
            raise ValueError('Unsupported MCU serial')
        device = Path(address(chip, serial))
        if not device.is_char_device() or device.resolve().name != tty.name:
            raise RuntimeError('USB by-id link missing or ambiguous: ' + str(device))
        found.append(dict(device=str(device), port=node.name, serial=serial))
    return found


def plan(config, chip, action, ready, previous=None, expected=None):
    current = configured(config)
    matches = devices(chip)
    if len(matches) != 1:
        raise ValueError('Expected exactly one Klipper USB ' + chip)
    board = matches[0]
    if chip not in ('stm32g0b1xx','stm32h723xx') or board['device'] != address(chip, board['serial']):
        raise ValueError('Unexpected USB chip or serial')
    actual = board['device']
    override = os.environ.get('FLASH_DEVICE')
    if override and os.path.realpath(override) != os.path.realpath(actual):
        raise ValueError('FLASH_DEVICE differs from verified board')
    same = os.path.realpath(current) == os.path.realpath(actual)
    if not same:
        if (ready or current not in [address(chip, s) for s in KNOWN]
                or board['serial'] not in KNOWN or Path(current).exists()):
            raise ValueError('MCU mismatch; refusing to guess the board: ' + current)
        # A completed flash followed by an interrupted config write needs
        # a path repair only. Never reflash just to repair that path.
        action = 'keep' if board['serial'] == 'LUGOLABS' else 'flash'
    # A matching Klipper version does not guarantee the factory USB ID was replaced.
    if board['serial'] == '12345':
        action = 'flash'
    if action == 'flash' and board['serial'] not in KNOWN:
        raise ValueError('Custom USB identity; manual board verification required')
    evidence = {}
    if (action == 'flash' and ready and chip == 'stm32g0b1xx'
            and board['serial'] == 'LUGOLABS' and older_build(previous, expected)):
        if current != actual:
            raise ValueError('Check MCU by-id before updating existing firmware')
        evidence = dict(previous_version=previous, target_version=expected)
    if action == 'flash' and os.environ.get('LUGOWARE_SYSTEM_ONLY') == '1':
        if board['serial']=='12345':
            preflight(board)
        elif evidence:
            preflight(dict(board, chip=chip, current=current, target=actual, **evidence))
        elif ready:
            action = 'keep'
        else:
            raise ValueError('Cannot safely reflash an existing board from the system updater')
    target = address(chip, 'LUGOLABS') if action == 'flash' or not same else current
    if current != target and (config/'printer.cfg').is_symlink():
        raise ValueError('Cannot safely migrate a linked printer.cfg')
    return dict(board, chip=chip, current=current, target=target, action=action, **evidence)


def check_port(p, after=False):
    expected = address(p['chip'], 'LUGOLABS') if after and p['action']=='flash' else p['device']
    for attempt in range(30 if after else 1):
        try:
            seen = devices(p['chip'])
            if len(seen)==1 and seen[0]['port']==p['port'] and seen[0]['device']==expected:
                return
        except (OSError, RuntimeError):
            if not after:
                raise
        if after:
            time.sleep(1)
    raise RuntimeError('Cannot verify same USB port and identity: '+expected)


def finish(p, config, backup):
    check_port(p, True)
    path = config/'printer.cfg'
    if p['target'] == p['current']:
        if configured(config) != p['current']:
            raise ValueError('Primary MCU changed during update')
        return
    if path.is_symlink():
        raise ValueError('Cannot replace linked printer.cfg')
    previous = path.read_bytes()
    text = previous.decode('utf-8-sig')
    current, start, end = locate(text)
    if current == p['target']:
        return
    if current != p['current']:
        raise ValueError('Primary MCU changed during update')
    saved = backup/'printer.before-serial.cfg'
    if not saved.exists():
        shutil.copy2(path, saved)
    try:
        with tempfile.NamedTemporaryFile(dir=config, delete=False) as out:
            tmp = Path(out.name)
            if previous.startswith(b'\xef\xbb\xbf'):
                out.write(b'\xef\xbb\xbf')
            out.write((text[:start]+p['target']+text[end:]).encode())
            out.flush()
            os.fsync(out.fileno())
        shutil.copymode(path,tmp)
        if path.read_bytes() != previous:
            raise ValueError('Concurrent printer.cfg edit')
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)
    print('Primary MCU serial synchronized:', p['target'])


if __name__ == '__main__':
    mode, name = sys.argv[1:]
    p = json.loads(Path(name).read_text())
    config = Path.home()/'printer_data/config'
    if mode in ('before','prestop'):
        if mode=='before' and p['action']!='flash':
            raise ValueError('No MCU flash requested')
        if configured(config) != p['current']:
            raise ValueError('MCU configuration changed before flash')
        check_port(p)
        if mode=='prestop' and p['action']=='flash':
            if os.environ.get('LUGOWARE_SYSTEM_ONLY')=='1':
                preflight(p)
            from check_idle import main, request
            main()
            if p.get('previous_version'):
                if request('/printer/info')['state'] != 'ready':
                    raise ValueError('MCU not ready for upgrade')
                live = request('/printer/objects/query?mcu&print_stats&idle_timeout')['status']
                if (live['mcu']['mcu_version'] != p['previous_version']
                        or live['mcu']['mcu_constants']['MCU'] != p['chip']
                        or live['print_stats']['state'] not in ('standby','cancelled','complete','error')
                        or live['idle_timeout']['state'] == 'Printing'):
                    raise ValueError('MCU or motion state changed before update')
                (Path(name).parent/'require-live-mcu').touch()
        if mode=='before':
            print(p['device'])
    elif mode == 'finish':
        finish(p,config,Path(name).parent)
    elif mode == 'verify':
        check_port(p,True)
        if configured(config) != p['target']:
            raise ValueError('Unexpected final MCU configuration')
        print('Verified MCU:',p['target'],p['port'])
    else:
        raise ValueError(mode)
