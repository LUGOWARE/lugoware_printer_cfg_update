"""Register two standard Git updaters and detached, non-overlapping worker services."""
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys

from update_channel_setup import git_tracking, service_units, verify_units

URL = 'https://github.com/LUGOWARE/lugoware_printer_cfg_update.git'


def configuration(text, branch):
    if branch not in ('FLEX4_M', 'FLEX4_L', 'FLEX4_W'):
        raise ValueError('Invalid model')
    for name in ('lugoware_config', 'lugoware_system', 'lugoware_updates'):
        section = name if name == 'lugoware_updates' else 'update_manager ' + name
        text = re.sub(r'(?ms)^\[' + re.escape(section) + r'\][^\n]*\n.*?(?=^\[|\Z)', '', text)
    for name, primary in (('lugoware_config', branch), ('lugoware_system', 'main')):
        text = text.rstrip() + f'''

[update_manager {name}]
type: git_repo
path: ~/{name}
origin: {URL}
primary_branch: {primary}
is_system_service: True
managed_services: {name}
'''
    return text.rstrip() + '\n\n[lugoware_updates]\n'


def install(branch):
    home = Path.home()
    user = pwd.getpwuid(os.getuid()).pw_name
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', user) or str(home) != '/home/' + user:
        raise ValueError('Expected a standard /home/user installation')
    source = Path(__file__).resolve().parent
    unattended = os.environ.get('LUGOWARE_SYSTEM_ONLY') == '1'
    if unattended:
        subprocess.run(['sudo', '--lugoware-refresh-worker'], check=True)
    else:
        subprocess.run(['sudo', 'python3', str(source / 'install_update_privileges.py'), user], check=True)
    cache = home / '.local/share/lugoware'
    cache.mkdir(parents=True, exist_ok=True)
    backup = Path(os.environ['BACKUP_DIR']) / 'update-channels'
    backup.mkdir(parents=True, exist_ok=True)
    system_repo = home / 'lugoware_system'
    if not system_repo.exists():
        subprocess.run(['git', 'clone', '--branch', 'main', URL, str(system_repo)], check=True)
    git_tracking(system_repo, 'main', URL)
    git_tracking(home / 'lugoware_config', branch, URL)
    for channel in ('config', 'system'):
        # Retire old post-merge hooks, which copied more than the requested files.
        hook = home / ('lugoware_' + channel) / '.git/hooks/post-merge'
        if hook.exists():
            if 'Config files updated from repo.' not in hook.read_text():
                raise ValueError('Unknown post-merge hook; inspect before replacing: ' + str(hook))
            shutil.copy2(hook, backup / (channel + '-post-merge'))
            hook.unlink()
    # Copy dependencies as well so future jobs use the last successfully installed code.
    for path in source.glob('*.py'):
        shutil.copy2(path, cache / path.name)
    shutil.copytree(source / 'toolhead_variant', cache / 'toolhead_variant', dirs_exist_ok=True)
    if not unattended:
        for channel in ('config', 'system'):
            for name, content in service_units(user, home, channel).items():
                temporary = backup / name
                temporary.write_text(content)
                subprocess.run(['sudo', 'install', '-m', '644', str(temporary),
                                '/etc/systemd/system/' + name], check=True)
        subprocess.run(['sudo', 'systemctl', 'daemon-reload'], check=True)
    verify_units([name for channel in ('config', 'system')
                  for name in service_units(user, home, channel)])
    allow = home / 'printer_data/moonraker.asvc'
    old = allow.read_text()
    shutil.copy2(allow, backup / allow.name)
    for name in ('lugoware_config', 'lugoware_system'):
        if name not in old.splitlines():
            old = old.rstrip() + '\n' + name + '\n'
    allow.write_text(old)
    component = home / 'moonraker/moonraker/components/lugoware_updates.py'
    if component.exists():
        shutil.copy2(component, backup / component.name)
    shutil.copy2(source / 'lugoware_updates.py', component)
    cfg = home / 'printer_data/config/moonraker.conf'
    updated = configuration(cfg.read_text(), branch)
    shutil.copy2(cfg, backup / cfg.name)
    cfg.write_text(updated)
    print('Registered lugoware_config / lugoware_system. Installation results appear in announcements.')


if __name__ == '__main__':
    install(sys.argv[1])
