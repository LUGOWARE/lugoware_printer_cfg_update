"""M5P XY rollout. Stage modules before referencing them. No calibration is started here."""
from pathlib import Path
import re
import os
import math
import glob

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


def convert(text, first):
    headers = list(SECTION.finditer(text))
    axes = set()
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
        for line in text[section.end():end].splitlines(keepends=True):
            key = KEY.match(line)
            if key:
                k = key[1].lower()
                if k in options or not key[2].strip():
                    return None
                options[k] = key[2].strip()
                if k in MANAGED:
                    continue
            keep.append(line)
        try:
            if not options.get('cs_pin') or float(options['sense_resistor']) != .033:
                return None
            amps = [float(options[k]) for k in ('run_current','hold_current') if k in options]
            if not amps or 'run_current' not in options or not all(math.isfinite(i) and i>0 for i in amps):
                return None
        except (KeyError,ValueError):
            return None
        if first:
            nl = '\r\n' if '\r\n' in text else '\n'
            block = ''.join(keep).rstrip() + nl
            defaults = DEFAULTS.copy()
            if options.get('driver_sgt') in set('1234567'):
                defaults['driver_SGT'] = options['driver_sgt']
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
    if not (home/MARK).exists() and (cfg/'printer.cfg').is_file():
        body=(cfg/'printer.cfg').read_text(encoding='utf-8-sig').partition('#*#')[0]
        check_overrides(body,cfg,(cfg/'printer_base.cfg').resolve(),set())


def integrate(home, changes, model, auxiliary):
    if model not in ('M','L','W'):
        return
    cfg = home/'printer_data/config'
    base, header = cfg/'printer_base.cfg', cfg/'printer.cfg'
    def read(path):
        return changes[path].decode('utf-8-sig') if path in changes else path.read_text(encoding='utf-8-sig')
    marker = home/MARK
    old = read(base)
    head = read(header)
    body, sep, saved = head.partition('#*#')
    guard = [m for m in SECTION.finditer(body) if m[1].strip().lower()==HEADER]
    if len(guard)>1:
        raise ValueError('Duplicate XY guard')
    first = not marker.exists()
    if not first and marker.read_bytes()!=b'1\n':
        raise ValueError('Unknown XY installation version')
    converted = convert(old,first)
    if converted is None:
        if guard or not first:
            raise ValueError('XY driver configuration needs review')
        return
    check_idle(home)
    # Keep local driver overrides and wiring. Never flatten a second XY section.
    if first:
        check_overrides(body,cfg,base.resolve(),set())
    dest = home/'flex_xy151'
    extras = home/'klipper/klippy/extras'
    bundles = [ASSETS/'common', ASSETS/('wide' if model=='W' else 'compact')]
    files = {p.name:p.read_bytes() for folder in bundles for p in sorted(folder.glob('*.py'))}
    files['xy_unit.py'] = f'MODEL={model!r}\nAUXILIARY={bool(auxiliary)!r}\n'.encode()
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
    if first:
        staged[marker]=b'1\n'
    for path in staged:
        changes.pop(path,None)
    changes.update(staged)


def company_snapshot(home, backup):
    """Extend the v1 adapter's rollback inventory before the first write."""
    import json
    import shutil
    directory = backup/'profile-original'
    manifest = directory/'files.json'
    entries = json.loads(manifest.read_bytes())
    recorded = {home/name for name, _ in entries}
    paths = {home/MARK, home/'flex_xy151/xy_unit.py'}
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
    if entries[MARK] or not (home/MARK).exists():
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
