"""Report real installation progress, not just Git download completion."""
import json
import logging
from pathlib import Path
import re
import time


def _run_key(runs):
    return '|'.join('%s=%s' % item for item in sorted(runs.items()))



def clean_uploads(folder):
    """Clean only our abandoned files, once at server startup."""
    if folder.is_symlink() or not folder.is_dir():
        return
    cutoff = time.time() - 86400
    for item in folder.iterdir():
        if re.fullmatch(r'moonraker\.upload-[a-f0-9]{32}\.mru', item.name):
            try:
                if not item.is_symlink() and item.is_file() and item.stat().st_mtime < cutoff:
                    item.unlink()
            except OSError:
                logging.warning('Could not remove stale upload %s', item.name)


def _needs_staging(source, folder, gcodes, reserve):
    import shutil
    device = gcodes.stat().st_dev
    return (source.parent.stat().st_dev != device
            and folder.stat().st_dev == device
            and shutil.disk_usage(folder).free >= reserve)


def stage_uploads(manager, home, max_size=1024**3):
    """Stream into private storage on the G-code volume, not /tmp (RAM).
    Moonraker still owns validation, destination, metadata and print admission.
    """
    import uuid
    original = getattr(manager, 'gen_temp_upload_path', None)
    if not callable(original) or getattr(original, '_lugo_staged', False) is True:
        return
    folder = home / 'upload-staging'

    def temporary(*args, **kwargs):
        default = original(*args, **kwargs)
        try:
            root = manager.get_directory('gcodes')
            if not root or not isinstance(default, str):
                return default
            gcodes = Path(root).resolve()
            if (folder.is_symlink() or gcodes in folder.resolve().parents
                    or gcodes == folder.resolve()):
                return default
            folder.mkdir(mode=0o700, exist_ok=True)
            if _needs_staging(Path(default), folder, gcodes, max_size + 256*1024**2):
                return str(folder / ('moonraker.upload-' + uuid.uuid4().hex + '.mru'))
        except (OSError, TypeError, ValueError, AttributeError, RuntimeError):
            logging.warning('Using default upload storage', exc_info=True)
        return default

    temporary._lugo_staged = True
    manager.gen_temp_upload_path = temporary


def delay_evidence(lines):
    evidence = []
    remaining = 0
    for line in lines:
        if line.startswith('Prime exit step generation lead='):
            evidence.append(line[:1024])
            remaining = 0
        elif re.match(r'^Reactor [\d.]+ busy for [\d.]+ with:', line):
            evidence.append(line[:120])
            remaining = 8
        elif remaining and re.match(r"^- '[\w.<>]+ \([\w.]+:\d+\)'", line):
            evidence.append(line[:160])
            remaining -= 1
        else:
            remaining = 0
            if re.match(r"^MCU '[\w -]+' shutdown: Timer too close", line):
                evidence.append(line[:120])
    return evidence[-32:]


class UpdateStatus:
    def __init__(self, config):
        self.server = config.get_server()
        self.announcements = self.server.load_component(config, 'announcements')
        self.folder = Path.home() / '.local/share/lugoware'
        self.folder.mkdir(parents=True, exist_ok=True)
        self.requests = {}
        self.timer = self.server.get_event_loop().register_timer(self.poll)
        self.server.register_event_handler('websockets:client_identified', self.client_identified)

        self._incident_times = {}
        self._incident_tasks = set()
        for event in ('shutdown', 'disconnect'):
            self.server.register_event_handler(
                'server:klippy_' + event, lambda *args, kind=event: self._incident(kind))

    def _incident(self, kind):
        try:
            now = time.monotonic()
            if now - self._incident_times.get(kind, -60.) < 15.:
                return
            self._incident_times[kind] = now
            task = start_recorder(kind)
            self._incident_tasks.add(task)
            task.add_done_callback(self._incident_tasks.discard)
        except Exception:
            logging.exception('Unable to schedule incident capture')

    def client_identified(self, connection):
        # Moonraker may finish while the browser is still reconnecting.
        if connection.client_data.get('type') == 'web':
            self.server.get_event_loop().delay_callback(
                1., self.replay_completion, connection, getattr(self, '_completion_epoch', 0))

    def replay_completion(self, connection, epoch=None):
        # Live completion during the reconnect delay takes precedence.
        if epoch is not None and epoch != getattr(self, '_completion_epoch', 0):
            return
        if connection.is_closed:
            return
        try:
            ui = json.loads((self.folder / 'ui-install.json').read_text())
            if not ui.get('done') or not ui.get('message'):
                return
            manager = self.server.lookup_component('update_manager', None)
            if manager is not None and manager.cmd_helper.is_update_busy():
                return
            runs = {}
            for channel, started in ui['channels'].items():
                if channel not in ('config', 'system'):
                    return
                state = json.loads((self.folder / (channel + '-status.json')).read_text())
                if state['state'] not in ('complete', 'failed') or int(state['run_id']) / 1e9 < started:
                    return
                if state['run_id'] != ui.get('runs', {}).get(channel, state['run_id']):
                    return
                # Do not reopen dialogs for historical installations on a later visit.
                if not 0 <= time.time() - state['time'] <= 900:
                    return
                runs[channel] = state['run_id']
            # Mainsail reloads the page on Close for 'full'. Keep that behavior
            # live, but use an ordinary component dialog for missed results.
            app = ui['application']
            if app == 'full':
                app = 'lugoware_system' if 'system' in runs else 'lugoware_config'
            connection.call_method('notify_update_response', [dict(
                message=ui['message'], application=app,
                lugoware_replay=True, lugoware_run=_run_key(runs),
                proc_id=ui['proc_id'], complete=True)])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    async def component_init(self):
        try:
            import asyncio
            fm = self.server.lookup_component('file_manager', None)
            app = self.server.lookup_component('application', None)
            limit = getattr(app, 'max_upload_size', None)
            stage_uploads(fm, self.folder, limit if isinstance(limit, int) and limit > 0 else 1024**3)
            if fm is not None:
                await asyncio.get_running_loop().run_in_executor(
                    None, clean_uploads, self.folder / 'upload-staging')
        except Exception:
            logging.exception('Upload staging unavailable')
        manager = self.server.lookup_component('update_manager', None)
        if manager is not None:
            helper = manager.cmd_helper
            original = helper.notify_update_response

            def notify(resp, is_complete=False):
                message = resp.decode() if isinstance(resp, bytes) else resp
                app = helper.cur_update_app
                proc = helper.cur_update_id
                channel = app.removeprefix('lugoware_') if app else ''
                match = re.search(r'Git Repo lugoware_(config|system):', message)
                if app == 'full' and match:
                    channel = match.group(1)
                if channel in ('config', 'system'):
                    key = (proc, channel)
                    started = self.requests.setdefault(key, time.time())
                    if not self.ui_pending(proc):
                        self.queue_ui(app, proc, channel, started)
                    # Git success only queues installation. Keep the update dialog open.
                    if is_complete and ('Update Finished' in message or 'Reinstall Complete' in message):
                        self.queue_ui(app, proc, channel, started)
                        original('lugoware_' + channel + ': 다운로드 완료 — 실제 설치 진행 중입니다. 완료 알림을 기다려 주세요.', False)
                        return
                if app == 'full' and is_complete and 'Full Update Complete' in message and self.ui_pending(proc):
                    original('다운로드 완료 — LUGOWARE 실제 설치 및 검증을 기다리는 중입니다.', False)
                    return
                original(resp, is_complete)

            helper.notify_update_response = notify
            for channel in ('config', 'system'):
                updater = getattr(manager, 'updaters', {}).get('lugoware_' + channel)
                if updater is not None:
                    self.enable_retry(updater, channel)
        self.timer.start()

    def failed_install(self, channel):
        try:
            data = json.loads((self.folder / (channel + '-status.json')).read_text())
            if (channel == 'system' and data.get('state') == 'complete'
                    and (self.folder/'sensor-pending.json').is_file()):
                return dict(data, sensor_pending=True)
            return data if data.get('state') == 'failed' else None
        except (OSError, ValueError):
            return None

    def enable_retry(self, updater, channel):
        if getattr(updater, '_lugoware_retry_enabled', False):
            return
        original_status = updater.get_update_status
        original_update = updater.update

        def status():
            data = dict(original_status())
            failed = self.failed_install(channel)
            if failed:
                data['installation_pending'] = True
                data['warnings'] = list(data.get('warnings', [])) + [
                    '센서 점검 후 업데이트를 다시 눌러 검증하세요.' if failed.get('sensor_pending') else
                    '설치 실패: 원인을 해결한 뒤 업데이트를 다시 누르세요. 다운로드된 Git 버전은 최신일 수 있습니다.']
                # Mainsail enables Git update buttons from this list. This is an
                # explicitly labelled install task for the real downloaded commit,
                # not a fabricated version or a repository reset.
                if not data.get('commits_behind'):
                    data['commits_behind'] = [dict(
                        sha=data.get('current_hash', ''), author='LUGOWARE installer',
                        date=str(int(failed.get('time', time.time()))),
                        subject='센서 확인 후 동작 재검증' if failed.get('sensor_pending') else '설치 재시도 — 다운로드 완료, 실제 설치 미완료',
                        message=failed.get('detail', ''), tag=None)]
            return data

        async def update():
            await updater.repo.wait_for_refresh()
            if not self.failed_install(channel) or not updater.repo.is_current():
                return await original_update()
            info = original_status()
            if not info.get('is_valid', True) or updater.repo.is_dirty():
                return await original_update()
            updater.notify_status('Retrying failed installation; Git checkout unchanged...')
            await updater.restart_service()
            updater.notify_status('Update Finished...', is_complete=True)
            return True

        updater.get_update_status = status
        updater.update = update
        updater._lugoware_retry_enabled = True

    def ui_pending(self, proc):
        try:
            data = json.loads((self.folder / 'ui-install.json').read_text())
            return data['proc_id'] == proc and not data.get('done')
        except (OSError, ValueError, KeyError):
            return False

    def queue_ui(self, app, proc, channel, started):
        path = self.folder / 'ui-install.json'
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        if data.get('proc_id') != proc or data.get('done'):
            data = dict(application=app, proc_id=proc, channels={}, done=False)
        data['channels'][channel] = started
        path.write_text(json.dumps(data))

    def stage(self, channel, data):
        if data['state'] != 'running':
            return data['detail']
        path = Path.home() / 'printer_data/logs' / ('lugoware_' + channel + '.log')
        try:
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 32768))
                text = stream.read().decode('utf-8', errors='replace')
            text = text.rsplit('queued:', 1)[-1]
            lines = [line.strip() for line in text.splitlines() if line.startswith(('[', 'Applying latest', 'System and model'))]
            return lines[-1] if lines else data['detail']
        except OSError:
            return data['detail']

    def update_dialog(self, states):
        path = self.folder / 'ui-install.json'
        try:
            ui = json.loads(path.read_text())
            if ui.get('done'):
                return
            manager = self.server.lookup_component('update_manager', None)
            if ui['application'] == 'full' and manager is not None and manager.cmd_helper.is_update_busy():
                return
            current = []
            for channel, started in ui['channels'].items():
                data = states.get(channel)
                # Never treat a prior installation's success as this run's result.
                if not data or int(data['run_id']) / 1e9 < started:
                    return
                current.append((channel, data))
            failed = any(d['state'] == 'failed' for _, d in current)
            done = failed or all(d['state'] == 'complete' for _, d in current)
            message = '\n'.join('lugoware_' + c + ': ' + self.describe(c, d) for c, d in current)
            if message == ui.get('message') and done == ui.get('done'):
                return
            runs = {c: d['run_id'] for c, d in current}
            event = dict(message=message, application=ui['application'], proc_id=ui['proc_id'], complete=done)
            if done:
                event['lugoware_run'] = _run_key(runs)
                self._completion_epoch = getattr(self, '_completion_epoch', 0) + 1
            self.server.send_event('update_manager:update_response', event)
            ui.update(message=message, done=done, runs=runs)
            path.write_text(json.dumps(ui))
        except (OSError, ValueError, KeyError):
            pass

    def describe(self, channel, data):
        if data['state'] == 'complete' and (
                data.get('detail', '').startswith('installed_sensor_pending:')
                or (self.folder/'sensor-pending.json').is_file()):
            return '설치 반영 · 센서 확인 및 동작 검증 대기 / Sensor check pending. Do not heat or print.'
        labels = {'queued': '설치 대기 중', 'running': '설치 진행 중',
                  'complete': '업데이트 완료 — 실제 설치 및 검증 완료', 'failed': '설치 실패 — 업데이트 미완료'}
        return labels.get(data['state'], data['state']) + '\n' + self.stage(channel, data)

    async def remove_previous(self, entry_id):
        try:
            await self.announcements.remove_announcement(entry_id)
        except Exception:
            pass

    def poll(self, eventtime):
        states = {}
        for channel in ('config', 'system'):
            path = self.folder / (channel + '-status.json')
            seen = self.folder / (channel + '-announced.txt')
            entry_path = self.folder / (channel + '-announcement-id.txt')
            try:
                data = json.loads(path.read_text())
                states[channel] = data
                description = self.describe(channel, data)
                key = data['run_id'] + ':' + description
                if seen.exists() and seen.read_text() == key:
                    continue
                entry = self.announcements.add_internal_announcement(
                    'lugoware_' + channel + ': ' + description.split('\n')[0],
                    description + '\n상세 로그: ' + data['log'], '',
                    'high' if data['state'] == 'failed' else 'normal', 'lugoware_' + channel)
                if isinstance(entry, dict) and 'entry_id' in entry:
                    if entry_path.exists():
                        self.server.get_event_loop().create_task(self.remove_previous(entry_path.read_text()))
                    entry_path.write_text(entry['entry_id'])
                seen.write_text(key)
            except (OSError, ValueError, KeyError):
                pass
            except Exception:
                logging.exception('LUGOWARE announcement failed; keep polling installation status')
        try:
            self.update_dialog(states)
        except Exception:
            logging.exception('LUGOWARE update dialog delivery failed; retry on next poll')
        signature = tuple((c, d.get('run_id'), d.get('state')) for c, d in sorted(states.items()))
        if signature != getattr(self, '_retry_signature', None):
            manager = self.server.lookup_component('update_manager', None)
            if manager is not None and getattr(manager, 'initial_refresh_complete', False):
                try:
                    manager.cmd_helper.notify_update_refreshed()
                    self._retry_signature = signature
                except Exception:
                    self._retry_signature = None
                    logging.exception('LUGOWARE retry-button refresh failed; retry on next poll')
        return eventtime + 2.


def load_component(config):
    return UpdateStatus(config)


# Fault-only recorder. It runs outside Klipper and never queries the printer.
def _command(*args):
    import subprocess
    try:
        proc = subprocess.run(args, timeout=1.2, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if not proc.returncode and proc.stdout.strip():
            return proc.stdout[-12288:].decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired):
        pass
    return 'unavailable'


def _tail(path, limit):
    try:
        with path.open('rb') as src:
            if str(path).startswith(('/sys/', '/proc/')):
                return src.read(limit).decode('utf8', 'replace')
            src.seek(max(0, src.seek(0, 2) - limit))
            return src.read(limit).decode('utf8', 'replace')
    except OSError:
        return ''



def fault_chain(recent, service):
    # Ignore old sessions and unrelated tracebacks preceding the actual shutdown.
    chain = []
    for line in recent:
        if line.startswith(('Starting Klippy', 'Start printer at ')):
            chain.clear()
        elif line.startswith('Transition to shutdown state: '):
            chain.append(line.split(': ', 1)[1][:360])
        elif chain and line.startswith(('reactor.ReactorError:', 'ReactorError:')):
            chain.append(line[:200])
    fields = dict(x.split('=', 1) for x in service.splitlines() if '=' in x)
    status = fields.get('ExecMainStatus', '')
    result = fields.get('Result')
    if result in ('signal', 'core-dump') and status.isdigit():
        chain.append('SIGSEGV' if status == '11' else 'signal ' + status)
    elif result == 'exit-code' and status.isdigit():
        chain.append('exit ' + status)
    return list(dict.fromkeys(chain))[:8]


def add_fault_context(report, recent, logs):
    report['boot_id'] = _tail(Path('/proc/sys/kernel/random/boot_id'), 64).strip()
    report['fault_chain'] = fault_chain(recent, report['service'])
    pid = re.search(r'(?m)^ExecMainPID=([1-9]\d*)$', report['service'])
    if not pid or 'SIGSEGV' not in report['fault_chain']:
        return
    path = logs/'lugoware_incidents'/('fault-' + pid[1] + '.log')
    if path.is_symlink() or not path.is_file():
        return
    trace = _tail(path, 32768)
    if 'Fatal Python error:' in trace:
        report['fault_trace'] = trace


def record_incident(home, event):
    import os
    import datetime
    import fcntl
    logs = home / 'printer_data/logs'
    dest = logs / 'lugoware_incidents'
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    if dest.is_symlink():
        return
    now = datetime.datetime.now(datetime.timezone.utc)
    report = dict(event=event, utc=now.isoformat(), monotonic=time.monotonic())
    report['service'] = _command('systemctl', 'show', 'klipper.service', '--no-pager',
        '--property=Result,ActiveState,SubState,ExecMainCode,ExecMainStatus,ExecMainPID,NRestarts')
    report['memory'] = [s for s in _tail(Path('/proc/meminfo'), 8192).splitlines()
                        if s.startswith(('MemTotal:', 'MemAvailable:', 'SwapFree:'))]
    report['load'] = _tail(Path('/proc/loadavg'), 256).strip()
    recent = _tail(logs/'klippy.log', 196608).splitlines()
    add_fault_context(report, recent, logs)
    report['timing'] = delay_evidence(recent)
    report['klipper'] = [s[:1300] for s in recent
                         if s.startswith(('Stats ', 'Transition to shutdown state:',
                                          'Lost communication with MCU', 'MCU error during connect',
                                          'Traceback (most recent call last)', 'Starting Klippy'))][-8:]
    report['usb'] = {}
    for path in sorted(Path('/sys/bus/usb/devices').glob('*/idVendor'))[:32]:
        report['usb'][path.parent.name] = [_tail(path.parent/k, 128).strip()
                                           for k in ('idVendor', 'idProduct', 'product')]
    for name, selector in [('kernel', ['-k']), ('journal', ['-u', 'klipper.service'])]:
        lines = _command('journalctl', *selector, '--since=-90s', '-n', '80',
                         '--no-pager', '-o', 'short-iso')
        report[name] = [s[:380] for s in lines.splitlines() if re.search(
            r'unavailable|usb|oom|killed process|out of memory|segfault|exited|signal|failed|'
            r'watchdog|panic|voltage|mmcblk|I/O error|restart|core.dump|ext4-fs', s, re.I)][-18:]
    # Serialize only the atomic file replacement and rotation. Never touch other logs.
    with (dest/'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # Coarse clocks may issue the same timestamp for separate incidents.
        # Keep the filename format for existing download and retention tools.
        stamp = now
        while True:
            final = dest / ('event-' + stamp.strftime('%Y%m%dT%H%M%S%f') + '-' + event + '.json')
            if not final.exists() and not final.is_symlink():
                break
            stamp += datetime.timedelta(microseconds=1)
        tmp = dest/'.event.pending'
        tmp.unlink(missing_ok=True)
        try:
            with tmp.open('x', encoding='utf8') as out:
                json.dump(report, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, final)
            # Reserve a slot for this write even after the wall clock moved back.
            owned = [p for p in dest.glob('event-*.json')
                     if p != final and not p.is_symlink() and p.is_file() and re.fullmatch(
                r'event-\d{8}T\d{12}-(shutdown|disconnect)\.json', p.name)]
            owned.sort(key=lambda p: (p.stat().st_mtime_ns, p.name))
            for old in owned[:-11]:
                old.unlink(missing_ok=True)
        finally:
            tmp.unlink(missing_ok=True)


async def _capture(event):
    import asyncio
    import sys
    import subprocess
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, '-I', '-B', __file__, '--incident', event,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            rc = await asyncio.wait_for(proc.wait(), 6.)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return
        if rc:
            logging.warning('Incident capture unavailable (%s)', rc)
    except Exception:
        logging.exception('Incident capture failed')


def start_recorder(event):
    import asyncio
    return asyncio.get_running_loop().create_task(_capture(event))


if __name__ == '__main__':
    import os
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == '--incident' and sys.argv[2] in ('shutdown', 'disconnect'):
        os.umask(0o077)
        os.nice(15)
        record_incident(Path.home(), sys.argv[2])
