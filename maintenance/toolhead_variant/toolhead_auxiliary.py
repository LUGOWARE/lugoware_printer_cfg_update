# Detachable thermistor with guarded heater adapter.
from math import isfinite

from . import thermistor
from .detachable_heater_sensor import DetachableHeaterSensor


class ToolheadAuxiliary:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.heater_adapter = None
        # Experimental. Logging is independent of automatic recovery.
        self.drop_recovery = config.getboolean('drop_recovery', False)
        self.drop_observe_seconds = config.getfloat('drop_observe_seconds', 10., minval=2., maxval=10.)
        if not isfinite(self.drop_observe_seconds):
            raise config.error('Invalid drop observation interval')
        self.sync_manual_preheat = config.getboolean('sync_manual_preheat', True)
        self.prime_temperature_margin = config.getfloat(
            'prime_temperature_margin', 5., minval=0., maxval=20.)
        self.prime_timeout = config.getfloat('prime_timeout', 60., above=0., maxval=180.)
        self.park_nozzle_preheat_offset = config.getfloat(
            'park_nozzle_preheat_offset', 0., minval=0., maxval=40.)
        if not all(map(isfinite, (self.prime_temperature_margin, self.prime_timeout,
                                 self.park_nozzle_preheat_offset))):
            raise config.error('Toolhead tuning values must be finite')
        self.printer.load_object(config, 'heaters').add_sensor_factory(
            'DetachableToolhead', lambda cfg: DetachableHeaterSensor(self, cfg))
        self.converter = thermistor.Thermistor(
            config.getfloat('pullup_resistor', 4700., above=0.), 0.)
        self.converter.setup_coefficients_beta(25., 100000., 3950.)
        self.adc = self.printer.lookup_object('pins').setup_pin(
            'adc', config.get('sensor_pin'))
        # Idle open circuit allowed; adapter enforces heater limits and shutdown.
        self.adc.setup_adc_sample(.1, sample_time=.001, sample_count=8)
        self.adc.setup_adc_callback(self._sample)
        self.state = 'unknown'
        self.candidate = None
        self.count = 0
        self.temperature = None
        self.raw = None
        self.last = None
        self.last_read_time = None
        self.samples_after = None
        self.gcode.register_command('QUERY_TOOLHEAD_TEMP', self.query)

    def _sample(self, samples):
        now = self.reactor.monotonic()
        print_time = self.adc.get_mcu().estimated_print_time(now)
        for index, (read_time, raw) in enumerate(samples):
            self._process_sample(now, print_time, read_time, raw, index == len(samples) - 1)

    def _process_sample(self, now, print_time, read_time, raw, latest):
        if ((self.last_read_time is not None and read_time <= self.last_read_time)
                or (self.samples_after is not None and read_time <= self.samples_after)
                or print_time - read_time > 2.):
            return
        self.last_read_time = read_time
        self.last = now
        self.raw = raw
        temperature = None
        if not isfinite(raw):
            state = 'invalid'
        elif raw >= .995:
            state = 'disconnected'
        elif raw <= .001:
            state = 'short_circuit'
        else:
            temperature = self.converter.calc_temp(raw)
            state = 'connected' if -20. <= temperature <= 350. else 'invalid'
        # Inspect intermediate samples for faults without scheduling PID
        # updates at historical timestamps or counting a burst as stable.
        if not latest:
            if self.heater_adapter is None:
                return
            if (state == 'connected' and
                    self.heater_adapter.minimum <= temperature <= self.heater_adapter.maximum):
                self.heater_adapter.inspect_intermediate(read_time, temperature)
                return
        if self.heater_adapter is not None:
            self.heater_adapter.sample(read_time, state, temperature)
        # Immediately invalidate a suspect measurement; debounce presence only.
        self.temperature = temperature if state == 'connected' else None
        self.count = self.count + 1 if state == self.candidate else 1
        self.candidate = state
        if self.count >= 3 and state != self.state:
            self.state = state
            self.gcode.respond_info(self._message())

    def get_status(self, eventtime):
        state = self.state
        if self.last is None or eventtime - self.last > 2.:
            state = 'stale'
        elif self.count < 3 or self.candidate != self.state:
            state = 'checking'
        return {'state': state, 'sensor_connected': state == 'connected',
                'temperature': self.temperature if state == 'connected' else None,
                'adc': self.raw, 'diagnostic_only': self.heater_adapter is None,
                'park_nozzle_preheat_offset': self.park_nozzle_preheat_offset}

    def begin_link_check(self):
        now = self.reactor.monotonic()
        self.samples_after = self.adc.get_mcu().estimated_print_time(now)
        # Require three consecutive acquisitions after the completed move.
        self.candidate = None
        self.count = 0
        self.temperature = None
        if self.heater_adapter is not None:
            self.heater_adapter.valid_samples = 0
            self.heater_adapter.heat_start = None

    def _message(self):
        status = self.get_status(self.reactor.monotonic())
        if status['state'] == 'connected':
            return '툴헤드 온도센서 연결: %.1f°C (센서 연결 감지)' % status['temperature']
        return {'disconnected': '툴헤드 미부착 / 온도센서 연결 끊김',
                'short_circuit': '툴헤드 온도센서 단락 의심',
                'invalid': '툴헤드 온도센서 측정 범위 이상',
                'checking': '툴헤드 온도센서 상태 확인 중',
                'stale': '툴헤드 온도센서 응답 대기'}.get(status['state'], '센서 확인 중')

    def query(self, gcmd):
        gcmd.respond_info(self._message())


def load_config(config):
    return ToolheadAuxiliary(config)
