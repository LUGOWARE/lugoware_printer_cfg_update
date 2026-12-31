import json
import socket
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0, str(ROOT))
import screen_restart_schedule as sch


def status(printing=True):
    return dict(print_stats=dict(state='printing' if printing else 'standby', filename='test.gcode'),
                idle_timeout=dict(state='Printing' if printing else 'Idle'),
                virtual_sdcard=dict(is_active=printing), webhooks=dict(state='ready'),
                pause_resume=dict(is_paused=False), lugo_recovery=dict(available=False, recovering=False, error=''),
                fast_cancel=dict(cleaning=False, requested=False, aux_inspection='', phase='normal'))


class ClockTests(unittest.TestCase):
    def test_tool_supervision(self):
        s = status(False)
        s['lugo_diagnostics'] = dict(active=True, kind='toolchange')
        self.assertIsNone(sch.classify(s))
        s['lugo_diagnostics']['active'] = False
        self.assertEqual(sch.classify(s), ('idle', 'standby'))

    def test_wall_clock(self):
        for h in range(24):
            for sec in (0, 1, 4, 5, 20):
                now = time.mktime((2026, 12, 31, h, 59, sec, 0, 0, -1))
                self.assertEqual(sch.deadline(now), now+60-sec if h%6 == 5 and sec < 5 else None)
        self.assertIsNone(sch.deadline(time.mktime((2026, 12, 31, 8, 9, 0, 0, 0, -1))))

    def test_recovery_vetoes(self):
        for printing in (False, True):
            self.assertTrue(sch.classify(status(printing)))
            for key, field, bad in [
                    ('webhooks','state','shutdown'), ('pause_resume','is_paused',True),
                    ('print_stats','state','paused'), ('print_stats','state','error'),
                    ('virtual_sdcard','is_active',not printing), ('fast_cancel','requested',True),
                    ('fast_cancel','cleaning',True), ('fast_cancel','aux_inspection','inspect'),
                    ('lugo_recovery','available',True), ('lugo_recovery','recovering',True),
                    ('lugo_recovery','error','failed')]:
                data = status(printing)
                data[key][field] = bad
                self.assertIsNone(sch.classify(data), (key, field))
            for phase in ('dock_sensor_hold', 'shutdown', 'docking', 'priming', 'parking'):
                data = status(printing)
                data['fast_cancel']['phase'] = phase
                self.assertIsNone(sch.classify(data))

    def test_slot(self):
        for printing in (True, False):
            for mode in ('ok','pause','cancel','job','busy','lost','stale','late','restart','deadline','last','jump'):
                with self.subTest(printing=printing, mode=mode), tempfile.TemporaryDirectory() as d:
                    clock = [2.]
                    def snap():
                        if mode == 'busy' or (mode == 'pause' and clock[0] > 5) or (
                                mode == 'deadline' and clock[0] >= 60):
                            return None
                        data = status(printing)
                        if mode == 'cancel' and clock[0] > 15:
                            data['fast_cancel']['requested'] = True
                        if mode == 'job' and clock[0] > 15:
                            return ('printing','different')
                        return sch.classify(data)
                    def receive(*args):
                        clock[0] = round(clock[0]+.1, 1)
                        self.assertLess(clock[0], 62)
                        if mode == 'lost' or (mode == 'last' and clock[0] > 60):
                            return None
                        pid = 9 if mode == 'restart' and clock[0] > 50 else 1
                        stamp = clock[0]-int(mode=='stale')
                        return pid, ('60:%f' % stamp).encode()
                    def wall():
                        return clock[0]+(2 if mode == 'jump' and clock[0] > 30 else 0)
                    if mode == 'late':
                        clock[0] = 6
                    with patch.object(sch,'snapshot',snap), patch.object(sch,'peer',receive), \
                            patch.object(sch,'time',N(time=wall,monotonic=lambda:clock[0])), \
                            patch.object(sch.subprocess,'run') as run:
                        sch.run_slot(Path(d),60,'group',Mock())
                    if mode == 'ok':
                        run.assert_called_once_with(['/usr/bin/systemctl','try-restart','KlipperScreen.service'],check=True)
                        self.assertTrue(60 <= clock[0] < 61)
                    else:
                        run.assert_not_called()

    def test_unit(self):
        group = '/system.slice/KlipperScreen.service'
        with patch.object(sch.subprocess, 'check_output') as show:
            show.return_value = 'ActiveState=active\nControlGroup='+group
            self.assertEqual(sch.screen_only(), group)
            for prop in ('ConsistsOf', 'BoundBy', 'PropagatesStopTo'):
                show.return_value = 'ActiveState=active\nControlGroup='+group+'\n'+prop+'=klipper.service'
                self.assertIsNone(sch.screen_only())

    def test_peer(self):
        sock = Mock()
        sock.recvmsg.return_value = (b'60:0',[(1,2,struct.pack('3i',11,1,1))],0,None)
        with patch.object(sch,'socket',N(CMSG_SPACE=lambda n:n, SOL_SOCKET=1, SCM_CREDENTIALS=2)), \
                patch.object(sch,'Path') as proc:
            proc.return_value.read_text.return_value = '0::/test'
            self.assertEqual(sch.peer(sock,'/test'),(11,b'60:0'))
            self.assertIsNone(sch.peer(sock,'/other'))

    def test_input(self):
        types = N(**{n:n for n in 'BUTTON_PRESS BUTTON_RELEASE KEY_PRESS KEY_RELEASE TOUCH_BEGIN TOUCH_END TOUCH_CANCEL TOUCH_UPDATE SCROLL GRAB_BROKEN'.split()})
        gtk = N(Widget=object, grab_get_current=lambda:None, Window=N(list_toplevels=lambda:[]))
        gi = N(GLib=Mock(),GObject=N(add_emission_hook=lambda *args:1), Gdk=N(EventType=types), Gtk=gtk)
        ns = {}
        with patch.dict(sys.modules, {'gi':N(repository=gi), 'gi.repository':gi}):
            exec((ROOT/'print_features/restart_notice.py').read_bytes(), ns)
        s = N(dialogs=[], keyboard=None, popup_message=None, _cur_panels=['job_status'],
              _ws=N(connected=True), lock_screen=N(lock_box=None))
        activity = ns['Activity'](s)
        activity.last -= 11
        self.assertTrue(activity.ready('printing'))
        for attr, value in [('dialogs',[1]), ('keyboard',1), ('popup_message',1),
                            ('_cur_panels',['move']), ('_ws',N(connected=False))]:
            with patch.object(s,attr,value):
                self.assertFalse(activity.ready('printing'))
        for start,end in [('TOUCH_BEGIN','TOUCH_END'),('BUTTON_PRESS','BUTTON_RELEASE'),('KEY_PRESS','KEY_RELEASE')]:
            self.assertTrue(activity.event(None,N(type=start)))
            activity.last -= 11
            self.assertFalse(activity.ready('printing'))
            activity.event(None,N(type=end))
            self.assertFalse(activity.ready('printing'))
            activity.last -= 11
            self.assertTrue(activity.ready('printing'))

    def test_existing_service_refreshes_script_without_changing_cron(self):
        import os
        import subprocess
        import update_sudo
        s = (ROOT/'apply.sh').read_text(encoding='utf8')
        s = s[s.index('# The service updater refreshes'):s.index('sudo crontab -l >')]
        s = s.replace('/opt/lugoware/screen-restart/schedule.py', '"$BACKUP_DIR/schedule.py"')
        for state in ('legacy', 'old', 'same'):
            with tempfile.TemporaryDirectory() as folder:
                p = Path(folder)
                for name in ('root.crontab','root.crontab.new'):
                    (p/name).write_text('same')
                (p/'screen_restart_schedule.py').write_text('updated')
                if state != 'legacy':
                    (p/'schedule.py').write_text('old' if state == 'old' else 'updated')
                prefix = 'status(){ :; }\nsudo(){ echo "$1 $(basename "$2")"; }\n'
                out = subprocess.check_output(['bash','-eu','-c',prefix+s],text=True,
                    env=dict(os.environ, BACKUP_DIR=folder, ASSET_DIR=folder,LUGOWARE_SYSTEM_ONLY='1'))
                self.assertEqual(out.strip(),'crontab root.crontab.new' if state == 'old' else '')
        self.assertEqual(update_sudo.translate(['crontab','/tmp/root.crontab.new']),['cron-ensure'])
