"""Separate installation from runtime validation on sensor-incomplete boards."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

def motion_reason(info):
    """Confirm the exact lock against this release and the on-disk profile."""
    if info.get('state') != 'error':
        return ''
    first = str(info.get('state_message') or '').split('\n', 1)[0].strip()
    if not first.startswith('LUGO_MOTION_LOCK '):
        return ''
    import hashlib
    import rack_motion as rack
    home = Path.home().resolve()
    if Path(info.get('config_file') or '').resolve() != home/'printer_data/config/printer.cfg':
        return ''
    path = home/'klipper/klippy/extras/lugo_motion.py'
    try:
        digest = hashlib.sha256(path.with_suffix('.json').read_bytes()).hexdigest()
        expected = Path(rack.__file__).read_bytes().replace(
            b'_SPEC_ID = None', b'_SPEC_ID = '+repr(digest).encode(), 1)
        if path.read_bytes()!=expected:
            return ''
        rack.preview(path, digest)
    except rack.MotionRangeError as exc:
        # Locale can differ between Klipper and the installer.
        prefix = rack.lock_message(home, exc).split(' · ',2)[:2]
        if first.split(' · ',2)[:2]==prefix and first.split(' · ')[-1] in rack.LOCK_TEXT.values():
            return first
    except (OSError, TypeError, ValueError, KeyError):
        pass
    return ''


# Only Klipper's non-operational states. Never infer readiness or reset a fault.
def reason(info):
    state = info.get('state')
    if state not in ('error', 'shutdown'):
        return ''
    message = str(info.get('state_message') or '').strip()
    if re.search(r'not heating|heater safety|thermal runaway|overheat|timer too close|'
                 r'lost communication|protocol error|emergency stop|short circuit', message, re.I):
        return ''
    first = message.partition('\n')[0].strip()
    if first.startswith('LUGO_MOTION_LOCK '):
        return motion_reason(info)
    if re.fullmatch(r"(?:MCU '[^']+' shutdown: )?ADC out of range", first, re.I):
        return first
    if state == 'error' and re.match(
            r"^(?:Unknown temperature sensor\b|Unknown thermistor\b|"
            r"Option ['\"](?:sensor_type|sensor_pin|pullup_resistor|inline_resistor)['\"] in section |"
            r"Unable to parse option ['\"](?:sensor_type|sensor_pin)['\"] in section )", first, re.I):
        return first[:320]
    pin = re.fullmatch(r"Pin '([\w:]+)' is not a valid pin name on mcu '([\w]+)'", first, re.I)
    if state == 'error' and pin and info.get('config_file'):
        try:
            from preserve_sensor_pins import sensor_pins
            config = Path(info['config_file']).resolve()
            if config != (Path.home()/'printer_data/config/printer.cfg').resolve():
                return ''
            name, chip = pin.groups()
            expected = name if ':' in name else chip + ':' + name
            for section, value in sensor_pins(config).items():
                if not re.fullmatch(r'extruder\d*|heater_bed|(?:heater_generic|temperature_sensor|temperature_fan) .+', section):
                    continue
                wire = value.lstrip('^!~')
                if (wire if ':' in wire else 'mcu:' + wire) == expected:
                    return first[:320]
        except (OSError, ImportError, TypeError, ValueError):
            pass
    return ''


def defer_runtime(info, request, chip, expected):
    if not reason(info) or not os.getenv('LUGOWARE_SENSOR_RUN'):
        return False
    if expected and motion_reason(info):
        return False
    try:
        mcu = request('/printer/objects/query?mcu')['status']['mcu']
    except (OSError, KeyError, RuntimeError, ValueError):
        mcu = {}
    if mcu.get('mcu_constants', {}).get('MCU') not in (None, chip):
        raise ValueError('Unexpected MCU')
    if expected and mcu.get('mcu_version') not in (None, expected):
        raise ValueError('MCU firmware version mismatch')
    return defer(info)


def defer(info):
    folder = os.getenv('LUGOWARE_SENSOR_RUN')
    fault = reason(info)
    if not folder or not fault or (Path(folder)/'require-live-mcu').exists():
        return False
    if fault.startswith('LUGO_MOTION_LOCK '):
        (Path(folder)/'motion-runtime-deferred').write_text(fault, encoding='utf8')
        print(fault, flush=True)
        return True
    (Path(folder) / 'sensor-runtime-deferred').write_text(fault, encoding='utf8')
    print('[센서 점검 대기] ' + fault + ' / Runtime verification pending. Do not heat or print.')
    return True


def finish(info, marker, deferred):
    fault = reason(info)
    if not fault:
        if info.get('state') != 'ready' or deferred:
            raise RuntimeError('Runtime validation incomplete. Recheck printer state and retry.')
        if marker.exists():
            marker.unlink()
        return True
    if fault.startswith('LUGO_MOTION_LOCK '):
        print(fault, flush=True)
        print('LUGOWARE_UPDATE_RESULT ' + json.dumps(dict(
            state='installed_motion_pending', ready=False, reason=fault)))
        return False
    result = dict(state='installed_sensor_pending', ready=False, reason=fault)
    marker.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=marker.parent, delete=False, encoding='utf8') as f:
        json.dump(result, f)
    os.replace(f.name, marker)
    print('[설치 반영 · 동작 검증 대기] 센서 종류·핀·배선 확인 후 다시 검증하세요. 가열 및 출력 금지.')
    print('LUGOWARE_UPDATE_RESULT ' + json.dumps(result))
    return False


def finalize():
    from check_idle import request
    folder = Path(os.environ['LUGOWARE_SENSOR_RUN'])
    import time
    for attempt in range(10):
        try:
            info = request('/printer/info')
            if info.get('state') != 'startup' or attempt == 9:
                break
        except (OSError, RuntimeError, ValueError):
            if attempt == 9:
                raise
        time.sleep(1)
    if reason(info) and (folder/'require-live-mcu').exists():
        raise RuntimeError('DFU reset not verified')
    return finish(info, Path.home()/'.local/share/lugoware/sensor-pending.json',
                  (folder/'sensor-runtime-deferred').exists())


if __name__ == '__main__':
    if not finalize():
        sys.exit(20)
