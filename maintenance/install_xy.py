"""M5P XY rollout. Stage modules before referencing them. No calibration is started here."""
from pathlib import Path
import re
import os
import math
import glob

LEGACY_PINS = {
    "PARK_XY_T1": "bf4f944d564c31907d784956ab120d97a08f853c6c8fcf928d9a301bba254d2b",
    "DOCK_XY_T1": "6b3c2952e7c167e9b3c98db0f3d204244c71e19a5ce77e10a496818da3c9b08f",
    "PARK_XY_T2": "db7f314fc53e06add7cce7ca038de43ac71c6e7c0009e6b9f2c288b2595237ca",
    "DOCK_XY_T2": "44f788be36cffcb65fc0db297d258eb6c0e87ccdca62f6db1561176edcbfb9af",
    "PARK_XY_T3": "a34cca1ee1ca65f8075d4d91c412e963cc4337f2c48725594026444e5545833e",
    "DOCK_XY_T3": "f70f1d031c7c6a06fcd1c0ec2da1c549cf41d892629bac9289e0a15755407a36",
    "PARK_XY_T4": "b231d32fc6a836d6c178fbd06436983d8d292f197c84761d41ce1039f34904ad",
    "DOCK_XY_T4": "cc278ffbc5fe736971133a7910124e24007f2aee0ab9df5ee61a1a222995bc4a"
}
ASSETS = Path(__file__).with_name('toolhead_variant')/'xy'
SECTION = re.compile(r'(?mi)^\[([^\]\r\n]+)\][^\n]*(?:\n|$)')
KEY = re.compile(r'^[ \t]*(\w+)[ \t]*[:=][ \t]*([^#;\r\n]*)')
DRIVER = re.compile(r'tmc\d+\s+stepper_[xy]',re.I)
DEFAULTS = dict(run_current='2.5',hold_current='1.5',interpolate='True',
                driver_TBL='1',driver_TOFF='3',driver_HEND='2',driver_HSTRT='5',
                driver_TPFD='6',driver_SGT='2')
MANAGED = {k.lower() for k in DEFAULTS} | {'stealthchop_threshold','driver_pwm_autoscale',
    'driver_pwm_autograd','driver_pwm_ofs','driver_pwm_grad'}
MARK = '.local/share/lugoware/m5p-xy-v1'
HEADER = 'flex_xy_guard'


def check_idle(home):
    root = home/'flex_xy151'
    if (root/'restore_required.json').exists() or (root/'xy_motor_calibration_shared.pending').exists():
        raise ValueError('XY calibration restoration required before updating')
    lock = root/'run.lock'
    if os.name == 'posix' and lock.exists():
        import fcntl
        with lock.open('rb') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('XY calibration in progress')


def installed_before(home):
    # The UI marker alone is not a migration history. These are device files,
    # never the panel assets bundled on every screen.
    root = home/'flex_xy151'
    if any(p.is_file() for p in (
            home/MARK, root/'xy_motor_calibration_shared.json', root/'xy_motor_calibration.json',
            root/'xy_unit.py', root/'xy151.py', home/'klipper/klippy/extras/flex_xy_guard.py')):
        return True
    cfg = home/'printer_data/config'
    header = cfg/'printer.cfg'
    if header.is_file() and any(m[1].strip().lower() == HEADER for m in
            SECTION.finditer(header.read_text(encoding='utf-8-sig').partition('#*#')[0])):
        return True
    base = cfg/'printer_base.cfg'
    if base.is_file():
        # Preserve tuned installations even if their runtime directory was lost.
        text = base.read_text(encoding='utf-8-sig')
        for part in re.split(r'(?m)^\[', text):
            if re.match(r'tmc5160\s+stepper_[xy]\]', part, re.I):
                keys = {m[1].lower() for line in part.splitlines() if (m := KEY.match(line))}
                if {'driver_tbl','driver_toff','driver_hend','driver_hstrt','driver_tpfd'} <= keys:
                    return True
    return False


def convert(text, first):
    headers = list(SECTION.finditer(text))
    axes = set()
    pins = set()
    for i in reversed(range(len(headers))):
        section = headers[i]
        name = section[1].strip().lower()
        if not DRIVER.fullmatch(name):
            continue
        if name not in ('tmc5160 stepper_x','tmc5160 stepper_y') or name in axes:
            return None
        axes.add(name)
        end = headers[i+1].start() if i+1 < len(headers) else len(text)
        options, keep = {}, []
        repair = first
        for line in text[section.end():end].splitlines(keepends=True):
            key = KEY.match(line)
            if key:
                k = key[1].lower()
                val = key[2].strip()
                if k in MANAGED and k not in ('run_current','hold_current'):
                    if k in options or not val or k.startswith(('stealthchop_', 'driver_pwm_')):
                        repair = True
                    options[k] = val
                    continue
                if k in options or not val:
                    return None
                options[k] = val
                if first and k in ('run_current','hold_current'):
                    continue
            keep.append(line)
        try:
            if not options.get('cs_pin') or float(options['sense_resistor']) != .033:
                return None
            pin = options['cs_pin'].lstrip('!^~').upper()
            if not pin or pin in pins:
                return None
            pins.add(pin)
            amps = [float(options[k]) for k in ('run_current','hold_current') if k in options]
            if (not first and 'run_current' not in options) or not all(math.isfinite(i) and i>0 for i in amps):
                return None
        except (KeyError,ValueError):
            return None
        defaults = DEFAULTS.copy()
        if not first:
            # Omitted hold_current means the driver's implicit setting.
            del defaults['run_current'], defaults['hold_current']
        if options.get('driver_sgt') in set('1234567'):
            defaults['driver_SGT'] = options['driver_sgt']
        if repair or any(options.get(k.lower(), '').lower() != v.lower() for k,v in defaults.items()):
            nl = '\r\n' if '\r\n' in text else '\n'
            block = ''.join(keep).rstrip() + nl
            block += ''.join(f'{key}: {value}{nl}' for key,value in defaults.items()) + nl
            text = text[:section.end()] + block + text[end:]
    return text if len(axes)==2 else None


def bootstrap_files(source):
    # The first config update after SSH bootstrap runs from /opt without a git checkout.
    for folder in ('toolhead_variant','paused_tool_service','design3'):
        for path in sorted((source/folder).rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                yield path.relative_to(source).as_posix(),path
    for name in ('lugo_toolhead.png','lugo_tool_cards.py'):
        rel='panels/runtime/ks_includes/'+name
        yield rel,source.parent/rel


def check_overrides(body,folder,base,seen):
    for match in SECTION.finditer(body):
        name=match[1].strip()
        if DRIVER.fullmatch(name):
            raise ValueError('Review XY overrides before migrating')
        if name.startswith('include '):
            for filename in glob.glob(str(folder/name[8:].strip())):
                path=Path(filename).resolve()
                if path==base or path in seen:
                    continue
                seen.add(path)
                check_overrides(path.read_text(encoding='utf-8-sig').partition('#*#')[0],
                                path.parent,base,seen)


def preflight(home):
    check_idle(home)
    # Check every target, including the variant not selected on this machine.
    for folder in ('common','wide','compact','extras'):
        paths=list((ASSETS/folder).glob('*.py'))
        if not paths:
            raise ValueError('Missing XY assets: '+folder)
        for path in paths:
            compile(path.read_bytes(),str(path),'exec')
    cfg=home/'printer_data/config'
    previous = installed_before(home)
    base = cfg/'printer_base.cfg'
    if base.is_file():
        text = base.read_text(encoding='utf-8-sig')
        if any(DRIVER.fullmatch(m[1].strip()) for m in SECTION.finditer(text)):
            checked_drivers(text, not previous)
    if previous and os.environ.get('BACKUP_DIR'):
        (Path(os.environ['BACKUP_DIR'])/'xy-preserve-currents').touch()
    if not (home/MARK).exists() and (cfg/'printer.cfg').is_file():
        body=(cfg/'printer.cfg').read_text(encoding='utf-8-sig').partition('#*#')[0]
        check_overrides(body,cfg,(cfg/'printer_base.cfg').resolve(),set())


def checked_drivers(text, first):
    converted = convert(text, first)
    if converted is None:
        raise ValueError('M5P XY installation blocked: verify both TMC5160 sections, unique CS pins, '
                         '0.033 ohm sense resistors and valid current settings')
    return converted


def integrate(home, changes, model, auxiliary, *, legacy=False):
    cfg = home/'printer_data/config'
    base, header = cfg/'printer_base.cfg', cfg/'printer.cfg'
    def read(path):
        return changes[path].decode('utf-8-sig') if path in changes else path.read_text(encoding='utf-8-sig')
    marker = home/MARK
    old = read(base)
    if model not in ('M','L','W'):
        if any(DRIVER.fullmatch(m[1].strip()) for m in SECTION.finditer(old)):
            raise ValueError('Missing or unsupported M5P XY model')
        return
    head = read(header)
    body, sep, saved = head.partition('#*#')
    guard = [m for m in SECTION.finditer(body) if m[1].strip().lower()==HEADER]
    if len(guard)>1:
        raise ValueError('Duplicate XY guard')
    backup = os.environ.get('BACKUP_DIR')
    first = not (installed_before(home) or
                 (backup and (Path(backup)/'xy-preserve-currents').is_file()))
    if marker.is_symlink() or (marker.exists() and marker.read_bytes() not in (b'',b'1\n',b'1',b'1\r\n')):
        raise ValueError('Unknown XY installation version')
    converted = checked_drivers(old,first)
    check_idle(home)
    # Keep local driver overrides and wiring. Never flatten a second XY section.
    if not marker.exists():
        check_overrides(body,cfg,base.resolve(),set())
    dest = home/'flex_xy151'
    extras = home/'klipper/klippy/extras'
    bundles = [ASSETS/'common', ASSETS/('wide' if model=='W' else 'compact')]
    files = {p.name:p.read_bytes() for folder in bundles for p in sorted(folder.glob('*.py'))}
    files['xy_unit.py'] = f'MODEL={model!r}\nAUXILIARY={bool(auxiliary)!r}\n'.encode()
    if legacy:
        if model != 'W' or auxiliary:
            raise ValueError('W standard required')
        # Ship only this machine's reviewed whitelist; never learn hashes from live config.
        files['route_pins.py'] = b"PINS = "+repr(LEGACY_PINS).encode()+b"\nAUX_PINS = {}\n"
        key = b'595ff410ff1331008bad9fa1b6171b323a92e4b8e48e25fef3e39f7c6f53af94'
        if files['skip_w.py'].count(key) != 1:
            raise ValueError('Unknown W layout')
        files['skip_w.py'] = files['skip_w.py'].replace(key, b'e057e271705ca8aa13d44711f5892e64a7b51a58840ef6add17698ccd94cfd96')
    required = {'xy151','xy_policy','xy_paths','route_pins','xy_rehome','xy_focus','xy_finish',
                'xy_unlock','xy_complex','device','engine','load_protection','health151','recovery',
                'xy_retention','xy_query','xy_unit','skip_w' if model=='W' else 'skip_m'}
    modules = {n+'.py':(ASSETS/'extras'/(n+'.py')).read_bytes() for n in
               ('flex_load_protection','flex_pause17','flex_slip_verify','lugo_motor_monitor','flex_xy_guard')}
    if not {n+'.py' for n in required}.issubset(files):
        raise ValueError('Incomplete XY package')
    staged = {}
    for folder, data in ((dest,files),(extras,modules)):
        for name,src in data.items():
            path = folder/name
            if path.is_symlink() or home.resolve() not in path.resolve().parents:
                raise ValueError('Unsafe XY destination')
            compile(src,str(path),'exec')
            staged[path] = src
    if converted!=old or base in changes:
        staged[base]=converted.encode()
    if not guard:
        head = body.rstrip()+'\n\n[flex_xy_guard]\n\n'+sep+saved
    staged[header]=head.encode()
    if not marker.exists() or marker.read_bytes()!=b'1\n':
        staged[marker]=b'1\n'
    for path in staged:
        changes.pop(path,None)
    changes.update(staged)


def company_snapshot(home, backup):
    """Extend the v1 adapter's rollback inventory before the first write."""
    import json
    import shutil
    if installed_before(home):
        (backup/'xy-preserve-currents').touch()
    directory = backup/'profile-original'
    manifest = directory/'files.json'
    entries = json.loads(manifest.read_bytes())
    recorded = {home/name for name, _ in entries}
    paths = {home/MARK, home/'flex_xy151/xy_unit.py'}
    if os.environ.get('LUGOWARE_PROFILE') == 'w_legacy':
        paths.add(home/'printer_data/config/tool_position.cfg')
    for profile in ('Mstandard','Mtoolhead','Lstandard','Ltoolhead','Wstandard','Wtoolhead','Wlegacy'):
        paths.add(home/'printer_data/config'/('tool_motion_'+profile+'.cfg'))
        paths.add(home/'.local/share/lugoware'/('motion_'+profile+'.json'))
    for folder in ('wide', 'compact', 'common', 'extras'):
        dest = home/('klipper/klippy/extras' if folder == 'extras' else 'flex_xy151')
        paths.update(dest/p.name for p in (ASSETS/folder).glob('*.py'))
    for path in sorted(paths - recorded):
        rel = path.relative_to(home)
        target = directory/rel
        if (path.resolve() != path or target.resolve() != target or target.exists()
                or (path.exists() and not path.is_file())):
            raise ValueError('Invalid XY backup path: '+str(rel))
        if path.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        entries.append([rel.as_posix(), path.exists()])
    temporary = directory/'files-xy.tmp'
    with temporary.open('x', encoding='utf8') as stream:
        json.dump(entries, stream)
    os.replace(temporary, manifest)


def company_currents(home, backup):
    """The v1 adapter restores all old currents at finish, even on first migration."""
    import json
    from install_toolhead_variant import commit
    entries = dict(json.loads((backup/'profile-original/files.json').read_bytes()))
    if entries[MARK] or (backup/'xy-preserve-currents').is_file() or not (home/MARK).exists():
        return
    if (home/MARK).read_bytes() != b'1\n':
        raise ValueError('Unknown XY installation version')
    base = home/'printer_data/config/printer_base.cfg'
    text = base.read_text(encoding='utf8')
    updated = convert(text, True)
    if updated is None:
        raise ValueError('Company XY migration mismatch')
    if updated != text:
        commit({base: updated.encode()}, backup/'xy-current-final')


if __name__ == '__main__':
    import sys
    action = {'snapshot': company_snapshot, 'currents': company_currents}[sys.argv[1]]
    home = Path.home().resolve()
    backup = Path(os.environ['LUGOWARE_COMPANY_BACKUP'])
    if (backup.resolve() != backup or backup.parent != home/'lugoware_backups'
            or not backup.name.startswith('company-')):
        raise ValueError('Unexpected company backup directory')
    action(home, backup)
