"""Passive motion snapshots. Only the reactor reads Klipper, only the worker touches disk."""
from collections import deque
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import threading
import time


class DailyLog:
    def __init__(self, root):
        self.root = root
        self.day = None

    def rotate(self, day):
        if day == self.day:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        cutoff = day - timedelta(days=4)
        for path in sorted(self.root.glob('lugoware_motor_monitor_*.log')):
            match = re.fullmatch(r'lugoware_motor_monitor_(\d{4}-\d\d-\d\d)\.log', path.name)
            if not match or path.is_symlink() or not path.is_file():
                continue
            try:
                stamp = date.fromisoformat(match[1])
            except ValueError:
                continue
            if stamp < cutoff:
                path.unlink(missing_ok=True)
        self.day = day

    def write(self, stamp, row):
        self.rotate(stamp.date())
        path = self.root / ('lugoware_motor_monitor_%s.log' % self.day)
        line = json.dumps(dict(row, time=stamp.isoformat(timespec='milliseconds')),
                          separators=(',', ':'), allow_nan=False)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
        with open(path, 'a', encoding='utf-8', opener=lambda p, _: os.open(p, flags, 0o640)) as f:
            f.write(line + '\n')


WARN = ('otpw', 'ot', 's2ga', 's2gb', 's2vsa', 's2vsb', 'drv_err', 'uv_cp',
        'ola', 'olb', 'stallguard', 't120', 't143', 't150', 't157')


class Shadow151:
    """No printer reference. Summaries span the interval since the previous log."""
    def __init__(self):
        self.cursor = None
        self.prev = None
        self.levels = {}
        self.groups = {}
        self.peak = None
        self.missed = self.errors = 0

    def observe(self, now, recent, phase, tool, ok):
        from itertools import islice
        if not ok or phase not in ('normal', 'docked') or not tool:
            self.prev = None
            ok = False
        if not recent:
            self.prev = None
            return
        fresh = []
        for r in islice(reversed(recent), 32):
            if self.cursor is not None and r[0] <= self.cursor:
                break
            fresh.append(r)
        for i,t,tag,axis,v,sg,flag,kind,floor,raw in reversed(fresh):
            if self.cursor is not None and i != self.cursor+1:
                self.missed += max(0,i-self.cursor-1)
                self.prev = None
            self.cursor = i
            if not 0 <= now-t <= .4:
                self.missed += 1
                self.prev = None
                continue
            valid = (kind in ('exact','speed_advisory','ramp_advisory',
                               'mixed_advisory','z_advisory')
                     and floor and 0 < floor < 1023 and 0 <= sg < 1023
                     and 20 <= abs(v) <= 700.01 and axis in ('X','Y')
                     and not raw & 0x9e004000 and raw & 0x1f0000)
            # Group columns: sample count, min SG, matched count, low count.
            category = phase if phase not in ('normal','docked') else kind
            label = '%s/%s%s' % (category,axis,'+' if v>0 else '-')
            g = self.groups.setdefault(label,[0,1023,0,0])
            g[0] += 1
            g[1] = min(g[1],sg)
            if valid:
                g[2] += 1
                g[3] += int(sg <= floor*1.15)
            if not (ok and valid and tag == 'T%d'%tool and sg <= floor*1.15):
                self.prev = None
                continue
            key = (tag,phase,axis,kind,v>0,floor)
            old = self.prev
            n = 1
            if (old and old[0]==key and .008 <= t-old[1] <= .065
                    and abs(v-old[2]) <= max(5,abs(v)*.1)):
                n = old[3]+1
            self.prev = (key,t,v,n)
            if n in (3,5):
                self.levels.setdefault(axis,[0,0])[int(n==5)] += 1
            if n in (3,5) and (not self.peak or self.peak['consecutive'] < n):
                self.peak = dict(sample=i,mono=t,tool=tool,axis=axis,kind=kind,
                                 velocity=v,sg=sg,floor=floor,consecutive=n,
                                 speed_pct=85 if n==5 else 100,
                                 accel_pct=65 if n==5 else 80)

    def report(self):
        data = dict(virtual_only=True,levels=self.levels,groups=self.groups,peak=self.peak,
                    missed=self.missed,errors=self.errors)
        self.levels = {}
        self.groups = {}
        self.peak = None
        return data


class MotorMonitor:
    def __init__(self, printer, root):
        self.shadow_job = None
        self.shadow = Shadow151()
        self.printer = printer
        self.log = DailyLog(root)
        self.pending = deque(maxlen=64)
        self.wake = threading.Event()
        self.closed = False
        self.dropped = 0
        self.write_errors = self.last_margin_count = 0
        self.previous = self.last = None
        self.next_sample = 0.
        self.low_rows = deque(maxlen=5)
        self.seen = {}
        self.notified = {}
        self.job_key = self.feed = None
        self.cursor = self.notice_errors = self.review_errors = 0
        self.follow = None
        self.fast = False
        self.drivers = {}
        for axis in 'xy':
            for chip in ('tmc5160', 'tmc2209', 'tmc2130', 'tmc2208', 'tmc2240'):
                obj = printer.lookup_object(chip + ' stepper_' + axis, None)
                if obj is not None:
                    self.drivers[axis] = (chip, obj)
                    break

    def start(self):
        reactor = self.printer.get_reactor()
        self.printer.register_event_handler('klippy:shutdown', self.shutdown)
        self.printer.register_event_handler('klippy:disconnect', self.close)
        self.worker = threading.Thread(target=self.run, name='motor-log', daemon=True)
        self.worker.start()
        logging.info('FLEX4 advisory v1 + shadow151 active; motion and heater control unchanged')
        reactor.register_timer(self.tick, reactor.monotonic() + 1.)

    def status(self, key, now):
        obj = self.printer.lookup_object(key, None)
        return obj.get_status(now) if obj is not None else {}

    def driver(self, axis, now):
        model, obj = self.drivers.get(axis, (None, None))
        info = obj.get_status(now) if obj is not None else {}
        raw = info.get('drv_status')
        fields = raw or {}
        # TMC2209 SG_RESULT needs an extra read. Never poll it. Klipper
        # omits zero-valued fields, so absence cannot be decoded as zero.
        sg = None
        if model in ('tmc5160', 'tmc2130') and not (fields.get('stealth') or fields.get('stst')):
            sg = fields.get('sg_result')
        return dict(model=model, run_A=info.get('run_current'), hold_A=info.get('hold_current'),
                    available=raw is not None, temp_C=info.get('temperature'), sg_result=sg,
                    flags=[k for k in WARN if fields.get(k)])

    def tick(self, now):
        try:
            if not self.closed:
                self.sample(now)
        except Exception:
            if not getattr(self, 'warned', False):
                self.warned = True
                logging.exception('Motor monitor sample skipped')
        return now + (.2 if self.fast else 1.)

    # Independent observer, no motion commands or register reads.
    def review(self, now, job, phase, tool, guard):
        import itertools
        controls = self.status('gcode_macro TOOL_STATE', now)
        sensor = self.status('print_sensor', now)
        attached = self.status('filament_switch_sensor toolhead_sensor', now)
        eligible = (job.get('state') == 'printing' and phase in ('normal','docked')
                    and tool and not controls.get('changing')
                    and attached.get('filament_detected') is True
                    and not self.status('pause_resume', now).get('is_paused'))
        key = (job.get('filename'), tool) if eligible else None
        if not key or key != self.job_key:
            self.low_rows.clear()
            self.feed = None
            self.cursor = guard.get('samples', 0)
            self.job_key = key
        alerts = []
        evidence = {}
        for field, detail in [('suspicions','last_suspicion'),('trend_events','last_trend'),
                              ('dock_events','last_dock'),('margin_events','last_margin')]:
            value = guard.get(field, 0)
            if value > self.seen.get(field, value) and guard.get(detail):
                evidence[field] = guard[detail]
            self.seen[field] = value
        obj = self.printer.lookup_object('flex_xy_guard', None)
        recent = getattr(obj, 'recent', ())
        try:
            if not self.fast or self.shadow.cursor is None:
                self.shadow.cursor = recent[-1][0] if recent else guard.get('samples',0)
                self.shadow.prev = None
            elif key and key != self.shadow_job:
                self.shadow.cursor = recent[-1][0] if recent else guard.get('samples',0)
                self.shadow.prev = None
            self.shadow_job = key
            self.shadow.observe(now, recent, phase, tool,
                                eligible and guard.get('state') == 'monitoring')
        except Exception:
            self.shadow.errors += 1
            self.shadow.prev = None
        fresh = []
        if eligible and guard.get('state') == 'monitoring':
            for r in itertools.islice(reversed(recent), 32):
                if r[0] <= self.cursor or now-r[1] > .4:
                    break
                fresh.append(r)
            for r in reversed(fresh):
                i, t, tag, axis, v, sg, flag, reason, floor, raw = r
                if self.low_rows:
                    prev = self.low_rows[-1]
                    if (prev[0]+1 != i or not .008 <= t-prev[1] <= .065
                            or prev[2:5] != r[2:5] or prev[8] != floor):
                        self.low_rows.clear()
                if (tag != 'T%d' % tool or reason != 'exact' or not floor
                        or not 0 <= now-t <= .4 or not 0 <= sg <= floor*1.15):
                    self.low_rows.clear()
                    continue
                self.low_rows.append(r)
                if len(self.low_rows)==5 and t-self.low_rows[0][1]>=.07:
                    self.notice(now, alerts, 'xy_margin', axis, tool,
                                dict(axis=axis, speed=v, sg=[x[5] for x in self.low_rows],
                                     floor=floor, sample=i, sample_time=t))
        else:
            self.low_rows.clear()
        if recent:
            self.cursor = recent[-1][0]
        data = dict(enabled=bool(sensor.get('enabled')), active=bool(sensor.get('active')))
        if eligible and data['active']:
            enc = self.printer.lookup_object('filament_motion_sensor encoder_sensor', None)
            if enc is not None and enc.filament_runout_pos is not None:
                mark = enc.filament_runout_pos
                length = enc.detection_length
                pos = enc._get_extruder_pos(now)
                gap = pos - mark + length
                data.update(gap_mm=round(gap,3), limit_mm=length)
                prev = self.feed
                self.feed = (now,mark,pos,gap)
                if (prev and 0 < now-prev[0] <= .4 and pos>prev[2] and gap>0
                        and (gap>=length or (prev[1]==mark and prev[3]>=length*.8
                                             and gap>=length*.8))):
                    self.notice(now,alerts,'feed_gap','E',tool,data.copy())
        else:
            self.feed = None
        trace = [list(r[:9]) for r in reversed(fresh[:10])] if alerts or evidence else []
        return alerts, evidence, trace, data

    def notice(self, now, alerts, code, axis, tool, detail):
        key = (code,axis,tool)
        if now-self.notified.get(key,-100.) < 30.:
            return
        self.notified[key] = now
        detail.update(code=code, tool=tool)
        alerts.append(detail)
        try:
            self.printer.lookup_object('gcode').respond_info(
                'FLEX4 advisory: %s T%d %s (check motor monitor log)' % (code,tool,axis))
        except Exception:
            self.notice_errors += 1


    def sample(self, now):
        job = self.status('print_stats', now)
        state = job.get('state')
        fast = self.status('fast_cancel', now)
        phase = fast.get('phase', 'normal')
        active = state in ('printing', 'paused') or phase in ('docking','parking','priming')
        self.fast = state == 'printing' and self.printer.lookup_object('flex_xy_guard', None) is not None
        if not active and self.previous is None:
            return
        x, y = self.driver('x', now), self.driver('y', now)
        slot = self.status('gcode_macro TOOL_STATE', now).get('active_tool')
        tool = int(slot)+1 if slot in range(4) else None
        signature = (state, phase, tool, x['flags'], y['flags'], x['available'], y['available'],
                     x['run_A'], y['run_A'], job.get('filename'))
        # Consume only the existing guard snapshot. No additional SPI.
        guard = self.status('flex_xy_guard', now)
        count = guard.get('margin_events', 0)
        alerts, evidence, trace, feed = [], {}, [], {}
        try:
            alerts, evidence, trace, feed = self.review(now, job, phase, tool, guard)
        except Exception:
            self.review_errors += 1
            self.low_rows.clear()
            self.feed = None
        signature += (count, guard.get('state'), guard.get('trips'), guard.get('recovery'),
                      feed.get('active'))
        if alerts or evidence:
            self.follow = now + 1.
        due = self.follow is not None and now >= self.follow
        if due or not active:
            self.follow = None
        # Flush the first virtual intervention promptly. Limit extra writes to 1 Hz.
        simulated = self.shadow.peak and now >= self.next_sample - 4.
        if not (alerts or evidence or due or simulated) and signature == self.previous and now < self.next_sample:
            return
        motion = self.status('motion_report', now)
        head = self.status('toolhead', now)
        pos = motion.get('live_position')
        xyz = pos if pos is not None else head.get('position', ())
        self.last = dict(event='change' if signature != self.previous else 'sample',
                         mono=round(now,3), state=state, phase=phase, tool=tool,
                         slot0=fast.get('tool'), layer=(job.get('info') or {}).get('current_layer'),
                         elapsed_s=round(job.get('print_duration',0.),2),
                         xyz=[round(v,3) for v in xyz[:3]], planned_live=pos is not None,
                         speed=motion.get('live_velocity'), accel_limit=head.get('max_accel'),
                         x=x, y=y)
        if count > self.last_margin_count and guard.get('last_margin'):
            self.last['xy_event'] = dict(guard['last_margin'])
        self.last_margin_count = count
        if count or guard.get('margin_recovered'):
            self.last.update(xy_count=count, xy_recovered=guard.get('margin_recovered',0))
        self.last.update(release="M5P", feed=feed, guard={k:guard[k] for k in
            ('state','samples','compared','warnings','suspicions','trips','trend_events','recovery')
            if k in guard}, observer_errors=self.review_errors, notice_errors=self.notice_errors)
        if alerts or evidence:
            self.last.update(alerts=alerts,evidence=evidence,trace=trace)
        elif due:
            self.last['follow_up']=True
        self.last["shadow151"] = self.shadow.report()
        self.enqueue(self.last)
        if alerts or evidence:self.wake.set()
        self.previous = signature if active else None
        self.next_sample = now + (30. if state == 'paused' else 5.)

    def enqueue(self, row):
        if len(self.pending) == self.pending.maxlen:
            self.dropped += 1
        self.pending.append((time.time(), dict(row, dropped=self.dropped)))

    def shutdown(self, *args):
        self.enqueue(dict(event='shutdown', last_sample=self.last))
        self.wake.set()

    def close(self, *args):
        self.closed = True
        self.wake.set()
        self.worker.join(timeout=.25)

    def run(self):
        retry = 0.
        while True:
            try:
                while self.pending:
                    stamp, row = self.pending.popleft()
                    self.log.write(datetime.fromtimestamp(stamp).astimezone(), row)
                self.log.rotate(date.today())
            except Exception:
                self.write_errors += 1
                if time.monotonic() >= retry:
                    logging.exception('Motor monitor storage unavailable')
                    retry = time.monotonic() + 300.
            if self.closed:
                if not self.pending:
                    return
                continue
            self.wake.wait(5.)
            self.wake.clear()
