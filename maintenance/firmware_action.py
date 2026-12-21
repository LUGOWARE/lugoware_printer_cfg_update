"""Decide from the live MCU, never from a cached install marker."""
import json
from pathlib import Path
import sys
from usb_identity import plan
from service_dfu import older_build
from check_idle import request
from verify_firmware import inspect
from upgrade_klipper import release, output, BASELINE


def decide(info, status, expected, baseline_host=False):
    # A configuration fault is not evidence that the MCU needs rewriting.
    # usb_identity.plan still converts factory IDs on the verified physical port.
    if info.get('state') in ('shutdown', 'error'):
        msg = str(info.get('state_message', '')).lower()
        if 'mcu protocol error' not in msg and 'mcu firmware must be updated' not in msg:
            return 'keep'
    if info.get('state') == 'ready':
        actual = status.get('mcu', {}).get('mcu_version')
        if not actual:
            return 'keep'
        if actual == expected:
            return 'skip'
        # READY does not imply current MCU capabilities (old MCU uses fallbacks).
        if older_build(actual, expected):
            return 'flash'
        # Preserve a working different firmware on an already compatible host.
        if actual and (baseline_host or release(info.get('software_version', '')) >= (0, 13, 0)):
            return 'keep'
    return 'flash'


if __name__ == '__main__':
    info = request('/printer/info')
    status = request('/printer/objects/query?mcu')['status'] if info.get('state') == 'ready' else {}
    expected = inspect(Path(sys.argv[1]).read_bytes())['version']
    ready = info.get('state') == 'ready'
    chip = 'stm32g0b1xx'
    if ready and status['mcu']['mcu_constants']['MCU'] != chip:
        raise ValueError('Not a live STM32G0B1 MCU')
    baseline_host = ready and output('git', '-C', info['klipper_path'], 'rev-parse', 'HEAD') == BASELINE
    action = decide(info, status, expected, baseline_host)
    p = plan(Path.home()/'printer_data/config', chip, action, ready,
             status.get('mcu', {}).get('mcu_version'), expected)
    target = Path(sys.argv[2])
    if target.exists():
        old = json.loads(target.read_text())
        if any(old[k] != p[k] for k in ('port','device','current','serial','chip')):
            raise ValueError('USB MCU changed after preflight')
        if old.get('previous_version') and old != p:
            raise ValueError('MCU upgrade plan changed after preflight')
        if old['action'] != 'flash' and p['action'] == 'flash':
            raise ValueError('MCU state changed; refusing an unplanned firmware write')
    if p.get('previous_version'):
        print('M5P MCU upgrade:', p['previous_version'], '->', p['target_version'], file=sys.stderr)
    target.write_text(json.dumps(p))
    print('USB MCU:', p['device'], p['port'], p['action'], file=sys.stderr)
    print(p['action'])
