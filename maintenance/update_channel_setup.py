"""Git tracking and fixed systemd units for the printer update channels."""
from pathlib import Path
import subprocess


def git_tracking(repo, branch, url, run=None):
    """Repair missing upstream metadata without modifying HEAD or the worktree."""
    if branch not in ('main', 'FLEX4_M', 'FLEX4_L', 'FLEX4_W'):
        raise ValueError('Invalid LUGOWARE branch')
    if run is None:
        run = lambda args, **kwargs: subprocess.run(
            ['git', '-C', str(repo), *args], text=True, capture_output=True, **kwargs)

    def git(*args, optional=False):
        result = run(args, check=False)
        if optional and result.returncode == 1:
            return ''
        if result.returncode:
            raise RuntimeError(f"Git {args[0]} failed for {repo.name}: {result.stderr.strip()}")
        return result.stdout.strip()

    expected_merge = 'refs/heads/' + branch
    tracking_ref = 'refs/remotes/origin/' + branch
    if git('remote', 'get-url', 'origin').removesuffix('.git') != url.removesuffix('.git'):
        raise ValueError('Unexpected origin for ' + repo.name)
    if git('branch', '--show-current') != branch:
        raise ValueError('Unexpected checked-out branch for ' + repo.name)
    remote = git('config', '--get', f'branch.{branch}.remote', optional=True)
    merge = git('config', '--get', f'branch.{branch}.merge', optional=True)
    if remote not in ('', 'origin') or merge not in ('', expected_merge):
        raise ValueError('Existing upstream differs from official origin for ' + repo.name)
    ref_exists = git('rev-parse', '--verify', '--quiet', tracking_ref, optional=True)
    if remote and merge and ref_exists:
        return
    ancestor = ('merge-base', '--is-ancestor', 'HEAD', tracking_ref)
    if not ref_exists or run(ancestor, check=False).returncode:
        git('fetch', '--no-tags', 'origin', f'{expected_merge}:{tracking_ref}')
    git(*ancestor)
    git('branch', '--set-upstream-to=origin/' + branch, branch)


def service_units(user, home, channel):
    # Restarting this trigger never interrupts a running installer.
    worker = f'lugoware-{channel}-worker'
    trigger = f"""[Unit]
Description=LUGOWARE {channel} update trigger
[Service]
Type=oneshot
ExecStart=/bin/systemctl start --no-block {worker}.service
"""
    unit = f"""[Unit]
Description=LUGOWARE {channel} installer
After=network-online.target
[Service]
Type=simple
User={user}
Environment=HOME={home}
Environment=PYTHONUNBUFFERED=1
Environment=PATH=/opt/lugoware/update-runtime/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
WorkingDirectory={home}
ExecStart=/usr/bin/python3 -I /opt/lugoware/update-runtime/run_worker.py {channel}
Restart=no
TimeoutStopSec=30
"""
    return {f'lugoware_{channel}.service': trigger, worker + '.service': unit}


def verify_units(names, run=subprocess.run):
    missing = []
    for name in names:
        result = run(['systemctl', 'show', '--property=LoadState', '--value', name],
                     capture_output=True, text=True, timeout=10)
        if result.returncode or result.stdout.strip() != 'loaded':
            missing.append(name)
    if missing:
        raise RuntimeError('LUGOWARE update services are not loaded: ' + ', '.join(missing))


def repair_units(user, home, directory, write, reload, verify=verify_units):
    """Install missing fixed units at bootstrap. Preserve existing overrides."""
    names = []
    changed = False
    for channel in ('config', 'system'):
        for name, data in service_units(user, home, channel).items():
            names.append(name)
            path = Path(directory) / name
            if not path.exists() and not path.is_symlink():
                write(path, data.encode('utf-8'))
                changed = True
    if changed:
        reload()
    verify(names)
