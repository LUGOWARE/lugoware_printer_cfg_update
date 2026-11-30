"""Install phase-1 UI after legacy panel installers; hardware configuration is untouched."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil


def manifest():
    return json.loads(Path(__file__).with_name('design3').joinpath('manifest.json').read_text())


def managed(relative):
    return relative.startswith('KlipperScreen/') and relative[len('KlipperScreen/'):] in manifest()['files']


def plan(screen):
    source = Path(__file__).with_name('design3')
    changes = {}
    for relative, digest in manifest()['files'].items():
        dest = screen / relative
        if screen.resolve() not in dest.resolve().parents:
            raise ValueError('UI path outside screen directory')
        data = (source / relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('UI asset integrity failure: ' + relative)
        if relative.endswith('.py'):
            compile(data, relative, 'exec')
        changes[dest] = data
    return changes


def install(screen, backup, check=False):
    changes = plan(screen)
    if check:
        return
    changed = {p: data for p, data in changes.items() if not p.exists() or p.read_bytes() != data}
    before = {p: p.read_bytes() if p.exists() else None for p in changed}
    for p, data in before.items():
        if data is not None:
            saved = backup / p.relative_to(screen)
            saved.parent.mkdir(parents=True, exist_ok=True)
            if not saved.exists():
                shutil.copy2(p, saved)
    try:
        for p, data in changed.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + '.design3-new')
            tmp.write_bytes(data)
            os.replace(tmp, p)
    except Exception:
        for p, data in before.items():
            if data is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(data)
        raise
    print('Design 3 phase 1: %d UI files installed; no machine action performed' % len(changed))



def existing_ui(source, relative):
    """Recognize phase-1 panels before running legacy whole-block migrations."""
    import ast
    tree = ast.parse(source)
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    required = {
        'panels/job_status.py': {'ks_includes.design3_job', 'ks_includes.print_controls'},
        'panels/gcodes.py': {'ks_includes.design3_files'},
        'panels/main_menu.py': {'panels.tool_prepare', 'ks_includes.lugo_tool_cards'},
        'panels/base_panel.py': {'ks_includes.design3_native'},
    }
    recognized = relative in required and required[relative].issubset(modules)
    if relative == 'ks_includes/screen_panel.py':
        constants = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        recognized = 'design3-detail' in constants and 'design3-' in constants
    if not recognized:
        return None
    digest = manifest()['files'][relative]
    data = Path(__file__).with_name('design3').joinpath(relative).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('UI asset integrity failure: ' + relative)
    compile(data, relative, 'exec')
    return data.decode('utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    install(Path(os.environ.get('KLIPPERSCREEN_DIR', Path.home() / 'KlipperScreen')),
            Path(os.environ['BACKUP_DIR']) / 'design3', args.check)
