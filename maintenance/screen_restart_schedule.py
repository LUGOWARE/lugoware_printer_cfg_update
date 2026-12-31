"""One screen-only restart per local 00/06/12/18 slot. Never defer a slot."""
import fcntl
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import time
import urllib.request

ROOT = Path('/run/lugoware-screen-restart')
QUERY = ('http://127.0.0.1:7125/printer/objects/query?webhooks=state'
         '&print_stats=state,filename&idle_timeout=state&pause_resume=is_paused'
         '&virtual_sdcard=is_active&fast_cancel=requested,cleaning,phase,aux_inspection'
         '&lugo_recovery=available,recovering,error&lugo_diagnostics=active,kind')


def classify(s):
    diag = s.get('lugo_diagnostics', {})
    if diag.get('active') and diag.get('kind') == 'toolchange':
        return None
    fast, recovery = s['fast_cancel'], s['lugo_recovery']
    if (s['webhooks']['state'] != 'ready' or s['pause_resume']['is_paused'] is not False
            or fast['requested'] is not False or fast['cleaning'] is not False
            or fast['phase'] not in ('normal', 'empty', 'docked')
            or fast['aux_inspection'] != '' or recovery['available'] is not False
            or recovery['recovering'] is not False or recovery['error']):
        return None
    job, idle = s['print_stats'], s['idle_timeout']['state']
    active = s['virtual_sdcard']['is_active']
    if job['state'] == 'printing' and active is True and idle in ('Printing', 'Ready'):
        if isinstance(job['filename'], str) and job['filename']:
            return ('printing', job['filename'])
    if (job['state'] in ('standby', 'complete', 'cancelled')
            and active is False and idle in ('Idle', 'Ready')):
        return ('idle', job['state'])
    return None


def snapshot():
    try:
        with urllib.request.urlopen(QUERY, timeout=.6) as response:
            return classify(json.load(response)['result']['status'])
    except (OSError, ValueError, TypeError, KeyError):
        return None


def screen_only():
    # Skip custom units that propagate a screen stop/restart to other services.
    props = subprocess.check_output(
        ['/usr/bin/systemctl', 'show', 'KlipperScreen.service',
         '-p', 'ActiveState', '-p', 'ConsistsOf', '-p', 'BoundBy',
         '-p', 'PropagatesStopTo', '-p', 'ControlGroup'], timeout=2, text=True)
    data = dict(row.split('=', 1) for row in props.splitlines() if '=' in row)
    if (data.get('ActiveState') == 'active' and data.get('ControlGroup', '').endswith('/KlipperScreen.service')
            and not any(data.get(k) for k in ('ConsistsOf', 'BoundBy', 'PropagatesStopTo'))):
        return data['ControlGroup']


def peer(sock, group):
    # Accept only a live acknowledgement from the installed screen service.
    buf, ancillary, flags, _ = sock.recvmsg(128, socket.CMSG_SPACE(12))
    if flags:
        return None
    for level, kind, raw in ancillary:
        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_CREDENTIALS):
            pid = struct.unpack('3i', raw)[0]
            rows = Path('/proc/%d/cgroup' % pid).read_text().splitlines()
            if any(line.split(':', 2)[-1] == group for line in rows):
                return pid, buf
    return None


def deadline(now):
    wall = time.localtime(now)
    if wall.tm_hour in (5, 11, 17, 23) and wall.tm_min == 59 and wall.tm_sec < 5:
        return int(now) + 60 - wall.tm_sec


def run_slot(root, end, group, sock):
    original = snapshot()
    if not original or end-time.time() < 55:
        return
    base = time.time()-time.monotonic()
    notice = root/'notice.json'
    tmp = notice.with_suffix('.tmp')
    tmp.write_text(json.dumps({'deadline': end, 'mode': original[0]}))
    tmp.chmod(0o644)
    tmp.replace(notice)
    pid = None
    next_check = time.monotonic()+1
    sock.settimeout(.7)
    while True:
        data = peer(sock, group)
        if not data or (pid is not None and pid != data[0]):
            return
        pid, packet = data
        now = time.time()
        stamp = time.monotonic()
        token, sep, sent = packet.partition(b':')
        if (token != str(end).encode() or not sep or not 0 <= stamp-float(sent) < .35
                or abs(now-stamp-base) > .5 or now >= end+1):
            return
        if now >= end:
            if snapshot() != original:
                return
            # Require a new GTK tick after the final printer check.
            checked = time.monotonic()
            while time.time() < end+1:
                ack = peer(sock, group)
                if not ack or ack[0] != pid or not ack[1].startswith(token+b':'):
                    return
                if not checked <= float(ack[1].partition(b':')[2]) <= time.monotonic():
                    continue
                if not (end <= time.time() < end+1 and 0 <= time.monotonic()-checked < .35):
                    return
                subprocess.run(['/usr/bin/systemctl', 'try-restart', 'KlipperScreen.service'], check=True)
                return
            return
        if stamp >= next_check:
            if snapshot() != original:
                return
            next_check = stamp+1


def main():
    ROOT.mkdir(mode=0o755, exist_ok=True)
    with (ROOT/'lugoware-screen-restart.lock').open('a+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        notice, address = ROOT/'notice.json', ROOT/'ui.sock'
        try:
            notice.unlink(missing_ok=True)
            address.unlink(missing_ok=True)
            end = deadline(time.time())
            if not end:
                return
            key = time.strftime('%Y%m%d%H', time.localtime(end))
            lock.seek(0)
            if lock.read() == key:
                return
            lock.seek(0)
            lock.truncate()
            lock.write(key)
            lock.flush()
            group = screen_only()
            if not group:
                return
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
                sock.bind(str(address))
                os.chmod(address, 0o622)
                run_slot(ROOT, end, group, sock)
        except (OSError, ValueError, subprocess.SubprocessError):
            return
        finally:
            notice.unlink(missing_ok=True)
            address.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
