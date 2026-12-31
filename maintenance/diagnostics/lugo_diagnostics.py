"""Bounded, user-started appliance diagnostics. No test runs on load."""
from .lugo_factory_qc import FactoryQC, dual_nozzle
from .lugo_heater_profile import heater_profile
import json
import logging
import math
import statistics
import time
from pathlib import Path


RACK_ERROR = 'Check the mount, docks, sensors and printer state before retrying.'


class MountedTool(ValueError):
    pass


class ToolTest:
    """One verified PREPARE_ACTION at a time. Never queue the next tool."""
    def __init__(self, host, mask, count, heat, token):
        if (type(mask) is not int or not 1 <= mask <= 15 or type(count) is not int
                or not 1 <= count <= 1000 or type(heat) is not int or heat not in (0, 1)
                or not isinstance(token, str) or not token.isalnum() or len(token) != 32):
            raise ValueError(RACK_ERROR)
        self.h = host
        import uuid
        self.run_id = uuid.uuid4().hex
        self.supervised = False
        self.watch = self.watch_fd = None
        self.watch_seq = 0
        self.token = token
        self.slots = [i for i in range(4) if mask & (1 << i)]
        self.data = dict(mask=mask, count=count, heat=heat, done=0, total=count*len(self.slots))
        self.nozzle = host.printer.lookup_object('extruder').get_heater()
        self.fast = host.printer.lookup_object('fast_cancel')
        self.aux = getattr(self.fast, 'toolhead_adapter', None)
        settings = host.status('configfile')['settings']
        if bool(heater_profile(settings)['toolhead_pin']) != bool(self.aux):
            raise ValueError(RACK_ERROR)
        self.heaters = [self.nozzle] + ([self.aux.heater] if self.aux else [])
        self.manager = host.printer.lookup_object('heaters')
        self.outputs = tuple(self.manager.heaters.values())
        if not all(item in self.outputs for item in self.heaters):
            raise ValueError(RACK_ERROR)
        self.delayed = self.rechecked = False
        self.reason = None
        self.cut_pending = True
        self.confirmed = False
        self.owned = False
        self.lease = None
        from collections import deque
        self.samples = deque()
        self.now = host.reactor.monotonic
        self.until = self.now()+4.
        self.state = 'home'
        self.pose = self.check(-1, 0, stage='home')
        self.next_time = self.now()+.3


    def watch_start(self):
        import os, subprocess, sys
        path = Path(__file__).with_name('lugo_tool_watch.py')
        self.watch = subprocess.Popen(
            [sys.executable, '-I', '-B', str(path), str(os.getpid()), self.run_id],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0)
        fd = self.watch.stdout.fileno()
        os.set_blocking(fd, False)
        self.watch_fd = self.h.reactor.register_fd(fd, self.watch_read)

    def watch_read(self, eventtime):
        import os
        try:
            packet = os.read(self.watch.stdout.fileno(), 512)
            if not packet:
                raise ValueError('monitor exit')
            # Ignore buffered/late beats. A new GET must see our next sequence.
            seq, stamp = packet.split()
            self.beat(int(seq), time.monotonic()-float(stamp))
        except BlockingIOError:
            return
        except Exception:
            logging.exception('Tool monitor unavailable')
            self.until = self.now()
            self.watch_close()

    def beat(self, seq, age):
        now = self.now()
        if (not self.h.active or self.h.rack is not self or self.h.stop_requested
                or self.watch is None or self.watch.poll() is not None
                or now >= self.until or seq != self.watch_seq or not 0 <= age < 1.):
            return
        commands = self.h.gcode.get_status(now)['commands']
        if 'LUGO_DIAGNOSTICS_STOP' not in commands or 'M112' not in commands:
            self.until = now
            return
        self.watch_seq += 1
        self.confirmed = True
        self.until = min(self.view_until, now + 4. - age)

    def watch_close(self):
        if self.watch_fd is not None:
            self.h.reactor.unregister_fd(self.watch_fd)
            self.watch_fd = None
        child, self.watch = self.watch, None
        if child is not None:
            child.stdout.close()
            if child.poll() is None:
                child.terminate()
                def reap(eventtime):
                    return self.h.reactor.NEVER if child.poll() is not None else eventtime+.25
                self.h.reactor.register_timer(reap, self.now()+.25)

    def view(self, run_id):
        now = self.now()
        if self.supervised and run_id == self.run_id and now < self.until:
            self.view_until = now + 60.

    def poll(self):
        now = self.now()
        if self.h.stop_requested or now >= self.until:
            return
        if not self.supervised:
            self.confirmed = True
            self.until = now + 4.
            return
        self.view(self.run_id)
        if self.watch is None:
            try:
                self.watch_start()
            except Exception:
                logging.exception('Cannot start tool monitor')
                self.until = now
                self.reason = 'monitor_start'

    def acquire(self):
        import fcntl
        path = Path.home()/'flex_xy151/run.lock'
        if any((path.parent/name).exists() for name in ('restore_required.json','fault.json','xy_motor_calibration_shared.pending')):
            raise ValueError(RACK_ERROR)
        self.lease = path.open('a')
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fast.rack_test = self
        except Exception:
            self.lease.close()
            raise

    def off(self):
        if self.owned:
            try:
                self.nozzle.set_temp(0.)
            finally:
                if self.aux:
                    self.aux.stop_aux_output(self.now())
            self.owned = False

    def close(self):
        try:
            self.off()
        except Exception:
            logging.exception('Tool test heater cutoff failed')
            self.h.printer.invoke_shutdown('Toolhead heater safety stop: verification failed')
        finally:
            try:
                self.watch_close()
            except Exception:
                logging.exception('Tool monitor cleanup')
            self.fast.rack_test = None
            if self.lease:
                self.lease.close()

    def event(self, reason):
        # Keep bounded incident details in the existing diagnostic result only.
        try:
            now = self.now()
            a = self.aux
            s = self.h.status('filament_switch_sensor toolhead_sensor')
            info = dict(reason=reason, stage=self.state, phase=self.h.phase,
                        tool=self.data.get('tool'), cycle=1+self.data['done']//len(self.slots),
                        elapsed=round(now-self.h.started,3), heartbeat_left=round(self.until-now,3),
                        present=s.get('filament_detected'), state=s.get('state'),
                        adc=s.get('adc'), sensor_connected=s.get('sensor_connected'),
                        xyz=list(self.h.status('toolhead')['position'][:3]),
                        homed=self.h.status('toolhead')['homed_axes'],
                        targets=[x.target_temp for x in self.heaters],
                        pwm=[x.last_pwm_value for x in self.heaters])
            if a:
                info.update(valid=a.valid_samples, age=round(now-a.source.last,4)
                            if a.source.last is not None else None,
                            candidate=getattr(a.source,'candidate',None),
                            heater_state=a.heater.get_status(now).get('sensor_state'),
                            hold=a.drop_hold.locked(), failed=a.failed,
                            manual_detach=a.manual_detach is not None,
                            inspection=a.manual_inspection is not None,
                            history=list(getattr(getattr(a,'trace',None),'rows',()))[-52:])
            # Invalid ADC values must not break strict JSON readers.
            def clean(v):
                if isinstance(v,float) and not math.isfinite(v):return str(v)
                if isinstance(v,(tuple,list)):return [clean(x) for x in v]
                return v
            item={k:clean(v) for k,v in info.items()}
        except Exception:
            item=dict(reason=reason, stage=self.state)
        events=self.data.setdefault('events',[])
        if len(events)>=6:
            events.pop(1)
        events.append(item)

    def fail(self, reason):
        if not self.lease:
            logging.warning('Tool test preflight: %s',reason)
        self.reason=reason
        raise ValueError(RACK_ERROR)

    def link(self, attached, started):
        a=self.aux
        source=a.source
        expected='connected' if attached else 'disconnected'
        # Bind presence and heater status to the same acquisition. A status
        # call can yield while a new ADC sample arrives. Retry only reads,
        # never an observed fault, heater command or movement.
        previous=started
        for attempt in range(3):
            stamp=source.last
            adc_time=getattr(source,'last_read_time',None)
            sensor=self.h.status('filament_switch_sensor toolhead_sensor')
            heater_state=a.heater.get_status(self.now())['sensor_state']
            if sensor.get('filament_detected') is not attached:self.fail('presence_mismatch')
            for condition,code in (
                    (a.failed,'adapter_fault'),(a.drop_hold.locked(),'drop_hold'),
                    (a.manual_detach is not None,'manual_detach'),
                    (a.manual_inspection is not None,'manual_inspection'),
                    (a.dock_pending or a.dock_exit or a.dock_stage or a.dock_open_until is not None,'dock_transition'),
                    (a.pending_print_fault,'pending_print_fault'),
                    (sensor['diagnostic_only'] is not False,'sensor_unbound'),
                    (sensor['state']!=expected,'sensor_'+str(sensor['state'])),
                    (sensor['sensor_connected'] is not attached,'connection_mismatch'),
                    (heater_state!=expected,'heater_sensor_mismatch')):
                if condition:self.fail(code)
            latest=source.last
            latest_adc=getattr(source,'last_read_time',None)
            now=self.now()
            if (stamp is None or latest is None or not previous<=now
                    or not stamp<=latest<=now or not math.isfinite(latest)
                    or (adc_time is not None and (latest_adc is None or not adc_time<=latest_adc))):
                self.fail('sample_clock')
            if now-started>.35:self.fail('status_read_timeout')
            if now>=self.until:self.fail('screen_timeout')
            if stamp==latest and adc_time==latest_adc:
                break
            previous=now
        else:
            self.fail('unstable_snapshot')
        # Use the saved timestamp, never a second live read after sampling time.
        age=now-latest
        if attached and a.valid_samples<9:
            if (self.state not in ('dock','settling') or self.owned
                    or not 0<a.valid_samples<=a.source.count
                    or a.source.candidate!='connected'):
                self.fail('insufficient_valid_samples')
            if self.state=='settling' and a.valid_samples<self.last_count:
                self.fail('sample_count_reset')
            self.last_count=a.valid_samples
        if age > .35:
            if self.state=='recheck' and age<=.60 and not self.fresh:
                return
            if self.state!='heating' or not self.owned or age>.60:
                self.fail('sample_delay')
            if self.rechecked:self.fail('repeated_delay')
            self.delayed=True

    def begin_recheck(self, now):
        a=self.aux
        self.rechecked=True
        self.delayed=False
        # Cut first. An actual contact change never qualifies for retry.
        before=[(x.target_temp,x.last_pwm_value) for x in self.heaters]
        self.off()
        self.event('sample_delay')
        self.data['events'][-1]['before_cut']=before
        if now>=self.deadline or self.samples or not 0<=before[1][1]<.90*a.heater.max_power:
            self.fail('delay_at_high_duty_or_timeout')
        self.edge=a.source.last_read_time
        self.cut_sequence=a.heat_off_sequence
        self.fresh=0
        self.first_fresh=None
        self.newest=self.edge
        self.recheck_end=min(self.deadline,now+2.)
        self.off_since=None
        self.state='recheck'
        self.stable=None
        self.verify_trace(now)

    def verify_trace(self, now):
        a=self.aux
        src=a.source
        rows=list(a.trace.rows)
        pt=src.adc.get_mcu().estimated_print_time(now)
        if (not rows or not rows[-1][6] or rows[-1][0]!=src.last_read_time
                or not 0<=pt-src.last_read_time<=.65
                or src.candidate!='connected' or src.count<9
                or a.heat_off_sequence!=self.cut_sequence):
            self.fail('unverified_stream')
        window=[row for row in rows if row[0]>=self.edge-.85]
        if (not window or window[0][0]>self.edge-.7
                or not any(r[0]==self.edge for r in window)):
            self.fail('incomplete_history')
        previous=None
        for stamp,raw,temp,state,target,pwm,latest in window:
            if (state!='connected' or raw is None or not .001<raw<.995
                    or temp is None or not max(0.,a.minimum)<temp<min(220.,a.maximum)):
                self.fail('raw_sensor_fault')
            if previous is not None and not .075<=stamp-previous<=.125:
                self.fail('adc_gap')
            previous=stamp
        values=[row[2] for row in window]
        if max(values)-min(values)>=15.:
            self.fail('temperature_unstable')
        if src.last_read_time<self.newest:
            self.fail('sample_clock')
        if src.last_read_time>self.newest:
            if not 0<=pt-src.last_read_time<=.35 or now-src.last>.35:
                self.fail('late_recheck_sample')
            self.newest=src.last_read_time
            if self.first_fresh is None:self.first_fresh=src.last
            self.fresh+=1

    def recheck(self, slot, now):
        if now>=self.recheck_end:self.fail('recheck_timeout')
        if self.check(slot,0,True)!=self.pose:self.fail('pose_changed')
        now=self.now()
        if now>=self.recheck_end:self.fail('recheck_timeout')
        self.verify_trace(now)
        if any(x.last_pwm_value for x in self.outputs):
            self.off_since=None
            return
        if self.off_since is None:self.off_since=now
        if (self.fresh<9 or self.newest-self.edge<.85 or self.aux.source.last-self.first_fresh<.75
                or now-self.off_since<self.settle):
            return
        if (self.h.stop_requested or not self.h.active or self.now()>=self.until
                or not all(0.<x.get_temp(now)[0]<220. for x in self.heaters)):
            self.fail('recheck_veto')
        # No queued motion, no new test or extended deadline. Only restore the
        # existing test setpoint after proving contiguous raw delivery.
        self.event('delivery_verified')
        self.owned=True
        for heater in self.heaters:
            heater.set_temp(200.)
        self.state='heating'



    def check(self, slot, target, cooling=False, stage=None):
        h = self.h
        now = self.now()
        read = h.status
        prep, tool = read('gcode_macro PREPARE_STATE'), read('gcode_macro TOOL_STATE')
        head, move = read('toolhead'), read('gcode_move')
        e, clock, empty = h.toolhead.check_busy(now)
        sensor = read('filament_switch_sensor toolhead_sensor')
        attached = slot >= 0
        recovery = read('lugo_recovery')
        guard = read('flex_xy_guard')
        if slot == -1 and sensor.get('filament_detected') is True:
            self.reason='mounted_tool'
            raise MountedTool('Park the mounted tool before starting the test.')
        if now>=self.until:self.fail('screen_timeout')
        if sensor.get('filament_detected') is not attached:self.fail('presence_mismatch')
        if prep['error'] or prep['busy']:self.fail('prepare_state')
        if tool['changing'] or tool['active_tool']!=slot:self.fail('tool_mismatch')
        if guard.get('trips') or guard.get('suspicions'):self.fail('motor_guard')
        if not empty or not e<=clock:self.fail('motion_pending')
        if stage!='home' and set(head['homed_axes'])!=set('xyz'):self.fail('lost_home')
        if self.fast.requested or self.fast.cleaning:self.fail('cancel_pending')
        if (h.printer.is_shutdown()
                or getattr(self.fast,'homing_active',False) or getattr(self.fast,'mesh_active',False)
                or read('print_stats')['state'] not in ('standby','complete','cancelled')
                or read('pause_resume')['is_paused'] is not False
                or read('virtual_sdcard')['is_active'] is not False
                or h.printer.lookup_object('virtual_sdcard').current_file is not None
                or recovery['recovering'] is not False or recovery.get('recording')
                or recovery.get('error') or recovery.get('write_error')
                or self.fast.phase not in ('normal','docked','empty')
                or self.fast.requested or self.fast.cleaning or self.fast.critical
                or getattr(self.fast,'exit_veto',False) or getattr(self.fast,'dock_abort',False)
                or guard.get('state') not in ('armed','monitoring','needs_calibration','observe_only')
                or prep['prime_tool'] != -1
                or (stage != 'home' and set(head['homed_axes']) != set('xyz'))
                or head['extruder'] != 'extruder'
                or any(not abs(move['homing_origin'][i]) < .001 for i in (0,1))):
            self.fail('printer_interlock')
        xyz, pos, gpos = (tuple(row[:3]) for row in
                          (head['position'],move['position'],move['gcode_position']))
        if (not all(math.isfinite(v) for v in xyz+pos+gpos)
                or (stage is None and min(xyz[2],pos[2],gpos[2]) < 20.)
                or (stage and (not head['axis_minimum'][2] <= 0 < 21. <= head['axis_maximum'][2]
                               or not math.isfinite(move['homing_origin'][2])))
                or any(not head['axis_minimum'][i] <= xyz[i] <= head['axis_maximum'][i]
                       for i in range(3) if stage != 'home' or 'xyz'[i] in head['homed_axes'])
                or any(abs(xyz[i]-gpos[i]) > .1 for i in (0,1))):
            self.fail('position_limit')
        if self.aux:
            self.link(attached, now)
        if self.cut_pending and stage == 'home':
            if any(not math.isfinite(out.target_temp) or out.target_temp < 0
                   or not 0 <= out.last_pwm_value <= 1 for out in self.outputs):
                self.fail('invalid_heater_status')
            return xyz,pos,gpos,tuple(move['homing_origin'])
        if any(heater.target_temp != target or
               (not target and not cooling and heater.last_pwm_value != 0.) for heater in self.heaters):
            self.fail('heater_output')
        for out in self.outputs:
            if out not in self.heaters and (out.target_temp or out.last_pwm_value):
                self.fail('other_heater')
        return xyz,pos,gpos,tuple(move['homing_origin'])

    def cut_before_home(self, now):
        # No change before confirmation, the first UI heartbeat and an idle recheck.
        if not hasattr(self, 'cut_deadline'):
            self.cut_deadline = now + 8.
            self.zero_since = None
            self.settle = max(out.get_pwm_delay() for out in self.outputs) + .1
            if not 0 < self.settle < 8.:
                self.fail('pwm_delay')
            if any(out.target_temp or out.last_pwm_value for out in self.outputs):
                try:
                    self.manager.turn_off_all_heaters()
                    if self.aux:
                        self.aux.stop_aux_output(self.now())
                except Exception:
                    self.h.printer.invoke_shutdown('Toolhead heater safety stop: verification failed')
                    raise
        if now >= self.cut_deadline or any(out.target_temp for out in self.outputs):
            self.fail('cut_timeout_or_target')
        if any(out.last_pwm_value for out in self.outputs):
            self.zero_since = None
        elif self.zero_since is None:
            self.zero_since = now
        elif now - self.zero_since >= self.settle:
            self.cut_pending = False

    def move(self, action, slot):
        self.h.phase = action.lower()
        self.h.script('PREPARE_ACTION ACTION=%s TOOL=%d' % (action,slot))
        self.h.toolhead.wait_moves()
        if self.h.stop_requested or not self.h.active:
            return False
        self.pose = self.check(slot if action == 'DOCK' else -1, 0)
        return True

    def step(self):
        h, d = self.h, self.data
        slot = self.slots[d['done'] % len(self.slots)]
        d['tool'] = slot+1
        now = self.now()
        if now >= self.until:
            self.fail('screen_timeout')
        if not self.confirmed:
            return
        if self.state == 'home':
            if self.check(-1,0,stage='home') != self.pose:
                self.fail('home_pose')
            if now < self.next_time:
                return
            if self.cut_pending:
                self.cut_before_home(now)
                return
            h.phase = 'homing'
            h.script('G28')
            h.toolhead.wait_moves()
            if h.stop_requested or not h.active:
                return
            self.pose = self.check(-1,0,stage='lift')
            self.state = 'lift'
            return
        if self.state == 'lift':
            if self.check(-1,0,stage='lift') != self.pose:
                self.fail('lift_pose')
            # Lift only. The extra millimetre allows for small mesh corrections.
            z = min(row[2] for row in self.pose[:3])
            if z < 20.:
                lift = 21. - z
                if max(row[2] for row in self.pose[:3])+lift > h.status('toolhead')['axis_maximum'][2]:
                    self.fail('lift_limit')
                h.script('G90\nG1 Z%.5f F600' % (self.pose[2][2]+lift))
                h.toolhead.wait_moves()
                if h.stop_requested or not h.active:
                    return
            final = self.check(-1,0)
            if any(a[:2] != b[:2] for a,b in zip(self.pose[:3],final[:3])) or final[3] != self.pose[3]:
                self.fail('lift_xy_offset')
            self.pose = final
            self.state = 'dock'
            return
        if self.state == 'dock':
            if self.check(-1,0) != self.pose:
                self.fail('dock_pose')
            if now < self.next_time:
                return
            if not self.move('DOCK',slot):
                return
            if self.aux and self.aux.valid_samples<9:
                self.state = 'settling'
                self.deadline = self.now()+1.5
                self.event('waiting_for_first_samples')
                return
        elif self.state == 'settling':
            if now>=self.deadline:self.fail('initial_samples_timeout')
            if self.check(slot,0)!=self.pose:self.fail('pose_changed')
            if self.aux.valid_samples<9:return
            self.event('initial_samples_verified')
        if self.state in ('dock','settling'):
            self.state = 'wait'
            self.next_time = self.now()+.5
            if d['heat']:
                # Do not turn on a heater above the diagnostic temperature limit.
                h.phase = self.state = 'condition'
                self.cool_gap = None
                self.deadline = self.now()+180.
            return
        if self.state == 'condition':
            if self.check(slot,0) != self.pose or now >= self.deadline:
                self.fail('conditioning_timeout_or_pose')
            current = [heater.get_temp(now)[0] for heater in self.heaters]
            if self.aux:
                current[1] = self.aux.source.get_status(now)['temperature']
            if not all(math.isfinite(t) and t > 0 for t in current):
                self.fail('conditioning_temperature')
            d['temps'] = [round(current[-1],1)]
            # No overall test timer. A cooling tool must still make progress.
            gap=max(max(current)-210.,current[-1]-205.)
            if self.cool_gap is None or gap<=self.cool_gap-1.:
                self.cool_gap=gap
                self.deadline=now+180.
            if gap <= 0.:
                self.owned = True
                for heater in self.heaters:
                    heater.set_temp(200.)
                self.samples.clear()
                self.progress_window = self.aux.source.prime_timeout if self.aux else 120.
                self.progress_temp = current[-1]
                self.deadline = self.now()+self.progress_window
                h.phase = self.state = 'heating'
                self.stable = None
            return
        if self.state=='recheck':
            self.recheck(slot,now)
            return
        if self.check(slot,200 if self.owned else 0,self.state=='off') != self.pose:
            self.fail('pose_changed')
        if self.delayed:
            self.begin_recheck(self.now())
            return
        if self.state == 'heating':
            temps = [heater.get_temp(now)[0] for heater in self.heaters]
            if self.aux:
                from .detachable_heater_sensor import stalled_preheat
                temps[1] = self.aux.source.get_status(now)['temperature']
                if stalled_preheat(self.samples,now,temps[1],200.,self.aux.heater.last_pwm_value):
                    h.finish('failed','Heating failure')
                    return
            if now >= self.deadline:
                self.fail('no_temperature_progress')
            if not all(math.isfinite(x) and 0 < x < 220 for x in temps):
                self.fail('temperature_limit')
            # Toolhead thermistor on auxiliary models, nozzle on standard models.
            reference = temps[-1]
            # Keep the existing no-progress interval, never renew it for
            # oscillation, communication retries or an overshoot.
            if (reference <= 205. and self.progress_temp < 200.
                    and reference >= min(200., self.progress_temp+1.)):
                self.progress_temp = reference
                self.deadline = now+self.progress_window
            d['temps'] = [round(reference,1)]
            if self.stable is None:
                if 200. <= reference <= 205.:
                    self.stable = now
                return
            if not 195. <= reference <= 205.:
                self.stable = None
                return
            if now-self.stable < .5:
                return
            self.off()
            self.state = 'off'
            self.deadline = self.now()+5.
            return
        if self.state == 'off':
            if now >= self.deadline:
                self.fail('pwm_off_timeout')
            if any(x.last_pwm_value != 0 for x in self.heaters):
                return
        elif now < self.next_time:
            return
        h.phase = 'park'
        if not self.move('PARK',slot):
            return
        if h.status('gcode_macro TOOL_STATE')['parked_tool'] != slot:
            self.fail('park_slot')
        d['done'] += 1
        if d['done'] == d['total']:
            h.finish('passed','Test complete')
        else:
            self.state = 'dock'
            self.next_time = self.now()+.3


class Diagnostics:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.xy_speed = config.getfloat('xy_speed', 200., minval=10., maxval=200.)
        self.z_speed = config.getfloat('z_speed', 5., minval=1., maxval=5.)
        self.model = config.get('model', 'M').upper()
        if self.model not in ('M', 'L', 'W'):
            raise config.error('Diagnostic model must be M, L or W')
        self.factory = FactoryQC(self)
        self.active = False
        self.kind = ''
        self.phase = 'idle'
        self.serial = 0
        self.result = {}
        self.stop_requested = False
        self.saved = {}
        self.samples = []
        self.raw = []
        self.results = {}
        self._owns_mutex = False
        self.printer.register_event_handler('klippy:ready', self.ready)
        self.printer.register_event_handler('klippy:shutdown', self.shutdown)
        self.gcode.register_output_handler(self.output)
        hooks = self.printer.lookup_object('webhooks')
        hooks.register_endpoint('lugo_diagnostics/control', self.control)
        self.gcode.register_command('LUGO_DIAGNOSTICS_STOP', self.stop)
        self.gcode.register_command('HEATER_TEST', self.heater_command)
        self.gcode.register_command('HEATER_TEST_OFF', self.stop)
        self.gcode.register_command('HEATER_TEST_POPUP_CLOSE', self.close_prompt)

    def status(self, name):
        obj = self.printer.lookup_object(name, None)
        return obj.get_status(self.reactor.monotonic()) if obj else {}

    def ready(self):
        self.toolhead = self.printer.lookup_object('toolhead')
        self.load_results()
        self.timer = self.reactor.register_timer(self.tick, self.reactor.NEVER)
        # Refuse SD print starts while a physical diagnostic owns the machine.
        for name in ('SDCARD_PRINT_FILE', 'M24'):
            original = self.gcode.register_command(name, None)
            if original is not None:
                def guarded(gcmd, original=original):
                    if self.active:
                        raise gcmd.error('Stop diagnostics before starting a print')
                    return original(gcmd)
                self.gcode.register_command(name, guarded)

    def printing(self):
        return (self.status('print_stats').get('state') in ('printing', 'paused')
                or self.status('pause_resume').get('is_paused', False)
                or self.status('virtual_sdcard').get('is_active', False))

    def validate(self, kind, from_command=False):
        if kind not in ('heater', 'motor', 'probe', 'fan'):
            raise ValueError('Unknown diagnostic')
        heater_profile(self.status('configfile').get('settings', {}))
        if self.active or self.printing():
            raise ValueError('Diagnostics require an idle printer')
        if not from_command and self.gcode.get_mutex().test():
            raise ValueError('Wait for the current command to finish')
        for name in self.status('heaters').get('available_heaters', []):
            if self.status(name).get('target', 0) > 0:
                raise ValueError('Turn off heater targets before diagnostics')
        if kind == 'heater' and self.status('extruder').get('temperature', 999) >= 50:
            raise ValueError('Remove the toolhead and wait until the nozzle is below 50°C.')
        if kind in ('motor', 'probe', 'heater', 'fan'):
            sensor = self.status('filament_switch_sensor toolhead_sensor')
            if not sensor or sensor.get('filament_detected', True):
                raise ValueError('Park and remove the toolhead before this test')
            if kind == 'motor':
                self.motor_geometry()
            if kind == 'probe' and set(self.status('toolhead').get('homed_axes', '')) == set('xyz'):
                self.geometry()

    def heater_command(self, gcmd):
        try:
            self.validate('heater', from_command=True)
        except ValueError as exc:
            raise gcmd.error(str(exc))
        self.start('heater')

    def close_prompt(self, gcmd):
        self.gcode.respond_raw('action:prompt_end')

    def load_results(self):
        path = Path.home()/'printer_data/logs/lugoware_diagnostics.jsonl'
        if not path.is_file():
            return
        try:
            # Bounded read; retain complete newest records after a partial tail.
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 1024*1024))
                lines = stream.read().decode('utf-8', errors='replace').splitlines()
            for line in lines:
                try:
                    result = json.loads(line)
                    if result.get('kind') in ('heater', 'motor', 'probe', 'fan'):
                        self.results[result['kind']] = result
                        self.serial = max(self.serial, result.get('serial', 0))
                except (ValueError, TypeError):
                    continue
        except OSError:
            logging.exception('Unable to load diagnostic history')

    def geometry(self):
        st = self.status('toolhead')
        cfg = self.status('configfile')['settings']
        mesh, probe = cfg['bed_mesh'], cfg['probe']
        mn, mx = mesh['mesh_min'], mesh['mesh_max']
        x = (mn[0] + mx[0]) / 2 - probe.get('x_offset', 0)
        y = (mn[1] + mx[1]) / 2 - probe.get('y_offset', 0)
        z = max(10., self.toolhead.get_position()[2])
        lower, upper = st['axis_minimum'], st['axis_maximum']
        if not (lower[0] + 30 < x < upper[0] - 30
                and lower[1] + 30 < y < upper[1] - 30
                and z + 2 < upper[2] - 1):
            raise ValueError('Insufficient clearance for diagnostic movement')
        return x, y, z

    def control(self, request):
        action = request.get_str('action', 'status')
        if action == 'tool_start':
            try:
                if (self.active or self.printing() or self.gcode.get_mutex().test()
                        or request.get_int('serial') != self.serial
                        or request.get_int('confirmed') != 1 or request.get_int('auto_home',0) != 1
                        or self.status('idle_timeout')['state'] not in ('Ready','Idle')):
                    raise ValueError(RACK_ERROR)
                run = ToolTest(self, request.get_int('mask'), request.get_int('count'),
                               request.get_int('heat'), request.get_str('token'))
                mode = request.get_int('supervised', 0)
                if type(mode) is not int or mode not in (0, 1):
                    raise ValueError(RACK_ERROR)
                run.supervised = bool(mode)
                run.acquire()
            except MountedTool as exc:
                raise request.error(str(exc))
            except Exception:
                logging.exception('Tool change test preflight')
                raise request.error(RACK_ERROR)
            # A previous recovery approval cannot survive a new home.
            # Leave the interrupted file and its checkpoint intact.
            self.printer.lookup_object('lugo_recovery').resume_token = None
            self.rack = run
            self.start('toolchange')
            self.phase = 'homing'
            self.data = run.data
            request.send(self.get_status(self.reactor.monotonic()))
            return
        if action == 'tool_poll':
            if self.active and self.kind == 'toolchange' and self.rack.token == request.get_str('token'):
                self.rack.poll()
            request.send(self.get_status(self.reactor.monotonic()))
            return
        if action == 'status' and self.active and self.kind == 'toolchange':
            self.rack.view(request.get_str('view_run_id', ''))
        if action == 'factory_start':
            try:self.factory.begin(request.get_int('minutes'), request.get_str('token'))
            except (ValueError,KeyError) as exc:raise request.error(str(exc))
            request.send(self.get_status(self.reactor.monotonic()));return
        if action == 'factory_status':
            try:self.factory.heartbeat(request.get_str('token'))
            except (ValueError,AttributeError) as exc:raise request.error(str(exc))
            request.send(self.get_status(self.reactor.monotonic()));return
        if action == 'sensor':
            request.send({'detected': self.status('filament_switch_sensor toolhead_sensor').get('filament_detected')})
            return
        if action == 'start':
            kind = request.get_str('kind')
            try:
                self.validate(kind)
            except (ValueError, KeyError) as exc:
                raise request.error(str(exc))
            self.start(kind)
        elif action == 'stop':
            self.stop(None)
        elif action != 'status':
            raise request.error('Unknown diagnostic action')
        request.send(self.get_status(self.reactor.monotonic()))

    def start(self, kind):
        self.kind, self.phase = kind, 'starting'
        self.serial += 1
        self.active, self.stop_requested = True, False
        self.started = self.reactor.monotonic()
        self.step = 0
        self.home_checked = False
        self.samples, self.raw, self.saved = [], [], {}
        self.result = {}
        self.data = {}
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def stop(self, gcmd):
        self.stop_requested = True
        if self.active and self.kind == 'toolchange':
            try:
                self.rack.off()
            except Exception:
                self.printer.invoke_shutdown('Toolhead heater safety stop: verification failed')

    def output(self, line):
        if self.active and self.kind == 'motor':
            self.raw.append(str(line)[:500])
            self.raw = self.raw[-60:]

    def move(self, xyz, speed):
        self.toolhead.manual_move(list(xyz), speed)
        self.toolhead.wait_moves()

    def drivers(self):
        cfg = self.status('configfile')['settings']
        return {name: self.status(name) for name in cfg
                if name.startswith(('tmc5160 stepper_', 'tmc2209 stepper_'))}

    def tick(self, eventtime):
        if not self.active:
            return self.reactor.NEVER
        if self.active and self.kind == 'toolchange' and self.gcode.get_mutex().test():
            # A competing command must never let heating continue unattended.
            self.rack.reason='command_busy'
            self.finish('failed', RACK_ERROR)
            return self.reactor.NEVER
        if self.gcode.get_mutex().test():
            return eventtime + .2
        try:
            with self.gcode.get_mutex():
                self._owns_mutex = True
                try:
                    if self.kind == 'factory':
                        self.factory.tick(eventtime)
                    elif self.printing():
                        self.finish('failed', 'A print started; diagnostics interrupted', cleanup=False)
                    elif self.stop_requested:
                        self.finish('stopped', 'Diagnostic stopped')
                    elif self.kind == 'toolchange':
                        self.rack.step()
                    elif eventtime - self.started > (300 if self.kind == 'motor' else 180 if self.kind in ('fan','probe') else 120):
                        self.finish('failed', 'Diagnostic timeout')
                    elif self.kind in ('motor', 'probe', 'heater', 'fan') and self.status(
                            'filament_switch_sensor toolhead_sensor').get('filament_detected', True):
                        self.finish('failed', 'Park and remove the toolhead before this test')
                    elif self.kind in ('motor', 'probe') and not self.home_checked:
                        self.phase = 'homing'
                        self.script('HOME_CHECK')
                        if set(self.status('toolhead').get('homed_axes', '')) != set('xyz'):
                            raise ValueError('HOME_CHECK did not complete XYZ homing')
                        self.home_checked = True
                    else:
                        getattr(self, 'test_' + self.kind)(eventtime)
                finally:
                    self._owns_mutex = False
        except MountedTool as exc:
            if self.active:
                self.finish('failed', str(exc))
        except Exception as exc:
            if self.active:
                if self.kind=='toolchange' and not self.rack.reason:
                    self.rack.reason='exception_'+type(exc).__name__
                self.finish('failed', RACK_ERROR if self.kind == 'toolchange' else str(exc))
            logging.exception('LUGO diagnostic failed')
        delay = .05 if self.kind == 'toolchange' else .2
        return self.reactor.monotonic() + delay if self.active else self.reactor.NEVER

    def script(self, text):
        if self._owns_mutex:
            self.gcode.run_script_from_command(text)
        else:
            self.gcode.run_script(text)

    def test_heater(self, now):
        if self.step == 0:
            dual = dual_nozzle(self)
            self.saved['heater'] = True
            self.data = {'reference': {'normal': 7., 'degraded': 5.}, 'schema': 2,
                         'heater_count': 2 if dual else 1,
                         'heater_profile': heater_profile(self.status('configfile')['settings'])}
            self.script('M104 S0\nSET_MULTI_PIN_MODE PIN=dual_hotend_heater MODE=1' if dual else 'M104 S0')
            self.heater_start = float(self.status('extruder')['temperature'])
            self.script('M104 S200')
            self.heater_due = self.reactor.monotonic() + 10.
            self.step = 1
        self.phase = 'heater_running' if self.step != 2 else 'heater_cooling'
        self.data['temperature'] = self.status('extruder').get('temperature')
        self.data['nozzle_fan'] = self.status('heater_fan Hotend_fan')
        self.data['stage'] = self.step
        if now < self.heater_due:
            return
        if self.step in (1, 3):
            heater = 1 if self.step == 1 else 2
            delta = float(self.status('extruder')['temperature']) - self.heater_start
            self.data['delta%d' % heater] = delta
            self.data['result%d' % heater] = self.heater_grade(delta)
            dual = self.data['heater_count'] == 2
            self.script('M104 S0\nSET_MULTI_PIN_MODE PIN=dual_hotend_heater MODE=0' if dual else 'M104 S0')
        if self.step == 1 and self.data['heater_count'] == 2:
            self.step = 2
            self.phase = 'heater_cooling'
            self.heater_due = self.reactor.monotonic() + 12.
        elif self.step == 2:
            self.heater_start = float(self.status('extruder')['temperature'])
            self.script('SET_MULTI_PIN_MODE PIN=dual_hotend_heater MODE=2\nM104 S200')
            self.step = 3
            self.heater_due = self.reactor.monotonic() + 10.
        else:
            grades = [self.data['result%d' % i] for i in range(1, self.data['heater_count'] + 1)]
            outcome = 'failed' if 'fault' in grades else 'warning' if 'degraded' in grades else 'passed'
            self.finish(outcome, 'Heater test complete')

    @staticmethod
    def heater_grade(delta):
        return 'normal' if delta >= 7. else 'degraded' if delta >= 5. else 'fault'

    def motor_geometry(self):
        size = {'M': (230.,230.,265.), 'L': (230.,230.,365.), 'W': (334.,230.,365.)}[self.model]
        limits = self.status('toolhead')
        if any(lo > 0 or hi < target for lo, hi, target in zip(
                limits['axis_minimum'], limits['axis_maximum'], size)):
            raise ValueError('Insufficient clearance for diagnostic movement')
        return size

    def motor_plan(self):
        x,y,z = self.motor_geometry()
        # Keep every oscillation 5 mm clear of the physical Z travel end.
        z = min(z, 265. if self.model == 'M' else 365.)
        left,right,bottom,top = 1.,x,0.,229.
        cx,cy = (left+right)/2.,(bottom+top)/2.
        plan = [([None,None,20.],self.z_speed,'position',0)]
        def move(px,py,activity='position',cycle=0,speed=100.):
            plan.append(([px,py,20.],speed,activity,cycle))
        for start,end,activity in (
                ((left,cy),(right,cy),'x'), ((cx,bottom),(cx,top),'y'),
                ((left,bottom),(right,top),'diagonal_a'),
                ((left,top),(right,bottom),'diagonal_b')):
            move(*start)
            for cycle in range(1,6):
                move(*end,activity,cycle,500.)
                move(*start,activity,cycle,500.)
        # Ellipse inset 1 mm from the model's nominal XY envelope.
        ecx,ecy=x/2.,y/2.
        rx,ry=x/2.-1.,y/2.-1.
        move(ecx+rx,ecy)
        # <= 0.05 mm chord error, avoiding thousands of tiny segments.
        segments=math.ceil(math.pi/math.acos(1.-.05/max(rx,ry)))
        for cycle in range(1,6):
            for i in range(1,segments+1):
                angle=2.*math.pi*i/segments
                move(ecx+rx*math.cos(angle),ecy+ry*math.sin(angle),'ellipse',cycle,500.)
        # Small, expanding diagonal zigzags at each corner (0.4 .. 20 mm).
        for corner,(flipx,flipy) in enumerate(((False,False),(True,False),(True,True),(False,True)),1):
            def corner_point(dx,dy):
                return (right-dx if flipx else left+dx,
                        top-dy if flipy else bottom+dy)
            move(*corner_point(0.,0.))
            for cycle in range(1,51):
                width=.4*cycle
                move(*corner_point(width,0.),'infill_'+str(corner),cycle,500.)
                move(*corner_point(0.,width),'infill_'+str(corner),cycle,500.)
        move(cx,cy)
        heights = ([0.,52.5,105.,157.5,210.,z-10.] if self.model == 'M'
                   else [0.,60.,120.,180.,240.,300.,z-10.])
        for height in heights:
            plan.append(([None,None,float(height)],40.,'z_up' if height==0 else 'z_down',1))
            for cycle in range(1,21):
                amplitude=.5*cycle
                other=height+amplitude if height+amplitude<=z else height-amplitude
                plan += [([None,None,other],40.,'z_repeat',cycle),
                         ([None,None,float(height)],40.,'z_repeat',cycle)]
        plan.append(([None,None,20.],40.,'z_finish',1))
        return plan

    def test_motor(self, now):
        if self.step == 0:
            self.moves = self.motor_plan()
            kin = self.toolhead.get_kinematics()
            if not hasattr(kin, 'max_z_velocity'):
                raise ValueError('Unknown diagnostic')
            limits = self.status('toolhead')
            self.saved['motion_limits'] = (limits['max_velocity'], limits['max_accel'])
            self.script('Probe_Stow')
            self.script('SET_VELOCITY_LIMIT VELOCITY=500 ACCEL=16000')
            self.data = {'model':self.model, 'volume':self.motor_geometry(), 'xy_speed':500.,
                         'xy_accel':16000., 'z_speed':min(40.,kin.max_z_velocity), 'z_accel':kin.max_z_accel,
                         'before':self.drivers(), 'segments':len(self.moves), 'segment':0}
            self.step = 1
        self.phase = 'motor_running'
        while self.step - 1 < len(self.moves):
            if not self.active:
                return
            if self.stop_requested:
                break
            if self.status('filament_switch_sensor toolhead_sensor').get('filament_detected', True):
                self.toolhead.wait_moves()
                self.finish('failed', 'Park and remove the toolhead before this test')
                return
            if self.reactor.monotonic() - self.started > 300:
                self.toolhead.wait_moves()
                self.finish('failed', 'Diagnostic timeout')
                return
            index = self.step - 1
            xyz,speed,activity,cycle = self.moves[index]
            self.data.update(activity=activity, cycle=cycle)
            # Feed Klipper lookahead continuously. Its queue backpressure yields
            # to the reactor, so UI status and stop requests remain serviceable.
            self.toolhead.manual_move(list(xyz), speed)
            self.data['segment'] = index + 1
            self.step += 1
            self.reactor.pause(self.reactor.NOW)
        # Drain only once; never force a stop between individual test moves.
        self.toolhead.wait_moves()
        if not self.active:
            return
        if self.stop_requested:
            self.finish('stopped', 'Diagnostic stopped')
        else:
            self.data['after'] = self.drivers()
            for driver in self.data['after']:
                self.script('DUMP_TMC STEPPER=' + driver.split()[1])
            self.data['registers'] = list(self.raw)
            faults = ('ot', 'otpw', 's2ga', 's2gb', 's2vsa', 's2vsb', 'uv_cp')
            self.data['driver_warnings'] = {name: {k:v for k,v in (state.get('drv_status') or {}).items()
                                                 if k in faults and v}
                                            for name,state in self.data['after'].items()}
            self.finish('warning' if any(self.data['driver_warnings'].values()) else 'review',
                        'Motion finished; inspect noise and missed steps')

    def probe_counters(self):
        current = self.status('probe_auto_recovery')
        for key in ('trigger_errors','tolerance_errors','tolerance_retries','reactivations','recoveries'):
            self.data[key] = max(0, current.get(key,0)-self.probe_counter_start.get(key,0))

    def test_probe(self, now):
        if self.step == 0:
            x,y,z = self.geometry()
            self.saved['probe'] = True
            self.probe_counter_start = self.status('probe_auto_recovery')
            if 'trigger_errors' not in self.probe_counter_start:
                raise ValueError('Probe diagnostic counters unavailable')
            self.data = {'schema':4, 'center':[x,y], 'samples':[], 'sets':0,
                         'deployment_cycles':0, 'deployment_errors':0, 'stowed_triggered':0}
            self.lift_z=z
            self.move([None,None,z],self.z_speed)
            self.move([x,y,None],50.)
            self.step=1
        wrapper=self.printer.lookup_object('probe').mcu_probe
        self.phase='probe_running'
        try:
            if self.data['deployment_cycles'] < 10:
                self.data['activity']='deployment'
                self.script('Probe_Stow')
                self.toolhead.dwell(.05)
                self.toolhead.wait_moves()
                if wrapper.query_endstop(self.toolhead.get_last_move_time()):
                    self.data['stowed_triggered']+=1
                self.script('Probe_Deploy')
                self.toolhead.dwell(.2)
                self.toolhead.wait_moves()
                if wrapper.query_endstop(self.toolhead.get_last_move_time()):
                    self.data['deployment_errors']+=1
                    raise ValueError('Probe remained triggered after deployment')
                self.data['deployment_cycles']+=1
                self.script('Probe_Stow')
                return
            self.data['activity']='measurement'
            self.script('PROBE SAMPLES=3')
            values=self.status('probe_auto_recovery').get('last_samples',[])
            if len(values)!=3 or not all(math.isfinite(v) for v in values):
                raise ValueError('Invalid probe sample')
            self.samples.extend(values)
            self.data['sets']+=1
            self.data['samples']=list(self.samples)
            spread=max(self.samples)-min(self.samples)
            self.data.update(minimum=min(self.samples),maximum=max(self.samples),
                             mean=statistics.mean(self.samples),median=statistics.median(self.samples),
                             stddev=statistics.pstdev(self.samples),spread=spread,reference=.03)
            self.move([None,None,self.lift_z],self.z_speed)
            self.probe_counters()
            if self.data['sets']==10:
                clean=not any(self.data[k] for k in ('trigger_errors','tolerance_errors','deployment_errors'))
                self.finish('passed' if spread<=.03 and clean else 'warning','Probe repeatability test complete')
        finally:
            self.probe_counters()

    def test_fan(self, now):
        if not self.saved.get('fan_test'):
            self.saved['fan_test'] = True
            self.data = {'schema': 3, 'completed': [], 'stage': 0}
            self.script('M106 S0')
            self.fan_due = now
        if now < self.fan_due:
            return
        if self.step < 11:
            self.script('M106 S%d' % round(self.step * 25.5))
            self.data.update(stage=1, percent=self.step * 10)
            self.phase = 'fan_running'
            self.step += 1
            self.fan_due = self.reactor.monotonic() + 2.
        elif self.step == 11:
            self.script('M106 S0')
            self.data['completed'].append('part')
            self.saved['heater'] = True
            mode = 'SET_MULTI_PIN_MODE PIN=dual_hotend_heater MODE=0\n' if dual_nozzle(self) else ''
            self.script(mode + 'M104 S50')
            self.data.update(stage=3, temperature=self.status('extruder')['temperature'])
            self.phase = 'fan_heating'
            self.heat_deadline = now + 90.
            self.step = 23
        elif self.step == 23:
            temperature = self.status('extruder')['temperature']
            self.data['temperature'] = temperature
            if temperature >= 50.:
                self.phase = 'fan_nozzle'
                self.fan_due = self.reactor.monotonic() + 5.
                self.step = 24
            elif now >= self.heat_deadline:
                self.finish('failed', 'Diagnostic timeout')
        else:
            self.data['completed'].append('nozzle')
            self.finish('review', 'Please check that the fans are actually running.')

    def cleanup(self):
        saved, self.saved = self.saved, {}
        scripts = []
        if 'motion_limits' in saved:
            velocity,accel = saved['motion_limits']
            scripts.append('SET_VELOCITY_LIMIT VELOCITY=%.6f ACCEL=%.6f' % (velocity,accel))
        if saved.get('heater'):
            scripts.append('M104 S0')
            if dual_nozzle(self, require=False):
                scripts.append('SET_MULTI_PIN_MODE PIN=dual_hotend_heater MODE=0')
        if saved.get('probe'):
            scripts.append('Probe_Stow')
        if saved.get('fan_test'):
            scripts.append('M106 S0')
        if 'fans' in saved:
            scripts.append('M106 S%d' % round(saved['fans'][0]*255))
        for script in scripts:
            try:
                self.script(script)
            except Exception:
                logging.exception('Diagnostic cleanup failed: %s', script)
                self.data.setdefault('cleanup_errors', []).append(script)

    def finish(self, outcome, message, cleanup=True):
        if self.kind == 'toolchange':
            self.active = False
            rack=self.rack
            before=[(x.target_temp,x.last_pwm_value) for x in rack.heaters] if outcome!='passed' else None
            rack.close()
            if before is not None:
                rack.event(rack.reason or message)
                self.data['events'][-1]['before_cut']=before
                logging.warning('Tool test T%s %s: %s', self.data.get('tool'), rack.state, rack.reason or message)
        if cleanup:
            if self.kind == 'factory':self.factory.cleanup()
            else:self.cleanup()
        self.active = False
        self.phase = outcome
        self.result = {'serial': self.serial, 'kind': self.kind, 'outcome': outcome,
                       'message': message, 'data': self.data,
                       'duration': round(self.reactor.monotonic()-self.started, 2),
                       'timestamp': time.strftime('%Y-%m-%d %H:%M:%S')}
        if self.kind == 'toolchange':
            self.result['tool_run_id'] = self.rack.run_id
        self.results[self.kind] = self.result
        try:
            path = Path.home()/'printer_data/logs/lugoware_diagnostics.jsonl'
            if path.exists() and path.stat().st_size > 1024*1024:
                path.replace(path.with_suffix('.previous.jsonl'))
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(self.result, ensure_ascii=False) + '\n')
        except Exception:
            logging.exception('Unable to save diagnostic result')

    def shutdown(self):
        if self.active:
            self.finish('failed', 'Printer shutdown; inspect before retrying', cleanup=False)

    def get_status(self, eventtime):
        try:
            profile = heater_profile(self.status('configfile').get('settings', {}))
        except ValueError as exc:
            profile = {'error': str(exc)}
        run = self.rack if self.active and self.kind == 'toolchange' else None
        return {'tool_supervision_version': 1, 'tool_run_id': run.run_id if run else '',
                'tool_supervised': bool(run and run.supervised and run.confirmed
                                        and not self.stop_requested and self.reactor.monotonic() < run.until),
                'tool_watch_seq': run.watch_seq if run and run.watch is not None and not self.stop_requested else -1,
                'heater_profile': profile, 'tool_test_version': 1, 'factory_qc_version': 3, 'active': self.active, 'kind': self.kind, 'phase': self.phase,
                'serial': self.serial, 'data': getattr(self, 'data', {}),
                'elapsed': round(eventtime-self.started, 1) if self.active else 0,
                'result': self.result, 'results': self.results,
                'toolhead_sensor': self.status('filament_switch_sensor toolhead_sensor').get('filament_detected')}


def load_config(config):
    return Diagnostics(config)
