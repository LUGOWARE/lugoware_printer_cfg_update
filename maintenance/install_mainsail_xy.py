"""Install the M5P dashboard bridge only alongside an existing XY engine."""
import hashlib
import os
from pathlib import Path
import re
from install_toolhead_variant import commit

SOURCE = Path(__file__).with_name('xy_web')


def bundle():
    return ("(()=>{\n'use strict';\n" + '\n'.join(
        (SOURCE / name).read_text(encoding='utf8')
        for name in ('panel.js', 'mainsail.js')) + "\n})();\n").encode()


def stage(index, config):
    if index.count('</body>') != 1:
        raise ValueError('Unsupported Mainsail HTML document')
    rev = hashlib.sha256(bundle()).hexdigest()[:16]
    tag = f'<script defer src="/lugoware-xy.js?v={rev}"></script>'
    pattern = r'''<script\b[^>]*\bsrc=["'](?:\.?/)?lugoware-xy\.js(?:\?[^"']*)?["'][^>]*></script>'''
    index = re.sub(pattern, '', index).replace('</body>', tag + '</body>')
    sections = re.findall(r'(?im)^[ \t]*\[lugoware_xy\][ \t]*(?:[#;].*)?$', config)
    if len(sections) > 1:
        raise ValueError('Duplicate [lugoware_xy] sections')
    if not sections:
        config = config.rstrip() + '\n\n[lugoware_xy]\n'
    return index, config


def plan(home, folder):
    index = folder/'index.html'
    if not index.is_file():
        return {}
    component = Path(os.environ.get('MOONRAKER_DIR',home/'moonraker'))/'moonraker/components/lugoware_xy.py'
    if os.environ.get('MOONRAKER_DIR') and not component.parent.is_dir():
        raise ValueError('Moonraker components directory missing')
    script = folder/'lugoware-xy.js'
    cfg = home/'printer_data/config/moonraker.conf'
    root = home/'flex_xy151'
    for p in (component, index, script, cfg, root/'xy151.py', root/'xy_unit.py'):
        if p.is_symlink() or home.resolve() not in p.resolve().parents:
            raise ValueError('Unsafe dashboard path: '+str(p))
    if not all((root/name).is_file() for name in ('xy151.py','xy_unit.py')):
        raise ValueError('Install the M5P XY engine first')
    source = (SOURCE/'lugoware_xy.py').read_bytes()
    compile(source, str(component), 'exec')
    web, conf = stage(index.read_text(encoding='utf8'),cfg.read_text(encoding='utf8'))
    return {component:source, script:bundle(), cfg:conf.encode(), index:web.encode()}


if __name__ == '__main__':
    home = Path.home()
    changes = plan(home, Path(os.environ.get('MAINSAIL_DIR',home/'mainsail')))
    if changes:
        commit(changes, Path(os.environ['BACKUP_DIR'])/'mainsail-xy')
        print('Mainsail XY calibration installed. Refresh your browser.')
    else:
        print('Local Mainsail not installed. Skipping web calibration.')
