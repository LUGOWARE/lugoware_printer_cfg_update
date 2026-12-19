"""Give X11 KlipperScreen a D-Bus session independent of SSH logins."""
import os
from pathlib import Path
import shutil


def patch(source):
    old = '    exec /usr/bin/xinit $KS_XCLIENT'
    new = '    exec /usr/bin/dbus-run-session -- /usr/bin/xinit $KS_XCLIENT'
    if new in source:
        return source
    if source.count(old) != 1:
        raise ValueError('Unsupported KlipperScreen X11 launcher')
    return source.replace(old, new)


def guard_screen(text):
    """Keep X11 DPMS and the GTK overlay in sync without modifying user settings."""
    hook = '        if getattr(getattr(self, "screensaver", None), "fault_active", lambda: False)():\n'
    edits = [('    def set_screenblanking_timeout(self, time):\n',
              hook + '            time = "off"\n'
                     '            if getattr(self, "use_dpms", False) and not self.screensaver.is_showing:\n'
                     '                try:\n'
                     '                    self.wake_screen()\n'
                     '                except OSError:\n'
                     '                    pass\n'),
             ('        self.printer.state = "disconnected"\n',
              hook + '            self.screensaver.close()\n'
                     '            self.set_screenblanking_timeout("off")\n')]
    for index, (anchor, extra) in enumerate(edits):
        start = text.find('    def socket_disconnected(') if index else 0
        if start < 0:
            continue
        end = text.find('\n    def ', start + 1) if index else -1
        end = len(text) if end < 0 else end
        section = text[start:end]
        if anchor + extra not in section and section.count(anchor) == 1:
            text = text[:start] + section.replace(anchor, anchor + extra) + text[end:]
    compile(text, 'screen.py', 'exec')
    return text


def install_guard(screen, backup):
    path = screen / 'screen.py'
    original = path.read_text(encoding='utf-8')
    updated = guard_screen(original)
    if original != updated:
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copy2(path, backup)
        tmp = path.with_suffix('.py.fault-pending')
        try:
            tmp.write_text(updated, encoding='utf-8')
            shutil.copymode(path, tmp)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == '__main__':
    if not Path('/usr/bin/dbus-run-session').is_file():
        raise RuntimeError('dbus-run-session is required for an independent screen session')
    screen = Path(os.environ.get('KLIPPERSCREEN_DIR', Path.home() / 'KlipperScreen'))
    target = screen / 'scripts/KlipperScreen-start.sh'
    source = target.read_text(encoding='utf-8')
    result = patch(source)
    if result != source:
        backup = Path(os.environ['BACKUP_DIR']) / 'screen-session/KlipperScreen-start.sh'
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copy2(target, backup)
        target.write_text(result, encoding='utf-8')
    install_guard(screen, Path(os.environ['BACKUP_DIR']) / 'screen-session/screen.py')
    print('KlipperScreen X11 uses a private D-Bus session; SSH logout cannot close its bus.')
