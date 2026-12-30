"""Standardize the printer header, preserving device connections and SAVE_CONFIG."""
import argparse
import os
import tempfile
from pathlib import Path
import re
import shutil

SAVED = '#*# <---------------------- SAVE_CONFIG ---------------------->'


def sections(text):
    return {m[1]: m[0].rstrip() + '\n\n' for m in
            re.finditer(r'(?ms)^\[([^\]\n]+)\][^\n]*\n.*?(?=^\[|\Z)', text)}


def ensure_probe_offset(saved, old):
    probe = re.search(r'(?ms)^#\*#\s*\[probe\][^\n]*\n.*?(?=^#\*#\s*\[|\Z)', saved)
    if probe and re.search(r'(?m)^#\*#\s*z_offset\s*[:=]', probe[0]):
        return saved
    # Migrate an active legacy probe value before replacing its header/base.
    value = re.search(r'(?m)^\s*z_offset\s*[:=]\s*([^#;\r\n]+)', old.get('probe', ''))
    offset = value[1].strip() if value else '0.000'
    float(offset)  # Fail before writing if the existing value is malformed.
    line = '#*# z_offset = ' + offset + '\n'
    if probe:
        end = saved.index('\n', probe.start()) + 1
        return saved[:end] + line + saved[end:]
    if not saved:
        saved = SAVED + '\n#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n'
    return saved.rstrip('\r\n') + '\n#*#\n#*# [probe]\n' + line


def merge(existing, template, fallback='', gcode_path=None):
    body, marker, saved = existing.partition(SAVED)
    old = sections(fallback.partition(SAVED)[0])
    old.update(sections(body))
    mcu = old.get('mcu', '')
    if not re.search(r'(?m)^\s*(?:serial|canbus_uuid)\s*[:=]\s*\S+', mcu):
        raise ValueError('MCU connection missing; refusing to copy another printer address')
    result = template
    # Retain complete connection sections, including restart_method/baud/CAN.
    for name, block in old.items():
        if name == 'mcu' or name.startswith('mcu '):
            pattern = r'(?ms)^\[' + re.escape(name) + r'\][^\n]*\n.*?(?=^\[|\Z)'
            if re.search(pattern, result):
                result = re.sub(pattern, lambda m: block, result)
            else:
                result = result.rstrip() + '\n\n' + block
    sd = old.get('virtual_sdcard', '')
    path = re.search(r'(?m)^\s*path\s*[:=]\s*(.+?)\s*$', sd)
    result = result.replace('@GCODE_PATH@', path[1] if path else str(gcode_path or Path.home()/'printer_data/gcodes'))
    if '@MCU_SERIAL@' in result:
        raise ValueError('Unresolved MCU placeholder')
    return result.rstrip() + '\n\n' + ensure_probe_offset(marker + saved, old)


def first_install_source(target, *, stage=False):
    """Only a full, explicit model selection can adopt a standalone legacy file.

    Never treat a missing version/XY marker on a managed device as a new board.
    Bind both consumers to the exact bytes checked before any upgrade work.
    """
    root = os.environ.get('BACKUP_DIR')
    if not root or os.environ.get('LUGOWARE_SENSOR_RUN') != root:
        return target
    run = Path(root)
    cfg = target.parent
    home = cfg.parent.parent
    if (target != home/'printer_data/config/printer.cfg' or
            run.parent != home/'lugoware_backups' or not run.is_dir() or
            run.is_symlink() or os.environ.get('LUGOWARE_SYSTEM_ONLY') == '1' or
            os.environ.get('LUGOWARE_COMPANY_BACKUP') or
            os.environ.get('LUGOWARE_BRANCH') not in ('FLEX4_M', 'FLEX4_L', 'FLEX4_W') or
            os.environ.get('LUGOWARE_VARIANT') not in ('standard', 'toolhead')):
        return target
    original = run/'legacy-printer.original'
    source = run/'legacy-connections.cfg'
    if not stage and not original.exists() and not source.exists():
        return target
    state = home/'.local/share/lugoware'
    markers = [cfg/name for name in ('printer_base.cfg', 'printer_custom.cfg',
               'toolhead_auxiliary.cfg', 'tool_position.cfg')]
    markers += [state/'variant.json', state/'m5p-xy-v1', home/'flex_xy151',
                home/'klipper/klippy/extras/flex_xy_guard.py',
                home/'klipper/klippy/extras/lugo_motion.py']
    if (target.is_symlink() or any(p.exists() or p.is_symlink() for p in markers)
            or any(cfg.glob('tool_motion_*.cfg')) or any(state.glob('motion_*.json'))):
        if stage:
            return target
        raise ValueError('Review XY overrides before migrating')
    raw = target.read_bytes()
    body = raw.decode('utf-8-sig').partition(SAVED)[0]
    parts = sections(body)
    if (not {'printer', 'stepper_x', 'stepper_y', 'stepper_z', 'extruder', 'mcu'} <= parts.keys()
            or {'flex_xy_guard', 'toolhead_auxiliary', 'heater_generic Toolhead',
                'lugo_tool_temperature', 'fast_cancel', 'print_sensor'} & parts.keys()
            or any(k.startswith('include ') and k not in ('include mainsail.cfg',
                   'include timelapse.cfg') for k in parts)):
        if stage:
            return target
        raise ValueError('Review XY overrides before migrating')
    connections = ''.join(parts.get(k, '') for k in ('mcu', 'mcu CB2', 'virtual_sdcard'))
    if stage:
        # Validate the connection now, not after updating services.
        merge(connections, '[mcu]\nserial: @MCU_SERIAL@\n')
        with original.open('xb') as f:
            f.write(raw)
        with source.open('xb') as f:
            f.write(connections.encode())
    if original.read_bytes() != raw or source.read_bytes() != connections.encode():
        raise ValueError('Review XY overrides before migrating')
    return source


def install(template, target, backup, fallback=None):
    source = first_install_source(target)
    previous = source.read_bytes().decode('utf-8')
    updated = merge(previous, template.read_text(encoding='utf-8'),
                    fallback.read_text(encoding='utf-8') if fallback and fallback.exists() else '')
    system = os.environ.get('LUGOWARE_SYSTEM_ONLY') == '1'
    explicit = os.environ.get('LUGOWARE_VARIANT')
    if system or explicit == 'toolhead':
        from install_toolhead_variant import system_header, existing_auxiliary
        home = target.parents[2]
        if system or existing_auxiliary(home, previous):
            updated = system_header(home, previous, updated)
    if updated == previous:
        return
    backup.parent.mkdir(parents=True, exist_ok=True)
    if not backup.exists():
        shutil.copy2(target, backup)
    # Never truncate printer.cfg in place during a failed update.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.printer-', delete=False) as out:
        tmp = Path(out.name)
    try:
        tmp.write_bytes(updated.encode('utf-8'))
        shutil.copymode(target, tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    if source != target:
        return
    print('[완료] printer.cfg 공통 헤더 적용 / MCU 연결·SAVE_CONFIG 보존')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('template', type=Path)
    p.add_argument('target', type=Path)
    p.add_argument('backup', type=Path)
    p.add_argument('--fallback', type=Path)
    args = p.parse_args()
    install(args.template, args.target, args.backup, args.fallback)
