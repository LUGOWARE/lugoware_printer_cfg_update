# Adapter for the existing PA2 input. Uses Klipper's normal Heater and verifier.
import logging
from collections import deque
import math

# Local dispatch budget for the auxiliary PID only. Never add it to the
# normal 100 ms sensor period or to explicit heater stop commands.
_AUX_TX_MARGIN = .040
_AUX_MAX_ON_DELAY = .200

if __package__:
    from .lugo_dock_recovery import rack_exit_steps
    from .lugo_aux_trace import DropTrace
    from .lugo_aux_hold import DropHold
else:
    from lugo_dock_recovery import rack_exit_steps
    from lugo_aux_trace import DropTrace
    from lugo_aux_hold import DropHold


HEAT_STALL = 'Auxiliary heating stalled; inspect heater, contacts and sensor before resuming'


def stalled_preheat(samples, now, temp, target, pwm):
    # Only the current uninterrupted, high-duty pre-prime interval counts.
    # Klipper's independent verifier stays active throughout.
    if not (math.isfinite(temp) and target - temp >= 20. and pwm >= .95):
        samples.clear()
        return False
    if samples and now - samples[-1][0] > 1.5:
        samples.clear()
    samples.append((now, temp))
    while len(samples) > 1 and now - samples[1][0] >= 12.:
        samples.popleft()
    if now - samples[0][0] < 12.:
        return False
    values = [value for _, value in samples]
    return max(values) - min(values) < 2.


class AuxiliaryHeatWatch:
    """Use MCU sample timestamps and commanded PWM, not estimated contact power."""
    # Preserve the stricter secondary fault threshold during a hold or travel.
    drop_limit = 30.

    def __init__(self):
        self.recent = deque(maxlen=24)
        self.high = deque(maxlen=128)
        self.cold_since = None
        self.target = None

    def reset(self):
        self.target = None
        self.recent.clear()
        self.high.clear()
        self.cold_since = None

    def observe(self, t, temp, target, pwm, maximum, *, rebound=None, recovery=None):
        if target <= 0.:
            self.reset()
            return
        if self.recent:
            gap = t - self.recent[-1][0]
            if gap <= 0.:
                return
            if gap > 1.5:
                self.reset()
        while self.recent and t - self.recent[0][0] > 1.0:
            self.recent.popleft()
        # During a verified rebound only, compare against the unchanged
        # setpoint. Keep all samples for fresh drops and high-duty checks.
        if (rebound is not None or recovery is not None) and temp >= target + 20.:
            return 'rapid temperature rise'
        for sample_time, prior in self.recent:
            if prior - temp >= self.drop_limit:
                return 'rapid temperature drop'
            if temp >= prior + 20.:
                if recovery is None or not recovery.covers(sample_time):
                    return 'rapid temperature rise'
        self.recent.append((t, temp))

        # The effective heater target may change via the screen, G-code or
        # tool sync. Never mix high-duty trends across targets. Keep the
        # independent fast sensor checks above active across every edit.
        if target != self.target:
            self.target = target
            self.high.clear()
            self.cold_since = None
        if maximum <= 0. or pwm < .90 * maximum or temp > target:
            self.high.clear()
            self.cold_since = None
            return
        self.high.append((t, temp))
        while len(self.high) > 1 and t - self.high[1][0] >= 8.:
            self.high.popleft()
        if target - temp < 20.:
            self.cold_since = None
        elif self.cold_since is None:
            self.cold_since = t
        elif t - self.cold_since >= 8. and temp - self.high[0][1] < 2.:
            return 'insufficient temperature gain at high PWM'
        if target - temp >= 15.:
            peak = max((v for stamp,v in self.high if t-stamp <= 5.),default=temp)
            if peak-temp >= 20. and target-temp >= 20.:
                return 'temperature falling at high PWM (20C)'
            if peak-temp >= 15.:
                return 'temperature falling at high PWM (early)'


class PrintDropBand:
    """Secondary warning for an uninterrupted print, sampled on the MCU clock."""
    def __init__(self):
        self.recent = deque(maxlen=24)
        self.recovery_ranges = deque(maxlen=24)
        self.reset()

    def reset(self):
        self.recent.clear()
        self.key = self.file = self.last = self.since = None
        self.seen = False
        self.first_drop = None
        self.rebound_allowed = False
        self.clear_recovery()

    def clear_recovery(self):
        self.recovery_start = None
        self.near_since = None
        self.qualified_since = None
        self.recovered_at = self.recovery_start_completed = None
        self.recovery_ranges.clear()

    def covers(self, sample_time):
        return any(start < sample_time <= end for start, end in self.recovery_ranges)

    def track_recovery(self, stamp, temp, target):
        # Never change the larger drop monitor's seen/since or restart its timer.
        if self.qualified_since is None:
            self.qualified_since = stamp
        if self.recovery_start is not None and stamp - self.recovery_start >= 5.:
            self.recovery_start = None
            self.recovery_ranges.clear()
        if temp < target and self.recovery_start is None:
            lower = max(stamp - 1., self.qualified_since, self.recovered_at or self.qualified_since)
            peak, when = max(((v, t) for t, v in self.recent
                              if lower <= t < stamp), default=(temp, stamp))
            if 5. <= peak - temp < 30.:
                self.near_since = None
                self.recovery_start = stamp
                self.recovery_ranges.append((when, stamp))
                self.recovered_at = None
        if self.recovery_start is not None:
            self.recovery_ranges[-1] = (self.recovery_ranges[-1][0], stamp)
            # A full comparison window back inside the noise band also
            # ends the descent. Later samples must qualify independently.
            if temp <= target - 5.:
                self.near_since = None
            elif self.near_since is None:
                self.near_since = stamp
            if temp >= target or (self.near_since is not None
                                  and stamp - self.near_since >= 1.):
                self.recovered_at = stamp
                self.recovery_start_completed = self.recovery_start
                self.recovery_start = None
            return self
        if self.recovery_start_completed is not None and stamp - self.recovery_start_completed < 5.:
            return self

    def observe(self, key, job, stamp, temp):
        if self.key != key or self.file is not job or (
                self.last is not None and stamp - self.last > .35):
            self.reset()
            self.key, self.file = key, job
        if self.last is not None and stamp <= self.last:
            return
        self.last = stamp
        if self.since is not None:
            # Freeze the pre-drop peak. An overlapping window is not a new event.
            if self.peak - temp >= 20.:
                if stamp - self.since >= 5.:
                    return 'persistent'
                return
            self.since = None
            self.recent.clear()
        while self.recent and stamp - self.recent[0][0] > 1.:
            self.recent.popleft()
        peak = max((v for _, v in self.recent), default=temp)
        self.recent.append((stamp, temp))
        if 20. <= peak - temp < 30.:
            self.peak = peak
            self.since = stamp
            if self.seen:
                return 'repeated'
            self.seen = True
            self.first_drop = stamp


class DetachableHeaterSensor:
    def __init__(self, source, config):
        self.source = source
        self.printer = source.printer
        self.heater = None
        self.callback = None
        self.failed = False
        self.heat_watch = AuxiliaryHeatWatch()
        self.print_band = PrintDropBand()
        self.trace = DropTrace()
        self.drop_hold = DropHold(self)
        self.start_time = None
        self.valid_samples = 0
        self.heat_start = None
        self.last_active = None
        self.dock_pending = False
        self.manual_detach = None
        self.dock_checked_slot = None
        self.heat_off_sequence = 0
        self.reset_nozzle_target = None
        self.manual_controls = None
        self.manual_targets = None
        self.require_open = False
        self.manual_parked = False
        self.dock_stage = None
        self.dock_open_until = None
        self.dock_retries = 0
        self.prime_incomplete = False
        self.print_heat_key = None
        self.print_cooling = None
        self.print_heat_ready = False
        self.print_heat_fault_since = None
        self.pending_print_fault = None
        self.dock_exit = None
        source.gcode.register_command("TOOLHEAD_DOCK_HEAT", self.dock_heat)
        source.gcode.register_command("TOOLHEAD_CHECK_DOCK_READY", self.check_dock_before_heat)
        source.gcode.register_command("TOOLHEAD_WAIT_FOR_PRIME", self.wait_for_prime,
                                           desc="Wait for auxiliary toolhead temperature before prime")
        source.gcode.register_command("TOOLHEAD_PARK_OFF", self.park_off)
        source.gcode.register_command("TOOLHEAD_CHECK_PARKED", self.check_park_complete)
        source.gcode.register_command("TOOLHEAD_PRIME_COMPLETE", self.prime_complete)
        source.gcode.register_command("TOOLHEAD_VERIFY_DOCK_EXIT", self.verify_dock_exit)
        source.gcode.register_command("TOOLHEAD_FAULT_PAUSE", self.fault_pause)
        source.gcode.register_command("TOOLHEAD_FAULT_RETURN", self.fault_return)
        source.gcode.register_command("TOOLHEAD_PAUSE_PARK", self.pause_park)
        self.minimum = 0.
        self.maximum = 60.
        source.heater_adapter = self
        self.printer.register_event_handler('klippy:ready', self.ready)

    def setup_minmax(self, minimum, maximum):
        self.minimum, self.maximum = minimum, maximum

    def get_report_time_delta(self):
        return .1

    def setup_callback(self, callback):
        self.callback = callback
        self.heater = heater = callback.__self__
        original_set_temp = heater.set_temp
        self.original_set_temp = original_set_temp
        original_alter_target = heater.alter_target
        original_status = heater.get_status
        original_pwm = heater.set_pwm
        self.pwm_sample_active = self.pwm_deadline_fault = False
        self.pwm_fresh_after = None
        self.pwm_late_count = 0

        def guarded_pwm(read_time, value):
            # MCU sample time. Limit duty, never raise PID demand. No delayed
            # callbacks that could turn heating back on after a cancel.
            ramping = False
            if (self.failed or self.valid_samples < 9 or self.manual_detach is not None
                    or heater.target_temp <= 0.):
                self.heat_start = None
                value = 0.
            else:
                if self.heat_start is None:
                    self.heat_start = read_time
                    self.ramp_complete = False
                elapsed = read_time - self.heat_start
                if not self.ramp_complete:
                    ramping = True
                    self.ramp_complete = elapsed >= 3.5
                    limit = heater.max_power * min(1., max(0., elapsed - .5) / 3.)
                    value = min(value, limit)
            # Check immediately before submission. Keep the PID and safety
            # measurements on the ADC clock. Leave the heater period intact.
            if self.pwm_sample_active and (heater.target_temp > 0. or heater.last_pwm_value):
                mcu = heater.mcu_pwm.get_mcu()
                current = mcu.estimated_print_time(self.source.reactor.monotonic())
                delay = heater.get_pwm_delay()
                lead = read_time + delay - current
                if not math.isfinite(lead) or not math.isfinite(value):
                    self.pwm_deadline_fault = True
                    return
                # Only extend an already-powered increase. MCU_pwm uses
                # the previous command clock as minclock for the next one.
                # Preserve a TX margin before both an immediate explicit OFF
                # and an OFF on the next ADC sample. Never move OFF later.
                if (0. < heater.last_pwm_value < value and lead < _AUX_TX_MARGIN
                        and self.pwm_fresh_after is None and not self.pwm_deadline_fault):
                    deadline = min(read_time + _AUX_MAX_ON_DELAY,
                                   current + delay - _AUX_TX_MARGIN,
                                   read_time + self.get_report_time_delta()
                                   + delay - _AUX_TX_MARGIN)
                    # Reject rounded ties. Keep original ADC time for PID.
                    if (deadline - current > _AUX_TX_MARGIN + 1.e-6
                            and deadline - delay <= heater.verify_mainthread_time):
                        read_time = deadline - delay
                        lead = deadline - current
                if not value or read_time > heater.verify_mainthread_time:
                    # Do not postpone an existing OFF deadline. If already
                    # missed with power on, shut down outside the heater lock.
                    if heater.last_pwm_value and lead <= 0.:
                        self.pwm_deadline_fault = True
                        return
                    value = 0.
                    if (self.pwm_fresh_after is not None and
                            read_time > self.pwm_fresh_after and lead >= _AUX_TX_MARGIN):
                        self.pwm_fresh_after = None
                elif lead < _AUX_TX_MARGIN:
                    self.pwm_late_count += 1
                    # Repeated misses or a sample two periods old require a
                    # shutdown. Heater.temperature_callback still holds a lock.
                    if self.pwm_fresh_after is not None or lead <= -delay:
                        self.pwm_deadline_fault = True
                        return
                    self.pwm_fresh_after = current
                    if not heater.last_pwm_value:
                        return
                    # Fail closed on an insufficient budget. Last normal update was
                    # earlier than the missed deadline (ordered ADC samples).
                    read_time, value = current + _AUX_TX_MARGIN - delay, 0.
                elif self.pwm_fresh_after is not None:
                    if read_time <= self.pwm_fresh_after:
                        return
                    self.pwm_fresh_after = None
            # Klipper normally suppresses small changes, including a transition
            # to zero below 5%. Never suppress a stop or a ramp step.
            if ((ramping and value != heater.last_pwm_value)
                    or (not value and heater.last_pwm_value)):
                deadband = heater.min_pwm_change
                try:
                    heater.min_pwm_change = 0.
                    return original_pwm(read_time, value)
                finally:
                    heater.min_pwm_change = deadband
            return original_pwm(read_time, value)

        def guarded_set_temp(degrees):
            if not degrees and self.manual_detach is not None:
                deadline, _, context = self.manual_detach
                self.manual_detach = (deadline, 0., context)
            if not degrees:
                self.dock_pending = False
                self.heat_off_sequence += 1
            if degrees:
                if self.drop_hold.locked() and not self.drop_hold.setting:
                    raise self.printer.command_error('Auxiliary drop verification in progress')
                if self.preheat_dock_unchecked():
                    return
                status = self.source.get_status(self.source.reactor.monotonic())
                if self.failed or status['state'] != 'connected' or self.valid_samples < 9:
                    raise self.printer.command_error('Toolhead sensor is not connected; heating blocked')
            original_set_temp(degrees)
            if degrees:
                self.reset_nozzle_target = None
            if not degrees:
                self.heat_start = None
                self.heat_watch.reset()
        def guarded_alter_target(degrees):
            if not degrees:
                self.heat_off_sequence += 1
            if not degrees and self.manual_detach is not None:
                deadline, _, context = self.manual_detach
                self.manual_detach = (deadline, 0., context)
            if degrees and self.drop_hold.locked() and not self.drop_hold.setting:
                self.fault('Auxiliary target override during drop verification')
                return
            if degrees and self.preheat_dock_unchecked():
                return
            if degrees and (self.failed or self.valid_samples < 9 or self.source.get_status(
                    self.source.reactor.monotonic())['state'] != 'connected'):
                if not heater.target_temp and not heater.last_pwm_value and not self.failed:
                    original_alter_target(0.)
                    logging.warning('Auxiliary heat request refused: sensor unavailable')
                    return
                self.fault('Sensor unavailable during heater control')
                return
            original_alter_target(degrees)
            if not degrees:
                self.heat_start = None
                self.heat_watch.reset()
        def status(eventtime):
            result = original_status(eventtime)
            sensor = self.source.get_status(eventtime)
            result['manual_inspection'] = self.manual_inspection is not None
            state = 'checking' if self.manual_detach is not None or self.manual_inspection is not None else sensor['state']
            if state != 'connected':
                result['temperature'] = None
            result['sensor_state'] = state
            result['reconnect_pending'] = False  # Compatibility with older screens.
            return result
        heater.set_temp = guarded_set_temp
        heater.set_pwm = guarded_pwm
        heater.alter_target = guarded_alter_target
        heater.get_status = status

    def preheat_dock_unchecked(self):
        fast = self.printer.lookup_object('fast_cancel', None)
        return (getattr(self, 'parking_output_wait', False)
                or (fast is not None and (fast.phase == 'parking'
                    or (fast.phase in ('docking', 'priming')
                        and fast.slot != self.dock_checked_slot))))

    def check_park_complete(self, gcmd):
        fast = self.printer.lookup_object('fast_cancel')
        if fast.requested or fast.cleaning:
            return
        self.source.begin_link_check()
        if self.wait_dock_link(fast, 'disconnected', self.source.reactor.monotonic() + 2.):
            return
        if fast.requested or self.printer.is_shutdown():
            fast.dock_abort = True
            return
        self.hold_dock(gcmd, fast, 'Toolhead position or connection uncertain; print paused',
                       park_check=True)

    def check_dock_before_heat(self, gcmd):
        fast = self.printer.lookup_object('fast_cancel')
        self.dock_retries = 0
        self.prime_incomplete = False
        if fast.phase != 'docking' or fast.slot not in range(4):
            raise gcmd.error('Dock sensor check requires an active dock slot')
        self.dock_checked_slot = None
        self.dock_pending = False
        if self.heater.target_temp or self.heater.last_pwm_value:
            logging.warning('Auxiliary heater active before dock validation; switching it off')
            self.wait_aux_output_off()
        reactor = self.source.reactor
        self.source.begin_link_check()
        if self.wait_dock_link(fast, 'connected', reactor.monotonic() + 1.5):
            self.dock_checked_slot = fast.slot
            hold = self.drop_hold
            if hold.phase == 'manual_dock':
                if (hold.slot != fast.slot or hold.checked_contact or
                        not hold.manual_checkpoint(reactor.monotonic())):
                    raise gcmd.error('Contact recovery checkpoint changed')
                hold.checked_contact = hold.setting = True
            return
        if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'manual_dock':
            raise gcmd.error('Contact not restored. Inspect tool and heater contacts.')
        if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry':
            raise gcmd.error('Contact not restored. Inspect tool and heater contacts.')
        for attempt in range(3):
            if self.failed or self.printer.is_shutdown():
                raise gcmd.error('Toolhead safety stop during dock check')
            if fast.stop_wait():
                fast.dock_abort = True
                return
            status = self.source.get_status(reactor.monotonic())
            temp = status['temperature']
            if status['state'] == 'connected' and temp is not None and self.minimum <= temp <= self.maximum and self.valid_samples >= 9:
                self.dock_checked_slot = fast.slot
                return
            if status['state'] == 'disconnected' and self.context(reactor.monotonic())[1] == 'printing':
                self.dock_open_until = reactor.monotonic() + 5.
                if self.recover_dock(gcmd, fast, 0., after_prime=False):
                    self.dock_checked_slot = fast.slot
                return
            if not attempt:
                self.printer.lookup_object('extruder').get_heater().set_temp(0.)
            if attempt == 2:
                break
            if fast.slot in range(4) and status['state'] == 'connected' and temp is not None and temp < self.minimum:
                if not self.retry_at_dock(fast, status):
                    break
            else:
                reactor.pause(reactor.monotonic() + 1.)
        if fast.stop_wait():
            fast.dock_abort = True
            return
        self.pause_at_dock(gcmd, fast, 'Toolhead sensor check failed; print paused')

    def hold_dock(self, gcmd, fast, message, replay=False, print_fault=None, returned=False,
                  park_check=False):
        self.dock_stage = None
        self.dock_pending = False
        self.dock_exit = None
        self.heater.set_temp(0.)
        self.printer.lookup_object('extruder').get_heater().set_temp(0.)
        if (fast.phase == 'dock_sensor_hold' and fast.dock_recovery.available()
                and self.printer.lookup_object('pause_resume').is_paused):
            # A repeated contact report must not replace the sealed SD continuation.
            fast.dock_abort = True
            self.show_tool_fault(fast.slot, message)
            return
        if replay:
            fast.dock_recovery.begin_hold(fast.slot, returned=returned)
        elif not fast.dock_recovery.recovering_print():
            fast.dock_recovery.record = None
        fast.phase = 'dock_sensor_hold'
        fast.critical = True
        fast.message = message
        try:
            self.printer.lookup_object('pause_resume').cmd_PAUSE(gcmd)
            if park_check:
                try:
                    fast.dock_recovery.begin_park_hold(fast.slot, getattr(self, 'pause_slot', None))
                except Exception:
                    fast.dock_recovery.record = None
                    logging.exception('Could not capture interrupted parking. Print remains paused.')
            if print_fault is not None:
                fast.dock_recovery.begin_print_hold(*print_fault)
                try:
                    fast.dock_recovery.park_print_hold(gcmd, return_on_failure=True)
                except self.source.gcode.error:
                    logging.exception('Automatic parking of the held print could not finish')
        finally:
            # Let BASE_PAUSE save its position before stopping the dock macro.
            fast.dock_abort = True
        self.show_tool_fault(fast.slot, message)

    def show_tool_fault(self, slot, reason):
        text = 'T%d 툴헤드의 센서를 확인하세요' % (slot + 1) if slot in range(4) else '툴헤드의 센서를 확인하세요'
        if reason.startswith('Auxiliary rapid temperature drop ('):
            text = reason
        elif HEAT_STALL in reason:
            text = reason.split(HEAT_STALL)[0] + HEAT_STALL
        gcode = self.source.gcode
        if text != reason:
            gcode.respond_info(reason)
        display = self.printer.lookup_object('display_status', None)
        if display is not None:
            display.message = text
        gcode.respond_info(text)

    def retry_at_dock(self, fast, status):
        temperature = status['temperature']
        slot = fast.slot
        if (slot not in range(4) or status['state'] != 'connected' or temperature is None
                or temperature >= self.minimum):
            return False
        reactor = self.source.reactor
        now = reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        stats = self.printer.lookup_object('print_stats').get_status(now)
        xyz = move['gcode_position']
        dock = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1),
                                          None)
        if dock is None:
            return False
        path = dock.get_status(now)
        if (stats['state'] != 'printing' or set(head['homed_axes']) != set('xyz')
                or not move['absolute_coordinates'] or abs(xyz[0] - path['retry_x']) > .1
                or abs(xyz[1] - path['retry_y']) > .1
                or any(abs(float(head['position'][i]) - xyz[i]) > .1 for i in (0, 1))):
            return False
        nozzle = self.printer.lookup_object('extruder').get_heater()

        def safe_to_move_with_sensor(expected):
            return (not fast.stop_wait() and not self.failed and not self.printer.is_shutdown()
                    and not nozzle.target_temp and not self.heater.target_temp
                    and not self.heater.last_pwm_value
                    and self.source.get_status(reactor.monotonic())['state'] == expected)

        if not safe_to_move_with_sensor('connected'):
            return False
        gcode = self.source.gcode
        gcode.run_script_from_command(
            '\n'.join(['G1 X%g F%d' % step for step in rack_exit_steps(path)] + ['M400']))
        if not safe_to_move_with_sensor('connected'):
            return False
        gcode.run_script_from_command('_TOOL_RETRY_PARK_XY_T%d SERVICE=1 RECOVERY=1' % (slot + 1))
        if not self.redock_parked_tool(fast, lambda: safe_to_move_with_sensor('disconnected')):
            return False
        reactor.pause(reactor.monotonic() + 1.)
        return True

    def redock_parked_tool(self, fast, can_move):
        if not can_move():
            return False
        reactor = self.source.reactor
        if self.dock_retries == 0:
            reactor.pause(reactor.monotonic() + 1.)
        elif self.dock_retries == 1:
            if not self.home_before_redock(fast):
                return False
        else:
            return False
        if not can_move():
            return False
        self.dock_retries += 1
        gcode = self.source.gcode
        gcode.respond_info('Toolhead redock attempt %d/2' % self.dock_retries)
        gcode.run_script_from_command('_TOOL_RETRY_DOCK_XY_T%d SERVICE=1 RECOVERY=1' % (fast.slot + 1))
        self.source.begin_link_check()
        return True

    def home_before_redock(self, fast):
        now = self.source.reactor.monotonic()
        cfg = self.printer.lookup_object('configfile').get_status(now)['settings']
        dock = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (fast.slot + 1))
        clearance_x = dock.get_status(now)['retry_exit'][2]
        head = self.printer.lookup_object('toolhead')
        mover = self.printer.lookup_object('gcode_move')
        nozzle = self.printer.lookup_object('extruder').get_heater()
        pos = head.get_status(now)
        move = mover.get_status(now)
        x_axis = cfg.get('stepper_x', {})
        x_home = x_axis.get('position_endstop', float('inf'))
        if (cfg.get('printer', {}).get('kinematics') != 'cartesian'
                or cfg.get('homing_override', {}).get('axes') != 'z'
                or x_axis.get('homing_positive_dir', False)
                or x_home > pos['axis_minimum'][0] + .25 * (pos['axis_maximum'][0] - pos['axis_minimum'][0])
                or set(pos['homed_axes']) != set('xyz') or not move['absolute_coordinates']
                or not pos['axis_minimum'][0] <= pos['position'][0] <= clearance_x
                or any(abs(pos['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))
                or any(heater.target_temp or heater.last_pwm_value for heater in (nozzle, self.heater))):
            self.log_dock_block(fast, 'second redock: XY homing prerequisites not met')
            return False
        try:
            fast.dock_recovery.home_xy()
        except self.source.gcode.error:
            if self.printer.is_shutdown():
                raise
            self.log_dock_block(fast, 'second redock: XY homing failed')
            return False
        now = self.source.reactor.monotonic()
        homed = head.get_status(now)
        current = mover.get_status(now)
        y_home = cfg.get('stepper_y', {}).get('position_endstop', float('inf'))
        if (set(homed['homed_axes']) != set('xyz') or not current['absolute_coordinates']
                or abs(homed['position'][0] - x_home) > .1
                or abs(homed['position'][1] - y_home) > .1
                or any(abs(homed['position'][i] - current['gcode_position'][i]) > .1 for i in (0, 1))
                # XY homing can change the inverse mesh transform, even when
                # the Z motor has not moved. Clearance is physical.
                or abs(homed['position'][2] - pos['position'][2]) > .1):
            logging.info('Second redock home check: expected XY=(%.3f, %.3f); '
                         'machine XYZ=%s -> %s; G-code XYZ=%s -> %s',
                         x_home, y_home, pos['position'][:3], homed['position'][:3],
                         move['gcode_position'][:3], current['gcode_position'][:3])
            self.log_dock_block(fast, 'second redock: XY home or Z clearance not confirmed')
            return False
        return True

    def begin_nozzle_dock_recovery(self, now, slicer_target):
        self.nozzle_dock_recovery = None
        if self.dock_stage != 'preheat' or self.dock_open_until is not None or self.valid_samples < 9:
            return
        if self.source.get_status(now)['state'] != 'connected':
            return
        fast = self.printer.lookup_object('fast_cancel', None)
        _, state, filename, blocked = self.context(now)
        if (blocked or state != 'printing' or not filename or not fast
                or fast.slot not in range(4)):
            return
        nozzle = self.printer.lookup_object('extruder').get_heater()
        temp, target = nozzle.get_temp(now)
        if not math.isfinite(temp) or target <= 0. or temp < target - 60.:
            return
        self.nozzle_dock_recovery = {
            'start': now, 'target': target, 'low': temp, 'peak': None,
            'last_gain': now, 'below_range': False,
            'slicer_target': slicer_target, 'slot': fast.slot, 'file': filename,
        }

    def nozzle_dock_heating_ok(self, now, temp, target, lower):
        window = getattr(self, 'nozzle_dock_recovery', None)
        if window is None:
            return None
        if (self.failed or self.dock_open_until is not None or self.valid_samples < 9
                or not math.isfinite(temp) or temp <= 0.):
            self.nozzle_dock_recovery = None
            return None
        tool, print_state, filename, blocked = self.context(now)
        fast = self.printer.lookup_object('fast_cancel', None)
        if (blocked or print_state != 'printing' or filename != window['file']
                or not fast or fast.slot != window['slot']
                or fast.phase not in ('docking', 'priming', 'docked')
                or (fast.phase == 'docked' and tool != window['slot'])
                or self.source.get_status(now)['state'] != 'connected'):
            self.nozzle_dock_recovery = None
            return None
        if target != window['target']:
            # The dock macro lowers the temporary nozzle setpoint to the
            # slicer target during prime. Keep the original recovery clock.
            if not math.isclose(target, window['slicer_target'], abs_tol=.01):
                self.nozzle_dock_recovery = None
                return None
            window['target'] = target
        elapsed = now - window['start']
        recovery_timeout = 100.
        if temp >= lower:
            if window['below_range']:
                logging.info('Nozzle dock recovery reached %.1f/%.1fC (lower %.1fC) after %.1fs',
                             temp, target, lower, elapsed)
                self.nozzle_dock_recovery = None
            elif elapsed >= recovery_timeout:
                self.nozzle_dock_recovery = None
            return None
        if not window['below_range']:
            logging.info('Nozzle dock recovery started at %.1f/%.1fC (lower %.1fC)', temp, target, lower)
        window['below_range'] = True
        # Track the trough during the cooling transition, then require
        # new gains above the recovery peak so oscillation cannot reset the timer.
        first_gain_timeout = 80.
        minimum_gain = 1.
        if elapsed < first_gain_timeout and temp < window['low']:
            window['low'] = temp
            window['peak'] = None
        if window['peak'] is None:
            if temp >= window['low'] + minimum_gain:
                window['peak'] = temp
                window['last_gain'] = now
        elif temp >= window['peak'] + minimum_gain:
            window['peak'] = temp
            window['last_gain'] = now
        stalled = (elapsed >= first_gain_timeout if window['peak'] is None
                   else now - window['last_gain'] >= 10.)
        fault = temp < target - 80. or (elapsed >= recovery_timeout) or stalled
        if fault:
            self.nozzle_dock_recovery = None
            logging.warning('Nozzle dock recovery failed at %.1f/%.1fC after %.1fs; trough %.1fC',
                            temp, target, elapsed, window['low'])
            return False
        return True

    def dock_heat(self, gcmd):
        self.dock_exit = None
        target = gcmd.get_float('TEMP', minval=0., maxval=self.maximum)
        if self.failed:
            raise self.printer.command_error('Toolhead heater safety stop is active')
        fast = self.printer.lookup_object('fast_cancel', None)
        self.dock_recovery_travel = (
            (gcmd.get_int('RECOVERY_TRAVEL', 0) or self.drop_hold.phase == 'preprime_retry')
            and self.recovery_travel_active(fast))
        self.dock_stage = 'preheat' if fast and fast.phase == 'docking' and (
            self.dock_recovery_travel or self.context(self.source.reactor.monotonic())[1] == 'printing') else None
        self.dock_open_until = None
        self.prime_incomplete = False
        self.dock_restored_nozzle = 0.
        self.dock_target = target
        self.dock_deadline = self.source.reactor.monotonic() + 5.
        self.dock_pending = bool(target)
        self.begin_nozzle_dock_recovery(self.source.reactor.monotonic(), target)

    prime_waiting = False

    def wait_for_prime(self, gcmd, target=None):
        fast = self.printer.lookup_object('fast_cancel', None)
        recovery = getattr(fast, 'dock_recovery', None)
        if recovery is None:
            return self.wait_prime_temperature(gcmd, target, fast)
        # Long preheat waits can still commit an executed recovery checkpoint.
        self.prime_waiting = True
        try:
            return recovery.run_guarded(lambda: self.wait_prime_temperature(gcmd, target, fast),
                                        'Toolhead pre-prime heat wait', keep_checkpoint=True)
        finally:
            self.prime_waiting = False
            if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_cut':
                self.drop_hold.stop('verification failed')

    def wait_prime_temperature(self, gcmd, target, fast_cancel):
        if target is None:
            target = gcmd.get_float('TARGET', above=30., maxval=self.maximum)
        nozzle_minimum = gcmd.get_float('NOZZLE_MIN', 0., minval=0.)
        threshold = target - self.source.prime_temperature_margin
        reactor = self.source.reactor
        now = reactor.monotonic()
        deadline = now + self.source.prime_timeout
        connected = False
        samples = deque(maxlen=160)
        while True:
            if self.failed or self.printer.is_shutdown():
                raise gcmd.error('Toolhead heater safety stop before prime')
            if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_cut':
                return self.drop_hold.finish_preprime(gcmd, reactor.monotonic())
            if (getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry'
                    and (self.dock_open_until is not None or now >= deadline)):
                raise gcmd.error('Contact not restored. Inspect tool and heater contacts.')
            if fast_cancel and fast_cancel.stop_wait():
                # FAST_CANCEL_PRIME will skip extrusion and run the safe dock exit.
                self.dock_stage = None
                return
            if getattr(self, 'dock_open_until', None) is not None:
                samples.clear()
                if not self.recover_dock(gcmd, fast_cancel, target, after_prime=False):
                    return
                now = reactor.monotonic()
                deadline = now + self.source.prime_timeout
                connected = False
                continue
            sensor = self.source.get_status(now)
            state = sensor['state']
            if (state in ('short_circuit', 'invalid', 'stale')
                    or (connected and state == 'disconnected')):
                self.heater.set_temp(0.)
                raise gcmd.error('Toolhead sensor unavailable before prime: ' + state)
            if state == 'connected' and self.valid_samples >= 9:
                connected = True
                nozzle = getattr(self, 'dock_restored_nozzle', 0.)
                nozzle_ready = (not nozzle
                                or self.printer.lookup_object('extruder').get_heater().get_temp(now)[0] >= nozzle - 5.)
                if nozzle_ready and nozzle_minimum:
                    nozzle_ready = self.printer.lookup_object('extruder').get_heater().get_temp(now)[0] >= nozzle_minimum
                if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry':
                    n = self.nozzle_heater
                    nozzle_ready = (nozzle_ready and n.can_extrude and n.target_temp > 0
                                    and abs(n.get_temp(now)[0] - n.target_temp) <= 5.
                                    and abs(sensor['temperature'] - target) <= self.source.prime_temperature_margin)
                if self.heater.target_temp == target and sensor['temperature'] >= threshold and nozzle_ready:
                    if getattr(self, 'dock_stage', None) == 'preheat':
                        self.dock_stage = 'prime'
                        self.dock_slicer_target = target
                    return
            if (state == 'connected' and self.valid_samples >= 9 and fast_cancel
                    and self.dock_stage == 'preheat' and not self.dock_pending
                    and self.heater.target_temp == target and fast_cancel.slot in range(4)):
                temp = sensor['temperature']
                pwm = self.heater.last_pwm_value
                if stalled_preheat(samples, now, temp, target, pwm):
                    slot = fast_cancel.slot
                    reason = 'T%d ' % (slot + 1) + HEAT_STALL
                    self.heater.set_temp(0.)
                    self.printer.lookup_object('extruder').get_heater().set_temp(0.)
                    logging.error('%s (%.1f/%.1f C, PWM %.3f, %.1fs, range %.1f..%.1f C)',
                                  reason, temp, target, pwm, now - samples[0][0],
                                  min(x[1] for x in samples), max(x[1] for x in samples))
                    if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry':
                        raise gcmd.error(reason)
                    self.pause_at_dock(gcmd, fast_cancel, reason)
                    return
            else:
                samples.clear()
            if not self.dock_pending and self.heater.target_temp != target:
                self.heater.set_temp(0.)
                raise gcmd.error('Toolhead heating target changed before prime')
            if now >= deadline:
                if getattr(self, 'dock_stage', None) == 'preheat' and fast_cancel:
                    if self.dock_retries < 2 and self.wait_dock_link(fast_cancel, 'connected'):
                        logging.info('Toolhead preheat timed out; attempting redock %d/2',
                                     self.dock_retries + 1)
                        if not self.recover_dock(gcmd, fast_cancel, target, after_prime=False):
                            return
                        now = reactor.monotonic()
                        deadline = now + self.source.prime_timeout
                        samples.clear()
                        connected = False
                        continue
                    self.pause_at_dock(gcmd, fast_cancel, 'Toolhead preheat timed out; print paused')
                    return
                self.dock_stage = None
                self.heater.set_temp(0.)
                raise gcmd.error('Toolhead did not reach %.1f C before prime' % threshold)
            now = reactor.pause(min(now + .1, deadline))

    def wait_dock_link(self, fast, expected, deadline=None, during_cleanup=False):
        reactor = self.source.reactor
        now = reactor.monotonic()
        while deadline is None or now <= deadline:
            if (self.failed or self.printer.is_shutdown()
                    or ((fast.requested or fast.cleaning) and not (during_cleanup and fast.cleaning))):
                return False
            status = self.source.get_status(now)
            state, temp = status['state'], status['temperature']
            if state == expected and (state == 'disconnected' or (
                    temp is not None and self.minimum <= temp <= self.maximum and self.valid_samples >= 9)):
                return True
            if state in ('short_circuit', 'invalid', 'stale') or deadline is None or now >= deadline:
                return False
            now = reactor.pause(min(now + .1, deadline))
        return False

    def park_recovery_tool(self, gcmd, fast, after_prime, at_exit=False, allow_disconnected=False):
        slot = fast.slot
        if slot not in range(4):
            return False
        dock = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1), None)
        if dock is None:
            return False
        reactor = self.source.reactor
        now = reactor.monotonic()
        route = dock.get_status(now)
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        xyz = move['gcode_position']
        exit_x, release_x, clear_x = route['retry_exit']
        allowed_x = (clear_x,) if at_exit else (
            (route['retry_x'], exit_x, exit_x + 2.5) if after_prime else (route['retry_x'],))
        if (set(head['homed_axes']) != set('xyz') or not move['absolute_coordinates']
                or not any(abs(xyz[0] - x) <= .1 for x in allowed_x)
                or abs(xyz[1] - route['retry_y']) > .1
                or any(abs(head['position'][i] - xyz[i]) > .1 for i in (0, 1))):
            return False
        self.park_off(gcmd)  # Explicitly verify queued auxiliary PWM is off.
        nozzle = self.printer.lookup_object('extruder').get_heater()
        deadline = reactor.monotonic() + 3.
        while nozzle.last_pwm_value and reactor.monotonic() < deadline and not fast.requested:
            reactor.pause(reactor.monotonic() + .05)
        if nozzle.last_pwm_value or nozzle.target_temp:
            return False
        reactor.pause(reactor.monotonic() + nozzle.get_pwm_delay() + .05)
        run = self.source.gcode.run_script_from_command
        retreat = () if at_exit else tuple('G1 X%g F%d' % step for step in rack_exit_steps(route))
        for command in retreat:
            if not (self.wait_dock_link(fast, 'connected')
                    or (allow_disconnected and not after_prime and not at_exit
                        and self.wait_dock_link(fast, 'disconnected'))):
                return False
            run(command + '\nM400')
        if not (self.wait_dock_link(fast, 'connected')
                or (allow_disconnected and not after_prime and not at_exit
                    and self.wait_dock_link(fast, 'disconnected'))):
            return False
        run('_TOOL_RETRY_PARK_XY_T%d SERVICE=1 RECOVERY=1' % (slot + 1))
        self.source.begin_link_check()
        return self.wait_dock_link(fast, 'disconnected', reactor.monotonic() + 2.)

    def park_attached_hold(self, gcmd, fast, allow_rack=True):
        slot = fast.slot
        during_cleanup = fast.cleaning
        if slot not in range(4) or not self.wait_dock_link(fast, 'connected', during_cleanup=during_cleanup):
            return False
        now = self.source.reactor.monotonic()
        head = self.printer.lookup_object('toolhead').get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        routes = [self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (i + 1), None)
                  for i in range(4)]
        park = self.printer.lookup_object('gcode_macro _TOOL_RETRY_PARK_XY_T%d' % (slot + 1), None)
        if (park is None or not all(routes) or set(head['homed_axes']) != set('xyz')
                or not move['absolute_coordinates']
                or any(abs(head['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))):
            return False
        routes = [entry.get_status(now) for entry in routes]
        x, y = head['position'][:2]
        if x > min(route['retry_exit'][2] for route in routes) + .1:
            if not allow_rack or during_cleanup:
                return False
            route = routes[slot]
            if abs(y - route['retry_y']) > .1:
                return False
            if abs(x - route['retry_exit'][2]) <= .1:
                return self.park_recovery_tool(gcmd, fast, after_prime=False, at_exit=True)
            return self.park_recovery_tool(gcmd, fast, after_prime=True)
        self.park_off(gcmd)
        nozzle = self.printer.lookup_object('extruder').get_heater()
        reactor = self.source.reactor
        deadline = reactor.monotonic() + 3.
        while (nozzle.last_pwm_value and reactor.monotonic() < deadline
               and (not fast.requested or during_cleanup)):
            reactor.pause(reactor.monotonic() + .05)
        if nozzle.target_temp or nozzle.last_pwm_value:
            return False
        reactor.pause(reactor.monotonic() + nozzle.get_pwm_delay() + .05)
        if not self.wait_dock_link(fast, 'connected', during_cleanup=during_cleanup):
            return False
        run = self.source.gcode.run_script_from_command
        if during_cleanup:
            lift = min(5., head['axis_maximum'][2] - head['position'][2])
            if lift > .0001:
                run('G91\nG1 Z%.4f F3000\nG90\nM400' % lift)
            if not self.wait_dock_link(fast, 'connected', during_cleanup=True):
                return False
        run('_TOOL_RETRY_PARK_XY_T%d SERVICE=1 RECOVERY=1' % (slot + 1))
        self.source.begin_link_check()
        return self.wait_dock_link(fast, 'disconnected', reactor.monotonic() + 2.,
                                   during_cleanup=during_cleanup)

    def pause_park(self, gcmd):
        fast = self.printer.lookup_object('fast_cancel')
        if not self.printer.lookup_object('pause_resume').is_paused or fast.requested or fast.cleaning:
            raise gcmd.error('The printer must be paused before parking.')
        slot = gcmd.get_int('TOOL', minval=0, maxval=3)
        self.pause_slot = slot
        try:
            self.source.gcode.run_script_from_command('PARK_TOOL_%d' % slot)
        except self.source.gcode.error:
            # The following pause-return macro checks the actual pose and heater state.
            logging.exception('Pause parking failed; checking the return path')
        finally:
            self.pause_slot = None

    def fault_return(self, gcmd):
        fast = self.printer.lookup_object('fast_cancel')
        if not self.printer.lookup_object('pause_resume').is_paused or fast.requested or fast.cleaning:
            raise gcmd.error('The printer must be paused before returning from a tool fault.')
        self.heater.set_temp(0.)
        self.printer.lookup_object('extruder').get_heater().set_temp(0.)
        slot = gcmd.get_int('TOOL', fast.slot, minval=-1, maxval=3)
        if not self.fault_wait_position(fast, fault_slot=slot):
            self.show_tool_fault(slot, 'Could not verify the route to the wait position.')

    def fault_wait_position(self, fast, return_x=0., lower_bed=False, parked=False, fault_slot=None):
        if self.failed or self.printer.is_shutdown() or (fast.requested and not lower_bed):
            return False
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        now = self.source.reactor.monotonic()
        head = toolhead.get_status(now)
        move = self.printer.lookup_object('gcode_move').get_status(now)
        x, y, z = head['position'][:3]
        low, high = head['axis_minimum'], head['axis_maximum']
        if (self.failed or self.printer.is_shutdown()
                or set(head['homed_axes']) != set('xyz')
                or not low[0] <= return_x <= high[0]
                or not low[2] <= z <= high[2]
                or any(abs(head['position'][i] - move['gcode_position'][i]) > .1 for i in (0, 1))):
            self.log_dock_block(fast, 'return: homing, coordinates or limits not verified')
            return False

        routes = {}
        park_routes = []
        for slot in range(4):
            dock = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1), None)
            if dock is not None:
                routes[slot] = dock.get_status(now)
            park = self.printer.lookup_object('gcode_macro _TOOL_RETRY_PARK_XY_T%d' % (slot + 1), None)
            if park is not None:
                exit_path = park.get_status(now).get('park_exit')
                if exit_path:
                    park_routes.append(exit_path)
        if not routes:
            self.log_dock_block(fast, 'return: verified rack exit missing')
            return False
        fault_route = routes.get(fast.slot if fault_slot is None else fault_slot)
        return_y = fault_route['retry_y'] if not lower_bed and fault_route is not None else 125.
        if not low[1] <= return_y <= high[1]:
            self.log_dock_block(fast, 'return: wait Y coordinate is outside axis limits')
            return False
        clearance_x = min(route['retry_exit'][2] for route in routes.values())
        exit_moves = []
        if x > clearance_x + .1:
            paths = [rack_exit_steps(route) for route in routes.values() if abs(y - route['retry_y']) <= .1
                     and any(abs(x - p) <= .1 for p in (route['retry_x'], *route['retry_exit']))]
            paths.extend(tuple(path[2:]) for path in park_routes
                         if abs(y - path[1][0]) <= .1
                         and any(abs(x - path[i][0]) <= .1 for i in (0, 2, 3)))
            if len(paths) != 1:
                self.log_dock_block(fast, 'return: outside a verified rack exit')
                return False
            exit_steps = [step for step in paths[0] if step[0] < x - .1]
            if any(not low[0] <= point <= high[0] for point, _ in exit_steps):
                return False
            exit_moves = ['G1 X%g F%d' % step for step in exit_steps]

        nozzle = self.printer.lookup_object('extruder').get_heater()
        if nozzle.target_temp or self.heater.target_temp:
            self.log_dock_block(fast, 'return: heater target is still on')
            return False
        if not parked and fast.phase != 'empty':
            self.log_dock_block(fast, 'parking unconfirmed; returning via verified path')

        run = self.source.gcode.run_script_from_command
        commands = ['G90', *exit_moves]
        room = max(0., high[2] - z)
        lift = min(room, 5.) if lower_bed else 0.
        if lift:
            commands.append('G91\nG1 Z%.4f F600\nG90' % lift)
        travel = 'G1 X%g Y%g F30000' % (return_x, return_y)
        commands.append(travel)
        lower = min(room, 100.) - lift if lower_bed else 0.
        if lower > 0.0001:
            commands.append('G91\nG1 Z%.4f F1800\nG90' % lower)
        settings = self.printer.lookup_object('configfile').get_status(now)['settings']
        travel_accel = min(10000., settings['printer']['max_accel'])
        for command in commands:
            if self.failed or self.printer.is_shutdown() or (fast.requested and not lower_bed):
                return False
            if command == travel:
                toolhead.wait_moves()
                if toolhead.get_status(self.source.reactor.monotonic())['position'][0] > clearance_x + .1:
                    self.log_dock_block(fast, 'return: rack clearance was not reached')
                    return False
                run('M204 S%g' % travel_accel)
                try:
                    run(command + '\nM400')
                finally:
                    if not self.printer.is_shutdown():
                        run('M204 S%g' % head['max_accel'])
            else:
                run(command + '\nM400')
        final_x, final_y = toolhead.get_status(self.source.reactor.monotonic())['position'][:2]
        return abs(final_x - return_x) <= .1 and abs(final_y - return_y) <= .1

    def log_dock_block(self, fast, reason):
        try:
            now = self.source.reactor.monotonic()
            status = self.source.get_status(now)
            head = self.printer.lookup_object('toolhead').get_status(now)
            nozzle = self.printer.lookup_object('extruder').get_heater()
            logging.info('Toolhead recovery blocked: %s; T%d phase=%s retries=%d '
                         'sensor=%s temp=%s valid_samples=%d axes=%s position=%s '
                         'nozzle_target=%s nozzle_pwm=%s aux_target=%s aux_pwm=%s',
                         reason, fast.slot + 1, fast.phase, self.dock_retries,
                         status['state'], status['temperature'], self.valid_samples,
                         head['homed_axes'], head['position'][:3], nozzle.target_temp,
                         nozzle.last_pwm_value, self.heater.target_temp, self.heater.last_pwm_value)
        except Exception:
            # A diagnostic failure must never prevent the safe hold.
            logging.exception('Unable to collect toolhead recovery diagnostics')

    def pause_at_dock(self, gcmd, fast, reason, at_exit=False, after_prime=False):
        self.dock_stage = None
        self.dock_pending = False
        self.heater.set_temp(0.)
        self.printer.lookup_object('extruder').get_heater().set_temp(0.)
        parked = returned = False
        try:
            if self.wait_dock_link(fast, 'connected'):
                parked = self.park_recovery_tool(gcmd, fast, after_prime=after_prime, at_exit=at_exit)
            elif fast.phase == 'empty' and self.wait_dock_link(fast, 'disconnected'):
                # A completed park already established an empty carriage.
                parked = True
            if not parked:
                self.log_dock_block(fast, 'pause: parking unconfirmed; verifying exit for return')
        except self.source.gcode.error as exc:
            reason += ': ' + str(exc)
        try:
            returned = self.fault_wait_position(fast, parked=parked)
        except self.source.gcode.error as exc:
            reason += ': ' + str(exc)
        if not self.printer.is_shutdown() and not fast.requested:
            replay = not after_prime and not at_exit and not self.prime_incomplete
            self.hold_dock(gcmd, fast, reason, replay=replay, returned=returned)

    def recover_dock(self, gcmd, fast, target, after_prime):
        try:
            return self.try_recover_dock(gcmd, fast, target, after_prime)
        except self.source.gcode.error as exc:
            if self.printer.is_shutdown():
                raise
            self.heater.set_temp(0.)
            self.printer.lookup_object('extruder').get_heater().set_temp(0.)
            returned = False
            try:
                returned = self.fault_wait_position(fast)
            except self.source.gcode.error:
                logging.exception('Toolhead could not move to the wait position')
            self.hold_dock(gcmd, fast, 'Toolhead recovery paused: ' + str(exc),
                           replay=not after_prime and not self.prime_incomplete, returned=returned)
            return False

    def restore_redock_heat(self, fast, nozzle, nozzle_target, auxiliary_target):
        slot, phase = fast.slot, fast.phase
        off_sequence = self.heat_off_sequence
        reactor = self.source.reactor
        heaters = (nozzle, self.heater)
        expected = (nozzle_target, auxiliary_target)
        observed = tuple(heater.target_temp for heater in heaters)
        for attempt in range(3):
            if ((fast.slot, fast.phase) != (slot, phase)
                    or self.heat_off_sequence != off_sequence
                    or self.dock_open_until is not None
                    or not self.wait_dock_link(fast, 'connected')
                    or tuple(heater.target_temp for heater in heaters) != observed
                    or any(actual not in (0., target) for actual, target in zip(observed, expected))):
                return False
            # Parking revoked authorization; a stable link validates this slot again.
            self.dock_checked_slot = slot
            for heater, target in zip(heaters, expected):
                if heater.target_temp != target:
                    heater.set_temp(target)
            observed = tuple(heater.target_temp for heater in heaters)
            if observed == expected:
                return True
            if attempt < 2:
                logging.info('Toolhead T%d redock heat restore retry %d/2: targets %s, expected %s',
                             slot + 1, attempt + 1, observed, expected)
                reactor.pause(reactor.monotonic() + .2)
        return False

    def try_recover_dock(self, gcmd, fast, target, after_prime):
        reactor = self.source.reactor
        nozzle = self.printer.lookup_object('extruder').get_heater()
        nozzle_target = nozzle.target_temp
        nozzle.set_temp(0.)
        reconnect_until = self.dock_open_until
        self.dock_stage = None  # The deliberate disconnection while parking is expected.
        self.dock_open_until = None
        connected = self.wait_dock_link(fast, 'connected', reconnect_until)
        while True:
            if self.dock_retries >= 2 and not connected:
                returned = self.fault_wait_position(fast)
                message = 'Toolhead connection did not return; print paused'
                if returned:
                    message += ' at the tool wait position'
                self.hold_dock(gcmd, fast, message,
                               replay=not after_prime and not self.prime_incomplete,
                               returned=returned)
                return False
            if connected:
                parked = self.park_recovery_tool(gcmd, fast, after_prime)
            elif (not after_prime and not self.prime_incomplete
                  and self.wait_dock_link(fast, 'disconnected')):
                parked = self.park_recovery_tool(gcmd, fast, False, allow_disconnected=True)
            else:
                self.log_dock_block(fast, 'neither stable attachment nor verified pre-prime detachment')
                returned = self.fault_wait_position(fast)
                self.hold_dock(gcmd, fast, 'Toolhead connection did not return; print paused',
                               replay=not after_prime and not self.prime_incomplete,
                               returned=returned)
                return False
            if not parked:
                self.log_dock_block(fast, 'parking pose, heater output or park-exit sensor check failed')
                break
            if self.dock_retries >= 2 or self.prime_incomplete:
                returned = self.fault_wait_position(fast, parked=True)
                message = 'Toolhead parked; print paused after a docking or prime fault'
                self.hold_dock(gcmd, fast, message,
                               replay=not after_prime and not self.prime_incomplete,
                               returned=returned)
                return False
            if not self.redock_parked_tool(fast, lambda: self.wait_dock_link(fast, 'disconnected')):
                self.log_dock_block(fast, 'parked, but the redock was blocked')
                break
            connected = self.wait_dock_link(fast, 'connected', reactor.monotonic() + 5.)
            if connected:
                self.dock_stage = 'preheat'
                self.dock_restored_nozzle = nozzle_target
                if not self.restore_redock_heat(fast, nozzle, nozzle_target, target):
                    self.pause_at_dock(gcmd, fast, 'Toolhead heating target changed before prime',
                                       after_prime=after_prime)
                    return False
                if not after_prime and target > 0.:
                    self.begin_nozzle_dock_recovery(reactor.monotonic(), target)
                return True
            if after_prime:
                break
        if fast.requested or self.printer.is_shutdown():
            fast.dock_abort = True
            return False
        returned = self.fault_wait_position(fast)
        self.hold_dock(gcmd, fast, 'Toolhead position or connection uncertain; print paused',
                       replay=not after_prime and not self.prime_incomplete, returned=returned)
        return False

    def prime_complete(self, gcmd):
        if self.dock_stage != 'prime':
            return
        fast = self.printer.lookup_object('fast_cancel')
        toolhead = self.printer.lookup_object('toolhead')
        if (not fast.requested and not fast.dock_abort and self.dock_open_until is None
                and self.wait_dock_link(fast, 'connected')):
            self.dock_stage = 'exit'
            if getattr(getattr(self, 'drop_hold', None), 'phase', None) in ('manual_dock', 'preprime_retry'):
                self.drop_hold.prime_verified = not self.prime_incomplete
            return
        if getattr(getattr(self, 'drop_hold', None), 'phase', None) in ('manual_dock', 'preprime_retry'):
            raise gcmd.error('Contact lost during prime')
        toolhead.wait_moves()
        while not fast.requested and self.dock_open_until is not None:
            if not self.recover_dock(gcmd, fast, self.dock_slicer_target, after_prime=True):
                return
            self.wait_for_prime(gcmd, self.dock_slicer_target)
            if fast.dock_abort or fast.requested or self.printer.is_shutdown():
                break
            exit_x = gcmd.get_float('EXIT_X')
            now = self.source.reactor.monotonic()
            dock = self.printer.lookup_object('gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (fast.slot + 1), None)
            route = dock.get_status(now) if dock is not None else {}
            feed = dict(rack_exit_steps(route)).get(exit_x, 3000) if route else 3000
            self.source.gcode.run_script_from_command('G1 X%g F%d\nM400' % (exit_x, feed))
        if fast.requested or fast.dock_abort or self.printer.is_shutdown():
            self.dock_stage = None
            return
        # Finish sensor settling while the tool is still at the station.
        deadline = self.source.reactor.monotonic() + 1.
        if (not self.wait_dock_link(fast, 'connected', deadline)
                or self.dock_open_until is not None):
            if not fast.requested and not self.printer.is_shutdown():
                self.pause_at_dock(gcmd, fast, 'Toolhead connection not stable before leaving dock; print paused',
                                   after_prime=True)
            return
        self.dock_stage = 'exit'

    def recovery_travel_active(self, fast):
        journal = self.printer.lookup_object('lugo_recovery', None)
        return (getattr(getattr(fast, 'dock_recovery', None), 'recovering', False)
                or getattr(journal, 'recovery_stage', None) == 'docking')

    def verify_dock_exit(self, gcmd):
        head = self.printer.lookup_object('toolhead')
        fast = self.printer.lookup_object('fast_cancel')
        now = self.source.reactor.monotonic()
        _, state, job, blocked = self.context(now)
        if getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry':
            head.wait_moves()
            if (self.failed or fast.requested or fast.cleaning or self.printer.is_shutdown()
                    or not 0 <= self.source.reactor.monotonic()-self.source.last <= .35):
                raise gcmd.error('Toolhead connection failed at dock exit; print paused')
        if (gcmd.get_int('RECOVERY_RETURN', 0)
                or getattr(getattr(self, 'drop_hold', None), 'phase', None) == 'preprime_retry'):
            self.dock_recovery_travel = False
            # Recovery moved at clearance and must validate the connector before Z descent.
            if (fast.dock_abort or self.dock_stage != 'exit' or self.dock_open_until is not None
                    or not self.wait_dock_link(fast, 'connected')):
                self.heater.set_temp(0.)
                self.nozzle_heater.set_temp(0.)
                raise gcmd.error('Toolhead connection failed at dock exit; print paused')
            self.dock_stage = None
            return
        if gcmd.get_int('RECOVERY_TRAVEL', 0):
            if (self.recovery_travel_active(fast) and self.dock_stage == 'exit' and self.dock_open_until is None
                    and not fast.dock_abort and self.wait_dock_link(fast, 'connected')):
                return
        if (self.dock_stage == 'exit' and state == 'printing' and not blocked
                and fast.slot in range(4) and self.dock_open_until is None
                and self.wait_dock_link(fast, 'connected')):
            record = {'slot': fast.slot, 'job': job, 'time': None,
                      'targets': (self.nozzle_heater.target_temp, self.heater.target_temp)}
            self.dock_exit = record

            def exit_time(print_time):
                if self.dock_exit is record:
                    record['time'] = print_time

            # This callback gives a scheduled MCU time, not physical completion.
            head.register_lookahead_callback(exit_time)
            return

        # Keep the synchronous guard for an already-faulted exit or manual macro use.
        head.wait_moves()
        flagged = self.dock_stage == 'exit' and self.dock_open_until is not None
        self.dock_stage = None
        self.dock_exit = None
        if fast.requested or self.printer.is_shutdown():
            return
        if flagged or not self.wait_dock_link(fast, 'connected'):
            self.pause_at_dock(gcmd, fast, 'Toolhead connection failed at dock exit; print paused', at_exit=True)

    def watch_dock_exit(self, now):
        record = self.dock_exit
        if record is None:
            return False
        fast = self.printer.lookup_object('fast_cancel')
        _, state, job, blocked = self.context(now)
        if blocked or state != 'printing' or job != record['job'] or fast.slot != record['slot']:
            self.dock_exit = self.dock_stage = None
            return False
        if self.dock_open_until is None:
            print_time = record['time']
            mcu = self.heater.mcu_pwm.get_mcu()
            if print_time is None or mcu.estimated_print_time(now) < print_time:
                return False
            if self.wait_dock_link(fast, 'connected'):
                self.dock_exit = self.dock_stage = None
                return False
        self.dock_exit = self.dock_stage = None
        self.original_set_temp(0.)
        self.nozzle_heater.set_temp(0.)
        # Stop admission of new SD lines while the existing pause handler acquires
        # the G-code mutex. Already scheduled MCU moves are allowed to drain.
        fast.sd.must_pause_work = True
        self.queue_print_fault(record['slot'], job, 'Toolhead connection failed at dock exit; print paused',
                               record['targets'], dock_exit=True)
        return True

    def skip_interrupted_prime_line(self, command):
        if (self.dock_stage == 'prime' and self.dock_open_until is not None
                and command[0] not in ('FAST_CANCEL_PRIME', 'TOOLHEAD_PRIME_COMPLETE')):
            self.prime_incomplete = True
            return True
        return False

    def park_off(self, gcmd):
        self.dock_checked_slot = None
        self.nozzle_dock_recovery = None
        if self.dock_exit is not None:
            # A following toolchange may be parsed before its preceding exit ran.
            self.printer.lookup_object('toolhead').wait_moves()
            self.watch_dock_exit(self.source.reactor.monotonic())
        if self.pending_print_fault is not None and self.pending_print_fault[-1]:
            fast = self.printer.lookup_object('fast_cancel')
            if not fast.cleaning and not fast.requested:
                self.fault_pause(gcmd)
                return
        self.manual_parked = True
        self.dock_pending = False
        self.parking_output_wait = True
        try:
            self.wait_aux_output_off()
        finally:
            self.parking_output_wait = False
        # This explicit normal-parking command is the only early guard release.
        self.last_active = None

    def wait_aux_output_off(self):
        # Preserve the normal fault guard until queued PWM is physically off.
        reactor = self.source.reactor
        mcu = self.heater.mcu_pwm.get_mcu()
        now = reactor.monotonic()
        self.heater.set_temp(0.)
        print_time = mcu.estimated_print_time(now)
        # Park requires a real zero command even below the PID update deadband.
        with self.heater.lock:
            deadband = self.heater.min_pwm_change
            try:
                self.heater.min_pwm_change = 0.
                self.heater.set_pwm(print_time, 0.)
            finally:
                self.heater.min_pwm_change = deadband
        off_time = print_time + self.heater.get_pwm_delay() + .05
        deadline = now + self.heater.get_pwm_delay() + 1.
        while mcu.estimated_print_time(reactor.monotonic()) < off_time:
            if self.printer.is_shutdown() or reactor.monotonic() >= deadline:
                self.fault('Auxiliary heater output-off could not be confirmed')
                raise self.printer.command_error('Toolhead heater output-off could not be confirmed')
            reactor.pause(reactor.monotonic() + .025)
        if self.failed or self.printer.is_shutdown():
            raise self.printer.command_error('Toolhead heater safety stop during parking')
        if self.heater.target_temp or self.heater.last_pwm_value:
            self.fault('Auxiliary heater output-off could not be confirmed')
            raise self.printer.command_error('Toolhead heater output-off could not be confirmed')

    def fault(self, reason):
        if self.failed:
            return
        self.failed = True
        self.manual_detach = None
        if self.heater is not None:
            self.heater.set_temp(0.)
        # MCU shutdown cancels queued PWM as well as the current output.
        self.printer.invoke_shutdown('Toolhead heater safety stop: ' + reason)

    def context(self, now):
        tool = self.printer.lookup_object('gcode_macro TOOL_STATE', None)
        stats = self.printer.lookup_object('print_stats', None)
        cancel = self.printer.lookup_object('fast_cancel', None)
        tool_id = tool.get_status(now).get('active_tool', -1) if tool else -1
        state = stats.get_status(now) if stats else {}
        blocked = (self.printer.is_shutdown() or
                   bool(cancel and (cancel.requested or cancel.cleaning)))
        return tool_id, state.get('state', 'standby'), state.get('filename', ''), blocked

    def stop_aux_output(self, now):
        self.heat_start = None
        self.heat_off_sequence += 1
        self.heat_watch.reset()
        self.original_set_temp(0.)
        # Queue zero using current MCU time rather than an old ADC sample time.
        print_time = self.heater.mcu_pwm.get_mcu().estimated_print_time(now)
        self.heater.set_pwm(print_time, 0.)

    def detached(self, now, target=None):
        # Called on the FIRST raw open-circuit sample, before presence debounce.
        if target is None:
            target = self.heater.target_temp
        tool, state, filename, blocked = self.context(now)
        staged = ((state == 'printing' or getattr(self, 'dock_recovery_travel', False))
                  and not blocked and self.dock_stage is not None)
        if staged and self.dock_open_until is None:
            self.dock_open_until = now + 5.
        self.dock_pending = False
        self.require_open = True
        self.manual_targets = None
        powered = target > 0 or self.heater.last_pwm_value
        was_exiting = self.dock_exit is not None
        self.stop_aux_output(now)
        if was_exiting:
            self.watch_dock_exit(now)
        if not was_exiting and state == 'printing' and not blocked and not staged and self.dock_exit is None:
            fast = self.printer.lookup_object('fast_cancel', None)
            if (fast and fast.phase == 'docked' and
                    (powered or self.nozzle_heater.target_temp or self.nozzle_heater.last_pwm_value)):
                return self.drop_hold.contact_open(now, (tool, state, filename, blocked), target)
        if target > 0:
            self.source.gcode.respond_info('Toolhead detached: auxiliary heater off')
            if state == 'printing' and not staged:
                self.queue_print_fault(tool, filename, 'Toolhead sensor disconnected',
                                       (self.nozzle_heater.target_temp, target))

    def queue_print_fault(self, tool, filename, reason, targets=None, dock_exit=False):
        pending = self.pending_print_fault
        if pending is None or dock_exit:
            self.pending_print_fault = (tool, filename, reason, targets, dock_exit)
        if pending is None:
            self.source.reactor.register_callback(self.pause_fault_callback)

    def pause_fault_callback(self, _eventtime):
        if not self.printer.is_shutdown():
            self.source.gcode.run_script('TOOLHEAD_FAULT_PAUSE')

    def fault_pause(self, gcmd):
        pending, self.pending_print_fault = self.pending_print_fault, None
        if pending is None:
            return
        now = self.source.reactor.monotonic()
        fast = self.printer.lookup_object('fast_cancel')
        tool, state, filename, blocked = self.context(now)
        slot, job, reason, targets, dock_exit = pending
        active_state = state == 'printing' or (dock_exit and state == 'paused')
        if not active_state or blocked or job != filename:
            return
        head = self.printer.lookup_object('toolhead')
        head.wait_moves()
        if dock_exit and state == 'paused' and not fast.sd.is_active():
            # The SD loop may have already honored must_pause_work. Keep native
            # pause/resume ownership of that same file when BASE_PAUSE saves it.
            pause = self.printer.lookup_object('pause_resume')
            pause.sd_paused = pause.pause_command_sent = True
        if (targets is not None and slot == tool == fast.slot and fast.phase == 'docked'
                and not fast.sd.is_cmd_from_sd()):
            self.hold_dock(gcmd, fast, reason, print_fault=(slot, targets))
            return
        if (slot == tool == fast.slot and fast.phase == 'docked'
                and set(head.get_status(now)['homed_axes']) == set('xyz')
                and self.wait_dock_link(fast, 'connected')):
            try:
                self.source.gcode.run_script_from_command('PAUSE\nM400')
                self.fault_wait_position(fast)
                self.show_tool_fault(slot, reason)
                return
            except self.source.gcode.error as exc:
                reason += ': ' + str(exc)
        if not self.printer.is_shutdown():
            self.hold_dock(gcmd, fast, reason)

    def watch_print_temperature(self, now):
        tool, state, filename, blocked = self.context(now)
        fast = self.printer.lookup_object('fast_cancel', None)
        temperatures = self.printer.lookup_object('lugo_tool_temperature', None)
        target = self.heater.target_temp
        nozzle = self.nozzle_heater.target_temp
        key = None
        status = self.source.get_status(now)
        if (state == 'printing' and not blocked and target > 0 and nozzle > 0
                and fast and getattr(fast, 'phase', None) == 'docked' and fast.slot == tool
                and not self.dock_stage and status['state'] == 'connected'
                and self.valid_samples >= 9
                and not (temperatures and (temperatures.changing or temperatures.start_tool is not None))):
            key = (filename, tool, target, nozzle)
        previous = self.print_heat_key
        if key != previous or key is None:
            cooling = getattr(self, 'print_cooling', None)
            previous_since = getattr(self, 'print_heat_fault_since', None)
            self.print_cooling = None
            self.print_heat_fault_since = None
            # A lower setpoint does not instantly cool the same mounted tool.
            # Never grant this transition to a different job or tool.
            if (key and previous and previous[:2] == key[:2]
                    and previous[2] == previous[3] and target == nozzle < previous[2]
                    and target + 15. <= status['temperature']):
                if cooling is not None:
                    # A second edit must not restart the progress deadline.
                    self.print_cooling = cooling
                    self.print_heat_fault_since = previous_since
                elif previous_since is None and status['temperature'] < previous[2] + 15.:
                    self.print_cooling = (status['temperature'], now)
            self.print_heat_key = key
            self.print_heat_ready = False
        if key is None:
            return
        temp = status['temperature']
        if temp >= target:
            # The first ready check runs after the ADC callback. Count only
            # its latest matching, at-temperature sample as a starting peak.
            band = self.print_band
            if (not self.print_heat_ready and band.key and band.recent
                    and band.key[:4] == (tool, filename, target, nozzle)
                    and band.recent[-1][1] >= target):
                band.qualified_since = band.recent[-1][0]
            self.print_heat_ready = True
        dropped = self.print_heat_ready and temp <= target - 15.
        overheated = temp >= target + 15.
        # Only measured progress with commanded output off can renew the
        # existing 2 s overtemperature check. A rise, heating, or reaching
        # the new band ends this one-way transition.
        if self.print_cooling is not None:
            anchor, start = self.print_cooling
            powered = self.heater.last_pwm_value > 0.
            if not overheated or (powered and now - start >= .5) or temp > anchor + .5:
                self.print_cooling = None
            elif (not powered and self.print_heat_fault_since is not None
                  and now - self.print_heat_fault_since < 2.
                  and temp <= anchor - .5):
                self.print_cooling = (temp, start)
                self.print_heat_fault_since = now
        if not (dropped or overheated):
            self.print_heat_fault_since = None
        elif self.print_heat_fault_since is None:
            self.print_heat_fault_since = now
        elif now - self.print_heat_fault_since >= 2.:
            self.heater.set_temp(0.)
            self.queue_print_fault(tool, filename,
                                   'Toolhead overheating' if overheated else 'Toolhead temperature dropped')

    manual_inspection = None
    manual_window = None

    def manual_idle(self, now, context):
        # Require explicit idle evidence. context() defaults to standby when
        # print_stats is missing, which is not enough for this exception.
        obj = self.printer.lookup_object
        stats = obj('print_stats', None)
        sd = obj('virtual_sdcard', None)
        pause = obj('pause_resume', None)
        tools = obj('gcode_macro TOOL_STATE', None)
        fast = obj('fast_cancel', None)
        temps = obj('lugo_tool_temperature', None)
        return (self.source.sync_manual_preheat and self.manual_removal_allowed(context)
                and stats and stats.get_status(now).get('state') == context[1]
                and self.context(now) == context and not self.failed
                and sd and not sd.is_active() and sd.current_file is None
                and pause and not pause.is_paused and not getattr(pause, 'pause_command_sent', False)
                and fast and fast.phase in ('normal', 'idle', 'empty', 'docked')
                and tools and not tools.get_status(now).get('changing', 0)
                and not (temps and (temps.depth or temps.changing or temps.start_tool is not None))
                and not self.drop_hold.locked() and not self.dock_exit
                and not self.pending_print_fault and not self.preheat_dock_unchecked()
                and not getattr(self, 'dock_recovery_travel', False))

    def start_manual_check(self, now, stamp, target, context):
        self.manual_detach = (now + .5, target, context)
        self.manual_window = None
        if target <= 0 or not self.manual_idle(now, context):
            return
        # Only a return to a known, recent pre-event reading qualifies.
        previous = [row for row in self.trace.rows if row[6] and 0 < stamp-row[0] <= .35]
        if not previous:
            return
        _, _, temp, state, _, _, _ = previous[-1]
        if state == 'connected' and temp is not None and self.minimum <= temp <= self.maximum:
            self.manual_window = (temp, stamp, None, 0)

    def manual_sample(self, now, stamp, temp, latest):
        if self.manual_window is None:
            return
        ref, last, first, count = self.manual_window
        if (not self.manual_idle(now, self.manual_detach[2])
                or self.heater.target_temp or self.heater.last_pwm_value
                or not math.isfinite(temp) or not self.minimum <= temp <= self.maximum
                or abs(temp-ref) > 4. or not 0 < stamp-last <= .25):
            self.manual_window = None
        elif latest:
            self.manual_window = (ref, stamp, now if first is None else first, count+1)

    def finish_manual_check(self, now):
        deadline, _, context = self.manual_detach
        window = self.manual_window
        self.manual_window = None
        reason = 'Toolhead low temperature without confirmed detachment'
        if window is None:
            return self.fault(reason)
        ref, stamp, first, count = window
        src = self.source
        if (not self.manual_idle(now, context) or count < 3 or now-first < .18
                or now-deadline > .2 or src.get_status(now)['state'] != 'connected'
                or not 0 <= now-src.last <= .2
                or not 0 <= self.heater.mcu_pwm.get_mcu().estimated_print_time(now)-stamp <= .25
                or self.heater.target_temp or self.heater.last_pwm_value):
            return self.fault(reason)
        # No automatic reheat. Keep both heaters off until stable removal.
        try:
            self.drop_hold.cut()
            if any(h.target_temp or h.last_pwm_value for h in (self.nozzle_heater,self.heater)):
                return self.fault(reason)
            self.manual_inspection = []
            self.manual_detach = None
            self.manual_targets = None
            self.valid_samples = 0
            self.manual_open = None
            self.manual_recent = deque([(stamp, ref)], maxlen=24)
            nozzle = self.nozzle_heater
            sd = self.printer.lookup_object('virtual_sdcard')
            def protect(obj, key):
                original = getattr(obj, key)
                def guarded(*args, **kwargs):
                    if key != 'do_resume' and (args[0] if args else kwargs.get('degrees', kwargs.get('target_temp'))) == 0:
                        return original(*args, **kwargs)
                    raise self.printer.command_error('Inspect tool contacts and remove tool before heating or printing')
                self.manual_inspection.append((obj,key,original,guarded))
                setattr(obj,key,guarded)
            protect(nozzle,'set_temp')
            protect(nozzle,'alter_target')
            protect(sd,'do_resume')
            logging.warning('Manual preheat cancelled: unconfirmed tool removal, heaters commanded off')
            src.gcode.respond_info('Manual preheat off. Inspect tool contacts after cooling. Remove tool fully before reheating.')
        except Exception:
            logging.exception('Cannot secure manual preheat inspection')
            self.fault(reason)

    def inspect_manual_sample(self, now, stamp, state, temperature):
        self.valid_samples = 0
        if state == 'disconnected' and temperature is None:
            if self.manual_open is None or not 0 < stamp-self.manual_open[1] <= .25:
                self.manual_open = (now, stamp, 1)
            else:
                first, _, count = self.manual_open
                self.manual_open = (first, stamp, count+1)
            return
        self.manual_open = None
        if (state != 'connected' or temperature is None
                or not self.minimum <= temperature <= self.maximum):
            return self.fault('Toolhead sensor %s during detachment check' % state)
        if any(0 <= stamp-t <= 1. and abs(temperature-v) >= 20.
               for t,v in self.manual_recent):
            return self.fault('Repeated temperature transient during manual inspection')
        self.manual_recent.append((stamp,temperature))

    def inspect_manual_off(self, now):
        if (self.dock_pending or self.drop_hold.locked()
                or self.context(now)[1] in ('printing','paused')
                or any(h.target_temp or h.last_pwm_value for h in (self.nozzle_heater,self.heater))):
            return self.fault('Unexpected activity during manual tool inspection')
        if (self.manual_open is not None and self.manual_open[2] >= 3
                and now-self.manual_open[0] >= .18
                and 0 <= self.heater.mcu_pwm.get_mcu().estimated_print_time(now)-self.manual_open[1] <= .25
                and self.source.get_status(now)['state'] == 'disconnected'
                and 0 <= now-self.source.last <= .2 and not self.failed):
            if any(getattr(obj,key) is not guard for obj,key,_,guard in self.manual_inspection):
                return self.fault('Manual tool inspection guard changed')
            for obj,key,original,_ in self.manual_inspection:
                setattr(obj,key,original)
            self.manual_inspection = None
            self.manual_targets = None
            self.source.gcode.respond_info('Tool removed. Recheck contacts and request preheat again.')

    def manual_removal_allowed(self, context):
        diagnostics = self.printer.lookup_object('lugo_diagnostics', None)
        return (context[1] in ('standby', 'complete', 'cancelled')
                and not context[3] and not self.dock_pending and self.dock_stage is None
                and not (diagnostics and diagnostics.active)
                and self.manual_controls is not None
                and (self.nozzle_heater.control, self.heater.control) == self.manual_controls)

    def inspect_intermediate(self, read_time, temperature):
        if self.manual_detach is not None:
            self.manual_sample(self.source.reactor.monotonic(), read_time, temperature, False)
            return
        if self.manual_inspection is not None:
            return self.inspect_manual_sample(self.source.reactor.monotonic(), read_time,
                                              'connected', temperature)
        # Safety only: never run the PID or advance presence debounce for a burst.
        if self.heater is not None and not self.failed and self.manual_detach is None:
            self.trace.add(read_time, getattr(self.source,'raw',None), temperature,
                           'connected', self.heater, False)
            hold = self.drop_hold
            if hold.phase == 'preprime':
                hold.preprime_edge(False)
            if hold.active and hold.contact:
                hold.contact_returned = True
            if (hold.active and hold.phase == 'observing' and hold.stable is not None
                    and abs(temperature - hold.peak) > 4.):
                return hold.stop('intermittent intermediate temperature')
            self.check_heat_response(self.source.reactor.monotonic(), read_time, temperature)

    def print_drop_warning(self, now, stamp, temp):
        band = self.print_band
        if self.heater.target_temp <= 0. or self.drop_hold.active:
            band.reset()
            return
        fast = self.printer.lookup_object('fast_cancel', None)
        if not fast or getattr(fast, 'phase', None) != 'docked':
            band.reset()
            return
        tool, state, name, blocked = self.context(now)
        sd = getattr(fast, 'sd', None)
        job = getattr(sd, 'current_file', None)
        nozzle = getattr(self, 'nozzle_heater', None)
        if (blocked or state != 'printing' or not name or job is None
                or getattr(fast, 'slot', None) != tool or type(tool) != int or tool not in range(4)
                or self.dock_pending or self.dock_stage is not None or self.dock_exit
                or not nozzle or nozzle.target_temp <= 0. or getattr(sd, 'must_pause_work', False)):
            band.reset()
            return
        key = (tool, name, self.heater.target_temp, nozzle.target_temp, self.heat_off_sequence)
        return band.observe(key, job, stamp, temp)

    def check_heat_response(self, now, read_time, temperature):
        warning = self.print_drop_warning(now, read_time, temperature)
        band = self.print_band
        rebound = None
        if band.first_drop is not None and read_time - band.first_drop < 5.:
            tool, filename, target, nozzle, _ = band.key
            # Only a previously heated, unchanged print may use this exception.
            if band.first_drop == read_time:
                band.rebound_allowed = self.print_heat_ready
            if (self.print_heat_key != (filename, tool, target, nozzle)
                    or not self.print_heat_ready or self.pending_print_fault
                    or self.valid_samples < 9 or self.failed or self.drop_hold.locked()
                    or getattr(self.printer.lookup_object('fast_cancel', None), 'critical', True)):
                band.rebound_allowed = False
        if (not warning and band.rebound_allowed
                and 0. < read_time - band.first_drop < 5.
                and self.source.get_status(now).get('state') == 'connected'):
            rebound = band.first_drop
        recovery = None
        if (not warning and band.key is not None and band.last == read_time
                and (band.first_drop is None or read_time - band.first_drop >= 5.
                     or band.rebound_allowed)
                and self.print_heat_ready and not self.pending_print_fault
                and self.valid_samples >= 9 and not self.failed and not self.drop_hold.locked()
                and not getattr(self.printer.lookup_object('fast_cancel', None), 'critical', True)
                and self.source.get_status(now).get('state') == 'connected'):
            tool, filename, target, nozzle, _ = band.key
            if self.print_heat_key == (filename, tool, target, nozzle):
                recovery = band.track_recovery(read_time, temperature, target)
            else:
                band.clear_recovery()
        else:
            band.clear_recovery()
        reason = self.heat_watch.observe(read_time, temperature, self.heater.target_temp,
                                         self.heater.last_pwm_value, self.heater.max_power,
                                         rebound=rebound, recovery=recovery)
        # The normal heater watch resets when target=0. Cover even a brief
        # off-target sample during travel, without feeding it into the PID.
        hold = self.drop_hold
        if hold.active and not hold.contact:
            hold.trend_sample(now,read_time,temperature)
        if (not reason and hold.active
                and hold.monitor.observe(read_time, temperature, hold.targets[1],
                                         0., self.heater.max_power)):
            self.valid_samples = 0
            self.stop_aux_output(now)
            hold.stop('second thermal transient during pause')
            return True
        if reason:
            warning = None
        if warning:
            reason = warning + ' temperature drop'
        if reason:
            context = self.context(now)
            target, pwm = self.heater.target_temp, self.heater.last_pwm_value
            self.valid_samples = 0
            self.stop_aux_output(now)
            if (warning or reason == 'rapid temperature drop' or (context[1] == 'printing'
                    and reason in ('temperature falling at high PWM (early)',
                                   'temperature falling at high PWM (20C)',
                                   'insufficient temperature gain at high PWM'))):
                nozzle = getattr(self, 'nozzle_heater', None)
                recovering = False
                try:
                    peak = max((r[2] for r in self.trace.rows if r[2] is not None
                                and read_time - r[0] <= 1.), default=temperature)
                    if warning:
                        event_peak = self.print_band.peak
                        self.print_band.reset()
                    nozzle_target = getattr(nozzle,'target_temp',None)
                    if reason == 'rapid temperature drop' and self.dock_stage == 'preheat':
                        try:
                            recovering = self.drop_hold.begin_preprime(now, context, temperature, target, pwm)
                        except Exception:
                            logging.exception('Cannot arm pre-prime pause')
                    else:
                        recovering = self.drop_hold.begin(now, context, target, event_peak if warning else peak, temperature)
                    if recovering:
                        self.drop_hold.reason = reason
                    self.trace.save(self, now, context, dict(
                        reason=reason, mcu_time=read_time, temp_C=temperature, target_C=target,
                        adc_ratio=getattr(self.source, 'raw', None), command_pwm=pwm,
                        peak_1s_C=peak, band_peak_C=event_peak if warning else None,
                        nozzle_target_C=nozzle_target,
                        nozzle_temp_C=getattr(nozzle,'last_temp',None)))
                except Exception:
                    logging.exception('Cannot save auxiliary trace')
                if recovering:
                    return True
            # A separating manual contact may traverse valid cold temperatures.
            # Stop first. Only a confirmed open within 0.5s counts as removal.
            if reason == 'rapid temperature drop' and self.manual_removal_allowed(context):
                self.start_manual_check(now, read_time, target, context)
                return True
            # Keep detailed band reason in the trace and use the localized fault key.
            if warning:
                reason = 'rapid temperature drop'
            self.fault('Auxiliary %s (%.1f/%.1f C, PWM %.3f)' %
                       (reason, temperature, target, pwm))
            return True
        return False

    def sample(self, read_time, state, temperature):
        if self.heater is None or self.failed:
            return
        now = self.source.reactor.monotonic()
        if hasattr(self, 'trace'):
            self.trace.add(read_time, getattr(self.source,'raw',None), temperature,
                           state, self.heater, True)
        active = self.heater.target_temp > 0 or self.heater.last_pwm_value > 0
        if active:
            self.last_active = now
        protected = active or (self.last_active is not None and now - self.last_active < 5.)
        # Never suppress a high-temperature reading, even with the heater off.
        if temperature is not None and temperature > self.maximum:
            self.valid_samples = 0
            self.fault('Temperature %.3f above maximum %.3f' % (temperature, self.maximum))
            return
        hold = getattr(self, 'drop_hold', None)
        if hold and hold.phase == 'preprime':
            hold.preprime_edge(state == 'disconnected' and temperature is None)
        if (hold and hold.active and state == 'disconnected' and temperature is None
                and hold.cold_open()):
            self.valid_samples = 0
            return
        if hold and hold.active and hold.contact:
            manual = hold.phase == 'manual_dock'
            if not manual:
                self.valid_samples = 0
            if manual and not hold.checked_contact and state == 'disconnected' and temperature is None and not hold.contact_returned:
                return
            if state == 'connected' and temperature is not None and math.isfinite(temperature):
                hold.contact_returned = True
        if (getattr(self, 'drop_hold', None) and self.drop_hold.active
                and (state != 'connected' or temperature is None or not math.isfinite(temperature)
                     or temperature < self.minimum)):
            self.drop_hold.stop('contact lost')
            return
        if self.manual_inspection is not None:
            return self.inspect_manual_sample(now, read_time, state, temperature)
        if self.manual_detach is not None:
            deadline, target, context = self.manual_detach
            if state == 'disconnected' and now < deadline and temperature is None:
                self.manual_detach = self.manual_window = None
                self.detached(now, target if self.context(now) == context else 0.)
            elif state != 'connected' or temperature is None:
                self.fault('Toolhead sensor %s during detachment check' % state)
            else:
                self.manual_sample(now, read_time, temperature, True)
                if now >= deadline:
                    self.finish_manual_check(now)
            return
        if state == 'disconnected':
            self.valid_samples = 0
            self.detached(now)
            return
        if (state != 'connected' or temperature is None
                or not math.isfinite(temperature) or temperature < self.minimum):
            self.valid_samples = 0
            if protected:
                context = self.context(now)
                if (state == 'connected' and temperature is not None
                        and math.isfinite(temperature) and self.manual_removal_allowed(context)):
                    # A separating contact can pass through a cold reading before
                    # it reaches the raw open-circuit range. No heat during that check.
                    target = self.heater.target_temp
                    self.stop_aux_output(now)
                    self.start_manual_check(now, read_time, target, context)
                    return
                self.fault('Sensor %s, temperature %s during heating/cooldown guard' % (state, temperature))
            # Idle detachment/contact transitions must not feed the heater PID.
            return
        if self.check_heat_response(now, read_time, temperature):
            return
        self.valid_samples = min(9, self.valid_samples + 1)
        self.pwm_sample_active = True
        try:
            self.callback(read_time, temperature)
        finally:
            self.pwm_sample_active = False
        if self.pwm_deadline_fault:
            self.fault("Timer too close")

    def ready(self):
        self.nozzle_heater = self.printer.lookup_object('extruder').get_heater()
        fast = self.printer.lookup_object('fast_cancel', None)
        if fast is not None:
            fast.toolhead_adapter = self
        self.manual_controls = (self.nozzle_heater.control, self.heater.control)
        self.start_time = self.source.reactor.monotonic()
        self.source.reactor.register_timer(self.watchdog, self.source.reactor.NOW)

    def sync_print_target(self, now):
        nozzle = self.printer.lookup_object('extruder', None)
        if nozzle is None:
            return
        target = nozzle.get_heater().target_temp
        tool, state, _, blocked = self.context(now)
        tools = self.printer.lookup_object('gcode_macro TOOL_STATE', None)
        temperatures = self.printer.lookup_object('lugo_tool_temperature', None)
        tool_status = tools.get_status(now) if tools else {}
        changing = bool(tool_status.get('changing', 0))
        changing = changing or bool(temperatures and (
            temperatures.depth or temperatures.changing or temperatures.start_tool is not None))
        if (target == self.heater.target_temp or blocked or changing or self.preheat_dock_unchecked()
                or tool_status.get('is_parked', 0)
                or state != 'printing' or tool not in (0, 1, 2, 3)
                or self.dock_pending
                or self.heater.target_temp <= 0 or self.valid_samples < 9
                or self.source.get_status(now)['state'] != 'connected'):
            return
        # Never raise an auxiliary limit or re-enable a manually disabled heater.
        if target > self.maximum:
            self.heater.set_temp(0.)
            self.source.gcode.respond_info('Auxiliary heater off: nozzle target exceeds toolhead maximum')
            return
        self.heater.set_temp(target)

    def sync_manual_targets(self, now):
        if self.manual_detach is not None or self.manual_inspection is not None:
            return
        nozzle, aux = self.nozzle_heater, self.heater
        # A disconnected sensor can bounce after an operator reset. A retained
        # nozzle setpoint alone must not arm the auxiliary heater on reconnect.
        if getattr(self, 'reset_nozzle_target', None) is not None:
            if nozzle.target_temp == self.reset_nozzle_target and not aux.target_temp:
                self.manual_targets = (nozzle.target_temp, 0., False)
                return
            self.reset_nozzle_target = None
        observed = (nozzle.target_temp, aux.target_temp)
        sensor_state = self.source.get_status(now)['state']
        connected = sensor_state == 'connected' and self.valid_samples >= 9
        _, state, _, blocked = self.context(now)
        tools = self.printer.lookup_object('gcode_macro TOOL_STATE', None)
        temperatures = self.printer.lookup_object('lugo_tool_temperature', None)
        diagnostics = self.printer.lookup_object('lugo_diagnostics', None)
        if sensor_state == 'disconnected':
            self.manual_parked = False
            self.require_open = False
        elif getattr(self, 'require_open', False):
            # Do not re-energize after a transient open or a bouncing contact.
            # Stable removal or a new manual command is required.
            before = self.manual_targets
            if not connected or blocked or (not aux.target_temp and
                    (before is None or before[0] == nozzle.target_temp)):
                self.manual_targets = (*observed, connected)
                return
            self.require_open = False
        previous = self.manual_targets
        self.manual_targets = (*observed, connected)
        if (blocked or self.manual_parked or self.dock_pending
                or self.preheat_dock_unchecked()
                or state not in ('standby', 'complete', 'cancelled')
                or (tools and tools.get_status(now).get('changing', 0))
                or (temperatures and (temperatures.depth or temperatures.start_tool is not None))
                or (diagnostics and diagnostics.active)
                or (nozzle.control, aux.control) != self.manual_controls):
            return
        if previous is None or not connected:
            return
        n, a = observed
        previous_n, previous_a, was_connected = previous
        if was_connected and a != previous_a and n == previous_n:
            target = a
        elif n != previous_n or not was_connected or a != previous_a:
            target = n
        else:
            return
        if target and not max(nozzle.min_temp, self.minimum) <= target <= min(nozzle.max_temp, self.maximum):
            if a:
                aux.set_temp(0.)
            if n and n != target:
                nozzle.set_temp(0.)
            self.source.gcode.respond_info('Heaters not linked: target outside shared temperature range')
        else:
            if n != target:
                nozzle.set_temp(target)
            if a != target:
                aux.set_temp(target)
        self.manual_targets = (nozzle.target_temp, aux.target_temp, True)

    def watchdog(self, eventtime):
        if self.manual_detach is not None:
            if eventtime >= self.manual_detach[0]:
                self.finish_manual_check(eventtime)
            elif self.manual_window and not self.manual_idle(eventtime, self.manual_detach[2]):
                self.manual_window = None
        if self.manual_inspection is not None:
            if self.source.get_status(eventtime)['state'] == 'stale':
                self.fault('No recent temperature samples')
            else:
                self.inspect_manual_off(eventtime)
            return eventtime + .1
        hold = getattr(self, 'drop_hold', None)
        if hold and hold.phase in ('preprime_cut', 'preprime') and not self.failed:
            if (not hold.outputs_off() or self.dock_pending
                    or (hold.phase == 'preprime_cut' and eventtime > hold.pre_deadline)):
                hold.stop('verification failed')
        if hold and hold.active and not self.failed:
            self.drop_hold.tick(eventtime)
        if not self.failed and not (hold and hold.locked()):
            self.watch_dock_exit(eventtime)
            self.sync_print_target(eventtime)
            self.watch_print_temperature(eventtime)
            if hold and getattr(self.source,'drop_recovery',False) and not self.failed:
                try:
                    hold.mild(eventtime)
                except Exception:
                    logging.exception('Early warning supervision failed')
                    hold.stop('early warning supervision failed')
            if self.source.sync_manual_preheat and not (hold and hold.locked()):
                self.sync_manual_targets(eventtime)
        if self.dock_pending and not self.failed:
            if (self.valid_samples >= 9 and
                    self.source.get_status(eventtime)['state'] == 'connected'):
                self.dock_pending = False
                self.heater.set_temp(self.dock_target)
            elif eventtime >= self.dock_deadline:
                self.dock_pending = False
                self.fault('Toolhead sensor not ready after docking')
        if (self.source.get_status(eventtime)['state'] == 'stale'
                and (self.source.last is not None or self.start_time is None
                     or eventtime - self.start_time > 3.)):
            self.fault('No recent temperature samples')
        return eventtime + .1
