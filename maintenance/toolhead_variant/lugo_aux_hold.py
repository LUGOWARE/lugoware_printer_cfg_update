"""Opt-in SD-only auxiliary drop recovery. No G-code motion from ADC callbacks."""
import logging
import math
from copy import deepcopy


class DropHold:
    active = False
    setting = False
    used_file = None
    phase = 'idle'

    def __init__(self, adapter):
        self.a = adapter
        self.watch = None

    def mild(self, now):
        # Called only AFTER normal print temperature checks. A safety fault
        # always takes priority. An optional warning source can request a stationary hold only.
        a = self.a
        if (not getattr(a.source,'drop_recovery',False) or self.active or a.failed
                or not getattr(a,'print_heat_ready',False) or a.pending_print_fault):
            self.watch = None
            return
        verifier = self.obj('lugo_verified_prime')
        if verifier is None:
            self.watch = None
            return
        context = a.context(now)
        slot,state,name,blocked = context
        source = a.source
        sensor = source.get_status(now)
        target = a.heater.target_temp
        nozzle = a.nozzle_heater.target_temp
        temp = sensor.get('temperature')
        if (state!='printing' or blocked or not name or type(slot)!=int or slot not in range(4)
                or a.dock_stage is not None or a.dock_pending or a.dock_exit
                or sensor.get('state')!='connected' or a.valid_samples<9
                or not 0<=now-source.last<=.35 or not target>0 or not nozzle>0
                or temp is None or not 0 < target-temp < 15.
                or verifier.warning(slot,now,temp,target) is not True):
            self.watch = None
            return
        key=(context,target,nozzle,self.obj('virtual_sdcard').current_file,verifier)
        stamp=source.last_read_time
        if not math.isfinite(stamp):
            self.watch=None
            return
        if (self.watch is None or self.watch[0]!=key
                or not 0<=stamp-self.watch[2]<=.35 or not 0<now-self.watch[3]<=.35):
            self.watch=(key,now,stamp,now)
            return
        if stamp==self.watch[2]:
            return
        since=self.watch[1]
        self.watch=(key,since,stamp,now)
        if now-since<5.:
            return
        self.watch=None
        # Preserve the last second across the power-off reset. This copy
        # observes ADC samples only and cannot command either heater.
        previous = deepcopy(a.heat_watch.recent)
        a.stop_aux_output(now)
        if not self.begin(now,context,target,target):
            return self.stop('early warning pause unavailable')
        self.reason = 'sustained auxiliary warning'
        self.monitor.recent = previous


    def obj(self, name):
        return self.a.printer.lookup_object(name, None)

    def status(self, name, now):
        obj = self.obj(name)
        return obj.get_status(now) if obj else {}

    def eligible(self, now):
        tool, state, name, blocked = self.a.context(now)
        tools = self.status('gcode_macro TOOL_STATE', now)
        motion = self.status('toolhead', now)
        guard = self.status('flex_xy_guard', now)
        temps = self.obj('lugo_tool_temperature')
        return (not blocked and state in ('printing','paused')
                and tool == self.slot == self.fast.slot and name == self.name
                and self.sd.current_file is self.file
                and ((self.fast.phase == 'docked' and not self.fast.critical)
                     or (self.phase == 'contact_inspection' and self.contact
                         and self.fast.phase == 'dock_sensor_hold' and self.fast.critical))
                and not tools.get('changing') and not tools.get('is_parked')
                and set(motion.get('homed_axes','')) == set('xyz')
                and guard.get('state') in ('monitoring','armed') and not guard.get('trips')
                and not guard.get('suspicions')
                and not (temps and (temps.changing or temps.depth or temps.start_tool is not None))
                and self.a.dock_stage is None and not self.a.dock_pending
                and not self.a.pending_print_fault and not self.a.dock_exit)

    contact = False
    contact_guards = None
    opens = 0
    service_required = False

    def cold_open(self):
        # Never treat a reconnect as mechanical proof. Only count new edges
        # after both channels are commanded off; no retries with heat or travel.
        if (self.phase not in
                ('stopping','observing','inspection','contact_inspection')
                or any(x.target_temp or x.last_pwm_value
                       for x in (self.a.heater,self.a.nozzle_heater))):
            return False
        if not self.contact:
            self.contact = True
            self.contact_returned = False
            self.opens = 1
            if self.phase == 'inspection':
                self.phase = 'contact_inspection'
        elif self.contact_returned:
            self.contact_returned = False
            self.opens += 1
            recovery = self.fast.dock_recovery
            if isinstance(recovery.record,dict) and recovery.record.get('contact'):
                recovery.sequence += 1
                recovery.record['id'] = recovery.sequence
        if self.opens > 3 and not self.service_required:
            self.service_required = True
            record = self.fast.dock_recovery.record
            if isinstance(record,dict) and record.get('contact'):
                record['unsafe_replay'] = True
            logging.warning('Repeated open contacts: service required; no resume')
        return True

    checked_contact = False
    prime_verified = False

    def manual_checkpoint(self, now):
        a, sd = self.a, self.sd
        guard = self.status('flex_xy_guard', now)
        return (self.active and self.contact and not self.cancel_pending
                and not a.failed and not a.printer.is_shutdown()
                and not self.fast.requested and not self.fast.cleaning and not self.fast.dock_abort
                and self.pause.is_paused and self.pause.sd_paused and self.pause.pause_command_sent
                and sd.current_file is self.file and sd.must_pause_work
                and sd.file_position == sd.next_file_position == self.pose[2]
                and not sd.is_active() and not sd.is_cmd_from_sd()
                and self.obj('gcode_move').saved_states.get('PAUSE_STATE') == self.pose[1]
                and self.a.context(now)[1:3] == ('paused', self.name)
                and guard.get('state') in ('armed','monitoring')
                and not guard.get('trips') and not guard.get('suspicions')
                and set(self.status('toolhead',now)['homed_axes']) == set('xyz')
                and 0 <= now-a.source.last <= .35)

    internal_lines = ()
    resume_permit = False
    cancel_pending = False

    def locked(self):
        return self.active or self.cancel_pending or self.phase in ('stopped', 'preprime', 'preprime_cut')

    def cancel_done(self):
        if self.sd.is_active() or self.sd.current_file is not None:
            raise self.a.printer.command_error('Suspended job still open')
        self.cut()
        self.active = self.cancel_pending = False
        self.phase = 'cancelled'

    confirmed_id = None

    def resume_once(self, cmd):
        recovery = self.fast.dock_recovery
        if (self.phase != 'resuming' or not self.contact or not self.active
                or not self.checked_contact or not self.prime_verified
                or not self.manual_checkpoint(self.a.source.reactor.monotonic())
                or self.service_required or not recovery.recovering
                or not self.confirmed_id or not recovery.record
                or self.confirmed_id != recovery.record.get('id')):
            raise self.a.printer.command_error('Manual recovery confirmation required')
        self.confirmed_id = None
        if self.sd.current_file is not self.file or self.sd.file_position != self.pose[2]:
            raise self.a.printer.command_error('Print checkpoint changed')
        self.resume_permit = True
        try:
            self.pause.cmd_RESUME(cmd)
        finally:
            self.resume_permit = False

    def trend_sample(self, now, stamp, temp):
        if self.contact or self.trend_result is not None:
            return
        if self.trend_stamp != stamp and math.isfinite(temp) and math.isfinite(stamp):
            self.trend_stamp = stamp
            self.low = min(self.low,temp)
            self.high = max(self.high,temp)
            self.samples += 1
            if abs(temp-self.targets[1])>3 or abs(temp-self.peak)>4:
                self.in_band = None
            elif self.in_band is None:
                self.in_band = now

    def report_trend(self, now):
        if self.trend_result is None and now-self.started>=5.:
            stable = (self.in_band is not None and now-self.in_band>=1.
                      and self.a.valid_samples>=9 and self.samples>=9)
            self.trend_result = 'recovered' if stable else 'persistent'
            logging.warning('Auxiliary drop 5s tool=%s result=%s samples=%d '
                            'trigger=%.2f min=%.2f max=%.2f target=%.2f',
                            self.slot,self.trend_result,self.samples,self.trigger_temp,
                            self.low,self.high,self.targets[1])


    def contact_open(self, now, context, target):
        # First open during ordinary printing. No G-code or waits in ADC.
        a = self.a
        self.watch = None
        completed = self.phase == 'resumed' and self.contact and not self.locked()
        self.checked_contact = self.prime_verified = False
        self.active = self.contact = True
        self.service_required = False
        self.contact_returned = False
        self.phase = 'stopping'
        self.started = self.last_tick = now
        self.stable = None
        self.slot, _, self.name, _ = context
        self.targets = (a.nozzle_heater.target_temp, target)
        try:
            self.cut()
            self.fast = self.obj('fast_cancel')
            self.sd = self.fast.sd
            already = self.sd.must_pause_work
            self.sd.must_pause_work = True
            self.file = self.sd.current_file
            self.opens = self.opens + 1 if self.file is self.used_file else 1
            self.service_required = self.opens > 3
            self.pause = self.obj('pause_resume')
            if (already or not self.sd.is_active() or not self.file or not self.name
                    or type(self.slot) is not int or self.slot not in range(4)
                    or (self.file is self.used_file and not completed) or self.pause.is_paused
                    or self.pause.pause_command_sent or not self.eligible(now)
                    or any(h.target_temp or h.last_pwm_value
                           for h in (a.heater, a.nozzle_heater))):
                return self.stop('unverified contact pause')
            self.used_file = self.file
            self.monitor = type(a.heat_watch)()
            self.monitor.drop_limit = 15.
            self.guard_contact()
            logging.warning('Open tool contact: SD suspended, inspection required')
        except Exception:
            logging.exception('Cannot secure open tool contact')
            self.stop('cannot secure contact pause')

    def guard_contact(self):
        # Backstop direct VirtualSD and nozzle calls behind the command latch.
        n, sd = self.a.nozzle_heater, self.sd
        if self.contact_guards is not None:
            if self.contact_guards[0] is not n or self.contact_guards[1] is not sd:
                raise RuntimeError('contact guard owner changed')
            return
        def guard(fn, heat):
            def checked(*args, **kwargs):
                if not heat and self.phase == 'preprime_retry':
                    if (not self.resume_permit or sd.current_file is not self.file
                            or sd.file_position != self.pre_offset or sd.next_file_position != self.pre_offset
                            or self.fast.requested or self.fast.cleaning or self.a.failed):
                        raise self.a.printer.command_error('Print checkpoint locked')
                    self.resume_permit = False
                if self.locked():
                    if not heat and self.phase == 'resuming' and self.resume_permit:
                        self.resume_permit = False
                        if (sd.current_file is self.file and sd.file_position == self.pose[2]
                                and sd.next_file_position == self.pose[2] and not self.fast.requested
                                and not self.fast.cleaning and not self.a.printer.is_shutdown()):
                            return fn(*args, **kwargs)
                    if heat and self.setting and (self.contact and
                            (self.phase == 'manual_dock' and self.checked_contact
                             and self.manual_checkpoint(self.a.source.reactor.monotonic()))):
                        return fn(*args, **kwargs)
                    if not heat or (args[0] if args else kwargs.get(heat)) != 0.:
                        raise self.a.printer.command_error('Tool contact inspection required')
                return fn(*args, **kwargs)
            return checked
        sd.do_resume = guard(sd.do_resume, False)
        for name in ('do_reset', '_reset_file', '_load_file', 'set_file_position'):
            if hasattr(sd,name):
                original = getattr(sd,name)
                def protect(*args, _fn=original, **kwargs):
                    if self.locked():
                        raise self.a.printer.command_error('Print checkpoint locked')
                    return _fn(*args, **kwargs)
                setattr(sd,name,protect)
        n.set_temp = guard(n.set_temp, 'degrees')
        if hasattr(n, 'alter_target'):
            n.alter_target = guard(n.alter_target, 'target_temp')
        self.contact_guards = (n, sd)

    def preprime_pose(self, now):
        head = self.obj('toolhead')
        end, clock, empty = head.check_busy(now)
        pose = head.get_status(now)
        move = self.status('gcode_move', now)
        xyz = tuple(pose['position'][:3])
        guard = self.status('flex_xy_guard', now)
        if (not empty or not end <= clock or set(pose['homed_axes']) != set('xyz')
                or guard.get('trips') or guard.get('suspicions')
                or guard.get('state') not in ('monitoring', 'armed', 'needs_calibration', 'observe_only')
                or not move['absolute_coordinates'] or not all(map(math.isfinite, xyz))
                or not all(abs(xyz[i]-move['gcode_position'][i]) <= .1 for i in (0, 1))):
            raise ValueError('Dock recovery pose check failed')
        return (xyz, tuple(move['position']), tuple(move['gcode_position']),
                tuple(move['homing_origin']), self.fast.dock_recovery.mesh_state())

    def begin_preprime(self, now, context, temperature, target, pwm):
        # ADC callback: no motion, no G-code, no waiting. Only the live
        # pre-prime wait frame can take ownership of this checkpoint.
        a = self.a
        fast = self.obj('fast_cancel')
        if (self.locked() or a.dock_stage != 'preheat' or not a.prime_waiting
                or context[1] != 'printing' or not context[2] or context[3]
                or a.dock_pending or a.dock_open_until is not None or a.dock_exit
                or a.pending_print_fault or a.prime_incomplete or a.failed
                or fast.phase != 'docking' or fast.slot not in range(4)
                or fast.slot != a.dock_checked_slot or fast.dock_abort):
            return False
        rec = fast.dock_recovery
        sd = fast.sd
        pause = self.obj('pause_resume')
        if (rec.recovering or not rec.candidate or rec.candidate[1] != fast.slot
                or rec.outer_command not in ('START_PRINT', 'CHANGE_TOOL')
                or fast.command_depth != rec.candidate[0]+1
                or not sd.is_active() or not sd.is_cmd_from_sd() or sd.must_pause_work
                or sd.current_file is None or sd.current_file is self.used_file
                or pause.is_paused or pause.pause_command_sent):
            return False
        self.fast, self.sd, self.slot = fast, sd, fast.slot
        self.file, self.name = sd.current_file, context[2]
        self.pre_offset = sd.get_file_position()
        sd.must_pause_work = True
        self.cut()
        self.guard_contact()
        self.pre_pose = self.preprime_pose(now)
        self.pre_deadline = now + .35
        self.pre_message = 'Auxiliary rapid temperature drop (%.1f/%.1f C, PWM %.3f)' % (temperature, target, pwm)
        self.pre_context = context
        self.pre_empty = False
        self.phase = 'preprime_cut'
        return self.outputs_off()

    def outputs_off(self):
        return all(h.target_temp == h.last_pwm_value == 0.
                   for h in (self.a.heater, self.a.nozzle_heater))

    def finish_preprime(self, gcmd, now):
        a, fast = self.a, self.fast
        rec = fast.dock_recovery
        try:
            if (now > self.pre_deadline or not self.outputs_off() or a.failed
                    or a.dock_open_until is not None or not 0 <= now-a.source.last <= .35
                    or self.sd.current_file is not self.file or not self.sd.must_pause_work
                    or self.sd.get_file_position() != self.pre_offset
                    or self.pre_context != a.context(now) or self.slot != fast.slot
                    or fast.phase != 'docking' or a.dock_stage != 'preheat'
                    or self.pre_pose != self.preprime_pose(now)):
                raise ValueError('Dock recovery pose check failed')
            self.internal_lines = ['SAVE_GCODE_STATE NAME=PAUSE_STATE']
            a.hold_dock(gcmd, fast, self.pre_message,
                        replay=True)
            pause = self.obj('pause_resume')
            if not (pause.is_paused and pause.sd_paused and fast.dock_abort
                    and self.sd.must_pause_work and self.outputs_off()):
                raise ValueError('Held print changed')
            self.phase = 'preprime'
            self.used_file = self.file
            record = rec.record
            if record:
                route = record['route']
                x, y = self.pre_pose[0][:2]
                record['preprime'] = True
                if not (record['file'] is self.file and record['offset'] == self.pre_offset
                        and abs(x-route['retry_x']) <= .1 and abs(y-route['retry_y']) <= .1):
                    record['unsafe_replay'] = True
        except Exception:
            logging.exception('Cannot verify pre-prime pause')
            self.stop('verification failed')
        finally:
            self.internal_lines = ()

    def preprime_edge(self, empty):
        if self.pre_empty != empty:
            self.pre_empty = empty
            rec = self.fast.dock_recovery
            rec.sequence += 1
            if rec.record:
                rec.record['id'] = rec.sequence

    def begin(self, now, context, target, peak, trigger=None):
        a = self.a
        self.watch = None
        # The optional travel feature must never gate a stationary safety pause.
        if context[1]!='printing' or self.locked():
            return False
        try:
            self.contact = False
            self.opens = 0
            self.service_required = False
            self.slot, _, self.name, _ = context
            self.fast = self.obj('fast_cancel')
            self.pause = self.obj('pause_resume')
            self.sd = getattr(self.fast,'sd',None)
            if self.sd is None or self.pause is None:
                return False
            self.file = self.sd.current_file
            self.targets = (a.nozzle_heater.target_temp, target)
            if (self.status('flex_xy_guard',now).get('state') != 'monitoring'
                    or type(self.slot)!=int or self.slot not in range(4) or not self.name or not self.file
                    or self.file is self.used_file or not self.sd.is_active()
                    or self.sd.must_pause_work or self.pause.is_paused
                    or self.pause.pause_command_sent or not self.eligible(now)
                    or not all(math.isfinite(v) and v>0 for v in self.targets)
                    or not math.isfinite(peak) or (trigger is None and abs(peak-target)>5.)
                    or a.heater.target_temp or a.heater.last_pwm_value):
                return False
            self.sd.must_pause_work = True
            # Start a separate post-trip history, excluding the triggering
            # edge. Target=0 resets the normal PID-response watch.
            self.monitor = type(a.heat_watch)()
            self.monitor.drop_limit = 15.
            self.used_file = self.file
            self.active = True
            self.phase = 'stopping'
            self.started = self.last_tick = now
            self.deadline = now + min(5., getattr(a.source,'drop_observe_seconds',5.))
            self.peak = peak
            self.last_sample = self.stable = None
            self.retried = False
            self.cut()
            self.guard_contact()
            self.trend_result = self.trend_stamp = self.in_band = None
            self.trigger_temp = self.low = self.high = peak if trigger is None else trigger
            self.samples = 0
            logging.warning('Auxiliary drop hold slot=%d file=%s',self.slot,self.name)
            return True
        except Exception:
            logging.exception('Cannot arm auxiliary hold')
            return False

    def cut(self):
        self.a.heater.set_temp(0.)
        self.off = self.a.heat_off_sequence
        nozzle = self.a.nozzle_heater
        nozzle.set_temp(0.)
        if nozzle.last_pwm_value:
            # Queue zero now, even when a PWM change <5% would be suppressed.
            now = self.a.source.reactor.monotonic()
            clock = nozzle.mcu_pwm.get_mcu().estimated_print_time(now)
            deadband = nozzle.min_pwm_change
            try:
                nozzle.min_pwm_change = 0.
                nozzle.set_pwm(clock, 0.)
            finally:
                nozzle.min_pwm_change = deadband

    def stop(self, reason):
        self.active = False
        self.phase = 'stopped'
        try:
            self.cut()
        finally:
            self.a.fault(('Tool contact inspection stopped: ' if self.contact else 'Auxiliary rapid temperature drop recovery stopped: ')+reason)

    def locked_pose(self, now):
        return (tuple(self.status('toolhead',now)['position']),
                deepcopy(self.obj('gcode_move').saved_states.get('PAUSE_STATE')),
                self.sd.file_position)

    def unchanged(self):
        # Native RESUME restores PAUSE_STATE with MOVE=1. It must be a
        # zero-distance restore, including the original extrusion frame.
        state = self.pose[1]
        m = self.obj('gcode_move')
        if (not self.sd.must_pause_work or not self.pause.pause_command_sent
                or self.sd.next_file_position != self.pose[2]
                or type(self.pose[2]) is not int or self.pose[2]<0):
            return False
        for key in ('absolute_coord','allow_absolute_extrude','last_position',
                    'base_position','homing_position','speed','speed_factor','extrude_factor'):
            if key not in state or getattr(m,key,None)!=state[key]:
                return False
        return (all(len(state[k])>=4 and all(math.isfinite(v) for v in state[k])
                    for k in ('last_position','base_position','homing_position'))
                and all(math.isfinite(v) for v in self.pose[0])
                and all(math.isfinite(state[k]) for k in ('speed','speed_factor','extrude_factor')))

    def tick(self, now):
        try:
            self._tick(now)
        except Exception:
            logging.exception('Auxiliary hold failed')
            self.stop('verification failed')

    def _tick(self, now):
        a, sd, pause = self.a,self.sd,self.pause
        if a.printer.is_shutdown() or self.fast.requested or self.fast.cleaning:
            self.active = False
            self.cancel_pending = True
            self.phase = 'cancelled'
            self.cut()
            return
        if self.phase=='resuming':
            return
        if not 0 <= now-self.last_tick <= .35:
            return self.stop('delayed watchdog')
        self.last_tick=now
        if self.phase == 'manual_dock':
            if not self.manual_checkpoint(now):
                return self.stop('manual docking checkpoint changed')
            if not self.checked_contact and any(h.target_temp or h.last_pwm_value
                    for h in (a.heater,a.nozzle_heater)):
                return self.stop('heat before confirmed docking')
            return
        if self.phase == 'manual_failed':
            if (sd.is_active() or not pause.is_paused or not sd.must_pause_work
                    or any(h.target_temp or h.last_pwm_value for h in (a.heater,a.nozzle_heater))):
                return self.stop('unsafe manual recovery state')
            return
        if self.phase == 'inspection':
            stamp = a.source.last_read_time
            if (not math.isfinite(stamp) or self.last_sample is None
                    or not 0 <= stamp-self.last_sample <= .35
                    or (stamp == self.last_sample and now-self.sample_seen > .35)):
                return self.stop('sensor timing during inspection')
            if stamp != self.last_sample:
                self.last_sample,self.sample_seen = stamp,now
            if (self.sd.current_file is not self.file or not pause.is_paused or not pause.sd_paused
                    or sd.is_active() or not sd.must_pause_work or not self.unchanged()
                    or self.pose != self.locked_pose(now)
                    or any(x.target_temp or x.last_pwm_value for x in (a.heater,a.nozzle_heater))
                    or not 0 <= now-a.source.last <= .35):
                return self.stop('inspection state changed')
            return
        if not self.eligible(now) or (self.off != a.heat_off_sequence and not self.contact):
            return self.stop('job, tool or heater changed')
        nozzle, aux = a.nozzle_heater,a.heater
        if (nozzle.target_temp,aux.target_temp) != (0.,0.):
            return self.stop('target changed')
        mutex = a.source.gcode.get_mutex()
        if self.phase=='stopping':
            if now-self.started > 1.5 or pause.is_paused or not sd.must_pause_work:
                return self.stop('pause not confirmed')
            if sd.is_active() or sd.is_cmd_from_sd() or mutex.test():
                return
            with mutex:
                pause.sd_paused = pause.pause_command_sent = True
                self.internal_lines = ['SAVE_GCODE_STATE NAME=PAUSE_STATE']
                try:
                    pause.cmd_PAUSE(None)
                finally:
                    self.internal_lines = ()
                self.pose = self.locked_pose(now)
                if not self.pose[1] or not pause.is_paused:
                    return self.stop('no saved pause')
                self.phase='observing'
                if not self.contact:
                    a.source.gcode.respond_info('Auxiliary %s. Print paused. Inspect tool before parking.' % self.reason)
        if (not pause.is_paused or not pause.sd_paused or sd.is_active()
                or sd.is_cmd_from_sd() or self.pose!=self.locked_pose(now)):
            return self.stop('pause or position changed')
        if not self.unchanged():
            return self.stop('saved print state changed')
        head=self.status('toolhead',now)
        if head['print_time'] > head['estimated_print_time'] or not self.obj('toolhead').lookahead.is_empty():
            if self.phase=='observing' and self.stable is None and now-self.started<3.:
                return
            return self.stop('motion not settled')
        if self.contact:
            # Never enter thermal auto-recovery, even on a perfect reconnection.
            if (nozzle.last_pwm_value or aux.last_pwm_value
                    or not math.isfinite(a.source.last) or not 0 <= now-a.source.last <= .35):
                return self.stop('unsafe contact inspection')
            if self.phase != 'contact_inspection':
                self.phase = 'contact_inspection'
                if not self.service_required:
                    self.fast.dock_recovery.capture_contact(self)
                if self.service_required:
                    a.source.gcode.respond_info('Repeated contact losses. Service required. Print remains paused.')
                else:
                    a.source.gcode.respond_info('Tool contact lost. Print paused for inspection.')
            return
        sensor=a.source.get_status(now)
        t=sensor.get('temperature')
        stamp=a.source.last_read_time
        if (sensor['state']!='connected' or t is None or not math.isfinite(t)
                or not math.isfinite(stamp) or not 0 <= now-a.source.last <= .35
                or a.source.last < self.started-.35):
            return self.stop('no trustworthy reading')
        if self.phase=='observing' and (nozzle.last_pwm_value or aux.last_pwm_value):
            if now-self.started < .5:
                return
            return self.stop('PWM still active')
        if self.phase=='observing':
            self.trend_sample(now,stamp,t)
            self.report_trend(now)
        if self.phase=='observing' and now>=self.deadline:
            if self.last_sample is not None and not 0 <= stamp-self.last_sample <= .35:
                return self.stop('sensor timing at inspection')
            if self.last_sample == stamp and now-self.sample_seen > .35:
                return self.stop('frozen sensor at inspection')
            if self.last_sample != stamp:
                self.last_sample,self.sample_seen = stamp,now
            # No thermal reading proves mechanical attachment. Preserve a
            # manual inspection record even if the route cannot be certified.
            # Only defer the handoff to inspection. Both channels are off,
            # SD is suspended and pose, sensor freshness and PWM are checked
            # again each tick. Never block the reactor waiting for the mutex.
            if mutex.test():
                if (now < self.deadline + .30 and sd.must_pause_work
                        and pause.pause_command_sent and not self.fast.cleaning):
                    return
                return self.stop('G-code busy at observation deadline')
            with mutex:
                self.phase='inspection'
                fast=self.fast
                fast.phase='dock_sensor_hold'
                fast.critical=True
                fast.message='Auxiliary %s: inspect tool and rack' % self.reason
                recovery=fast.dock_recovery
                # A thermal pause uses the same explicit, empty-mount recovery
                # after the operator actually removes the tool.
                recovery.capture_contact(self)
                a.show_tool_fault(self.slot,fast.message)
                # A one-time park permission cannot guarantee continuous
                # path clearance or verified attachment after a new dock.
                return
        if self.last_sample == stamp:
            if now - self.sample_seen > .35:
                return self.stop('frozen sensor timestamp')
            return
        self.sample_seen = now
        if self.last_sample is not None and not 0 < stamp-self.last_sample <= .35:
            return self.stop('sensor timing')
        self.last_sample=stamp
        if self.phase=='observing' and abs(t-self.peak)>4. and self.stable is not None:
            return self.stop('intermittent temperature')
        valid=(a.valid_samples>=9 and abs(t-self.targets[1])<=3.)
        # A thermal recovery is diagnostic only. Never issue heat, travel or
        # resume on this route. An open thermistor cannot prove tool position.
        if valid and abs(t-self.peak)<=4.:
            if self.stable is None:
                self.stable = stamp
        else:
            self.stable = None
