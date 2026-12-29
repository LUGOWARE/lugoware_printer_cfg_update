"""Print-scoped four-tool temperature overrides. Manual-test extension."""
import csv
import json
import logging
import os
import subprocess
import sys
import tempfile
import math
import re


def metadata(path):
    """Read Orca config comments at either end; never execute file contents."""
    values = {}
    if path:
        with open(path, 'rb') as stream:
            head = stream.read(262144)
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 262144))
            text = (head + b'\n' + stream.read()).decode('utf-8', 'replace')
        for line in text.splitlines():
            match = re.match(r';\s*(filament_settings_id|lugo_tool_materials|filament_type|nozzle_temperature|nozzle_temperature_initial_layer)\s*=\s*(.*)$', line)
            if match:
                raw = match[2]
                delimiter = ',' if match[1].startswith('nozzle_temperature') else ';'
                values[match[1]] = next(csv.reader([raw], delimiter=delimiter, escapechar='\\'))
    return values


def used_tools(path, yield_scan=None):
    """Find executed tool selections, not the slicer's registered profile list."""
    if not path:
        return None
    used = set()
    command = re.compile(rb'^\s*(?:N\d+\s+)?(START_PRINT|CHANGE_TOOL|T[0-3])(?=\s|\*|$)', re.I)
    with open(path, 'rb') as stream:
        for count, line in enumerate(stream):
            code = line.split(b';', 1)[0]
            match = command.match(code)
            if match:
                name = match[1].upper()
                if name.startswith(b'T'):
                    used.add(int(name[1:]))
                else:
                    key = b'INITIAL_TOOL' if name == b'START_PRINT' else b'NEXT_TOOL'
                    param = re.search(rb'\b' + key + rb'\s*=\s*([0-3])(?=\s|\*|$)', code, re.I)
                    if param:
                        used.add(int(param[1]))
                    elif name == b'START_PRINT':
                        used.add(0)
            if yield_scan and count % 4096 == 4095:
                yield_scan()
    return sorted(used)


class ToolTemperature:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.original = {}
        self.gcode.register_command('SET_TOOL_FLOW', self.set_flow)
        self.depth = 0
        self.reset()
        self.printer.register_event_handler('klippy:ready', self.connect)
        self.printer.register_event_handler('klippy:shutdown', self.reset)
        self.gcode.register_command('LUGO_SET_TOOL_TEMP', self.set_temperature)
        self.printer.lookup_object('webhooks').register_endpoint(
            'lugo_tool_temperature/set', self.handle_set)
        self.printer.lookup_object('webhooks').register_endpoint(
            'lugo_tool_temperature/set_bed', self.handle_set_bed)

    def reset(self, *args):
        self._analysis_generation = getattr(self, '_analysis_generation', 0) + 1
        self.analysis_pending = False
        process = getattr(self, '_analysis_process', None)
        if process is not None and process.poll() is None:
            process.terminate()
        self._analysis_process = None
        self.active = False
        self.flow_rates = [100] * 4
        self.resuming = False
        self.materials = ['Unknown'] * 4
        self.base = [None] * 4
        self.overrides = [None] * 4
        self.used = None
        self.start_tool = None
        self.bed_base = None
        self.bed_override = None
        self.bed_ready = False
        if not hasattr(self, 'changing'):
            self.changing = 0

    def connect(self):
        for name in ('START_PRINT', 'CHANGE_TOOL', 'END_PRINT', 'CANCEL_PRINT', 'M104', 'M109', 'M140', 'M190', 'TEMPERATURE_WAIT'):
            handler = self.gcode.register_command(name, None)
            if handler is None:
                raise self.printer.config_error('Required command missing: ' + name)
            self.original[name] = handler
            self.gcode.register_command(name, lambda cmd, n=name: self.dispatch(n, cmd))

        # Keep Klipper's registered parsers, including custom PAUSE/RESUME.
        handlers = self.gcode.ready_gcode_handlers
        for name in ('PAUSE', 'BASE_PAUSE', 'RESUME', 'BASE_RESUME'):
            if name in handlers:
                self.original[name] = handlers[name]
                handlers[name] = lambda cmd, n=name: self.transition(n, cmd)

    def _factor(self, percent):
        # Klipper adjusts E's reference point for both absolute and relative E.
        move = self.printer.lookup_object('gcode_move', None)
        if move is not None and abs(move.extrude_factor - percent / 100.) > 1.e-9:
            move.cmd_M221(self.gcode.create_gcode_command(
                'M221', 'M221 S%s' % percent, {'S': str(percent)}))

    def set_flow(self, cmd):
        tool = cmd.get_int('TOOL', minval=0, maxval=3)
        rate = cmd.get_int('RATE', minval=1, maxval=200)
        now = self.printer.get_reactor().monotonic()
        stats = self.printer.lookup_object('print_stats').get_status(now)
        fast = self.printer.lookup_object('fast_cancel', None)
        if (not self.active or self.depth or self.resuming or self.printer.is_shutdown()
                or stats['state'] not in ('printing', 'paused')
                or (fast and (fast.requested or fast.cleaning or fast.critical
                              or fast.phase == 'dock_sensor_hold'))):
            raise cmd.error('Flow change unavailable. Check the print and tool state.')
        if stats['state'] == 'printing' and self.tool() == tool:
            self._factor(rate)
        self.flow_rates[tool] = rate

    def apply_flow(self):
        if not self.active or self.printer.is_shutdown():
            return
        fast = self.printer.lookup_object('fast_cancel', None)
        pause = self.printer.lookup_object('pause_resume', None)
        if (fast and (fast.requested or fast.cleaning or fast.dock_abort or fast.critical)
                or pause and pause.is_paused):
            return
        slot = self.tool()
        if slot in range(4):
            self._factor(self.flow_rates[slot])

    def transition(self, name, cmd):
        if not self.active:
            return self.original[name](cmd)
        if name == 'BASE_PAUSE':
            result = self.original[name](cmd)
            if self.printer.lookup_object('pause_resume').is_paused:
                self._factor(100)
            return result
        if name == 'BASE_RESUME':
            result = self.original[name](cmd)
            self.apply_flow()
            return result
        previous = self.resuming
        self.resuming = previous or name == 'RESUME'
        self.depth += 1
        try:
            return self.original[name](cmd)
        finally:
            self.depth -= 1
            self.resuming = previous

    def tool(self):
        state = self.printer.lookup_object('gcode_macro TOOL_STATE')
        return int(state.get_status(self.printer.get_reactor().monotonic())['active_tool'])

    def replaced(self, cmd, key, value):
        params = dict(cmd.get_command_parameters())
        params[key] = str(value)
        # Macro handlers use rawparams as well as parsed parameters.
        line = cmd.get_command() + ' ' + ' '.join('%s=%s' % item for item in params.items())
        return self.gcode.create_gcode_command(cmd.get_command(), line, params)

    def begin(self):
        self.reset()
        self.active = True
        sd = self.printer.lookup_object('virtual_sdcard', None)
        path = sd.file_path() if sd else None
        if not path:
            return
        prepared = self.printer.lookup_object('lugo_preanalysis', None)
        prepared = prepared.for_file(path) if prepared else None
        if prepared:
            result = prepared['tools']; data = result['metadata']
            self.used = sorted(set(result['used']) | set(self.used or []))
            for i, name in enumerate(data.get('filament_settings_id', data.get('lugo_tool_materials', data.get('filament_type', [])))[:4]):
                self.materials[i] = name or 'Unknown'
            for i, value in enumerate(data.get('nozzle_temperature', [])[:4]):
                temp = float(value)
                if self.base[i] is None and math.isfinite(temp) and temp > 0:
                    self.base[i] = temp
            return
        reactor = self.printer.get_reactor()
        generation = self._analysis_generation
        output = tempfile.TemporaryFile(mode='w+b')
        try:
            process = subprocess.Popen(
                [sys.executable, '-I', __file__, '--analyze', path],
                stdout=output, stderr=subprocess.DEVNULL, close_fds=True)
        except OSError:
            output.close()
            logging.exception('Tool temperature: cannot start background analysis')
            return
        self._analysis_process = process
        self.analysis_pending = True
        started = reactor.monotonic()
        def poll(eventtime):
            stale = generation != self._analysis_generation
            if (stale or eventtime - started > 180) and process.poll() is None:
                process.terminate()
            code = process.poll()
            if code is None:
                return eventtime + .25
            try:
                if code == 0 and not stale and self.active:
                    output.seek(0)
                    result = json.loads(output.read(1048576))
                    data = result['metadata']
                    self.used = sorted(set(result['used']) | set(self.used or []))
                    if self.start_tool is not None and self.start_tool not in self.used:
                        self.used.append(self.start_tool)
                    for i, name in enumerate(data.get('filament_settings_id', data.get('lugo_tool_materials', data.get('filament_type', [])))[:4]):
                        self.materials[i] = name or 'Unknown'
                    for i, value in enumerate(data.get('nozzle_temperature', [])[:4]):
                        temp = float(value)
                        # Live START_PRINT / CHANGE_TOOL / UI temperatures win.
                        if self.base[i] is None and math.isfinite(temp) and temp > 0:
                            self.base[i] = temp
                    logging.info('Tool temperature background analysis: %.3fs cache=%s file=%s',
                                 eventtime-started, result.get('cached', False), path)
                elif not stale:
                    logging.warning('Tool temperature analysis unavailable; using live tool commands')
            except (ValueError, KeyError, TypeError, csv.Error):
                logging.exception('Tool temperature: invalid analysis result')
            finally:
                output.close()
                if generation == self._analysis_generation:
                    self.analysis_pending = False
                    self._analysis_process = None
            return reactor.NEVER
        reactor.register_timer(poll, reactor.monotonic() + .25)

    def dispatch(self, name, cmd):
        if name == 'START_PRINT':
            self.begin()
            self._factor(100)
            initial = cmd.get_int('INITIAL_TOOL', minval=0, maxval=3) if 'INITIAL_TOOL' in cmd.get_command_parameters() else 0
            if self.used is not None and initial not in self.used:
                self.used.append(initial)
            if 'EXTRUDER_TEMP' in cmd.get_command_parameters():
                self.base[initial] = cmd.get_float('EXTRUDER_TEMP')
            self.start_tool = initial
            if 'BED_TEMP' in cmd.get_command_parameters():
                self.bed_base = cmd.get_float('BED_TEMP')
        if name in ('END_PRINT', 'CANCEL_PRINT'):
            if self.active and name == 'END_PRINT':
                self._factor(100)
            # Clear even if the existing end/park macro subsequently fails.
            self.reset()
        if name == 'CHANGE_TOOL' and self.active:
            tool = cmd.get_int('NEXT_TOOL', minval=0, maxval=3)
            if self.used is not None and tool not in self.used:
                self.used.append(tool)
            self.base[tool] = cmd.get_float('TEMP', minval=0)
            if self.overrides[tool] is not None:
                cmd = self.replaced(cmd, 'TEMP', self.overrides[tool])
        starting = self.start_tool is not None and not self.changing
        if name in ('M140', 'M190') and self.active and starting:
            if self.bed_base is None:
                self.bed_base = cmd.get_float('S', 0)
            if self.bed_override is not None and cmd.get_float('S', 0) > 0:
                cmd = self.replaced(cmd, 'S', self.bed_override)
        if name == 'TEMPERATURE_WAIT' and self.active and starting and cmd.get_command_parameters().get('SENSOR') in ('extruder', 'heater_bed'):
            return self.start_wait(cmd)
        if name in ('M104', 'M109') and self.active and (not self.depth or starting):
            tool = self.start_tool if starting else self.tool()
            # S0 always remains an off command. Toolchange heating boosts pass through.
            if 0 <= tool < 4 and cmd.get_float('S', 0) > 0:
                if not starting:
                    self.base[tool] = cmd.get_float('S')
                if self.overrides[tool] is not None:
                    cmd = self.replaced(cmd, 'S', self.overrides[tool])
        nested = name in ('START_PRINT', 'CHANGE_TOOL', 'END_PRINT', 'CANCEL_PRINT')
        self.depth += int(nested)
        if name == 'CHANGE_TOOL':
            self.changing += 1
        try:
            if name == 'CHANGE_TOOL' and self.active:
                self._factor(100)
            result = self.original[name](cmd)
            if name in ('START_PRINT', 'CHANGE_TOOL') and self.active:
                self.apply_flow()
            if name in ('M140', 'M190') and self.active:
                # set_temperature may yield while flushing moves. Do not expose
                # a ready flag until the original handler has set the target.
                self.bed_ready = True
            if name == 'CHANGE_TOOL' and self.active:
                fast = self.printer.lookup_object('fast_cancel', None)
                pause = self.printer.lookup_object('pause_resume', None)
                if ((fast and (fast.requested or fast.cleaning or fast.dock_abort or fast.critical))
                        or (pause and pause.is_paused) or self.printer.is_shutdown()):
                    return result
                # A UI request may arrive while TEMPERATURE_WAIT yields.
                tool = self.tool()
                if 0 <= tool < 4 and self.overrides[tool] is not None:
                    heater = self.printer.lookup_object('extruder').get_heater()
                    self.printer.lookup_object('heaters').set_temperature(heater, self.overrides[tool], False)
            return result
        except Exception:
            if name == 'CHANGE_TOOL' and self.active and not self.printer.is_shutdown():
                self.apply_flow()
            if name == 'START_PRINT':
                self.reset()
            raise
        finally:
            self.depth -= int(nested)
            if name == 'CHANGE_TOOL':
                self.changing -= 1
            if name == 'START_PRINT':
                self.start_tool = None

    def start_wait(self, cmd):
        # START_PRINT was rendered before UI edits; move its wait window too.
        minimum = cmd.get_float('MINIMUM', float('-inf'))
        maximum = cmd.get_float('MAXIMUM', float('inf'), above=minimum)
        if minimum == float('-inf') and maximum == float('inf'):
            raise cmd.error('TEMPERATURE_WAIT requires MINIMUM or MAXIMUM')
        if self.printer.get_start_args().get('debugoutput') is not None:
            return
        sensor = cmd.get_command_parameters().get('SENSOR', 'extruder')
        heater = (self.printer.lookup_object('heater_bed').heater if sensor == 'heater_bed'
                  else self.printer.lookup_object('extruder').get_heater())
        reactor = self.printer.get_reactor()
        eventtime = reactor.monotonic()
        while self.active and not self.printer.is_shutdown():
            shift = self.wait_shift(sensor)
            temperature, target = heater.get_temp(eventtime)
            if minimum + shift <= temperature <= maximum + shift:
                return
            self.printer.lookup_object('toolhead').get_last_move_time()
            eventtime = reactor.pause(eventtime + 1.)

    def wait_shift(self, sensor):
        if self.start_tool is None or self.changing:
            return 0
        if sensor == 'heater_bed':
            baseline, override = self.bed_base, self.bed_override
        elif sensor == 'extruder':
            baseline, override = self.base[self.start_tool], self.overrides[self.start_tool]
        else:
            return 0
        return override - baseline if override is not None and baseline is not None else 0

    def handle_set_bed(self, request):
        if not self.active or not self.bed_ready:
            raise request.error('Bed temperature is not initialized for this print')
        value = request.get_float('temperature')
        heater = self.printer.lookup_object('heater_bed').heater
        if self.printer.is_shutdown():
            raise request.error('Printer is shutdown')
        if not math.isfinite(value) or (value != 0 and not max(1, heater.min_temp) <= value <= heater.max_temp):
            raise request.error('Invalid bed temperature')
        # Direct heater API does not acquire the running macro's G-code mutex.
        self.printer.lookup_object('heaters').set_temperature(heater, value, False)
        if self.active:
            self.bed_override = value
        request.send({'temperature': value})

    def handle_set(self, request):
        # Dedicated webhook is not queued behind the gcode mutex held by START_PRINT.
        tool = request.get_int('tool')
        value = request.get_float('temperature')
        if not 0 <= tool < 4 or not math.isfinite(value):
            raise request.error('Invalid tool or temperature')
        if self.printer.is_shutdown():
            raise request.error('Printer is shutdown')
        cmd = self.gcode.create_gcode_command('LUGO_SET_TOOL_TEMP', '',
                                              {'TOOL': str(tool), 'TEMP': str(value)})
        self.set_temperature(cmd)
        request.send({'tool': tool, 'temperature': value})

    def set_temperature(self, cmd):
        if self.resuming:
            raise cmd.error('Wait for resume to finish before changing temperature.')
        if not self.active:
            raise cmd.error('No active print temperature session')
        tool = cmd.get_int('TOOL', minval=0, maxval=3)
        if self.used is not None and tool not in self.used:
            raise cmd.error('This tool is not used in the current print')
        heater = self.printer.lookup_object('extruder').get_heater()
        # Existing LUGOWARE docking adds up to 40 C.
        maximum = heater.max_temp - 40
        value = cmd.get_float('TEMP', minval=max(1, heater.min_temp), maxval=maximum)
        if not math.isfinite(value):
            raise cmd.error('Invalid temperature')
        self.overrides[tool] = value
        starting = self.start_tool == tool and not self.changing
        if starting or (self.tool() == tool and not self.depth):
            self.printer.lookup_object('heaters').set_temperature(heater, value, False)
        cmd.respond_info('T%d print temperature: %.1f C' % (tool + 1, value))

    def get_status(self, eventtime):
        stats = self.printer.lookup_object('print_stats', None)
        if self.active and stats and stats.get_status(eventtime)['state'] in ('complete', 'cancelled', 'error'):
            self.reset()
        used = [None if self.used is None else i in self.used for i in range(4)]
        return {'flow_rates': list(self.flow_rates), 'analysis_pending': self.analysis_pending, 'active': self.active, 'used': used, 'live_api': True, 'live_bed_api': True,
                'bed_ready': self.active and self.bed_ready,
                'materials': [name if used[i] is not False else '' for i, name in enumerate(self.materials)],
                'base': list(self.base), 'overrides': list(self.overrides),
                'temperatures': [(o if o is not None else b) if used[i] is not False else None
                                 for i, (o, b) in enumerate(zip(self.overrides, self.base))]}


def load_config(config):
    return ToolTemperature(config)

def analyze_file(path, cache_dir=None):
    """Worker-only file I/O; cache invalidates when file identity or content stamp changes."""
    from pathlib import Path
    import hashlib
    path = Path(path).resolve()
    def signature():
        st = path.stat()
        return [str(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]
    stamp = signature()
    folder = Path(cache_dir) if cache_dir else Path.home()/'.cache/lugoware-tool-analysis'
    key = hashlib.sha256(str(path).encode()).hexdigest()
    cached = folder/(key+'.json')
    try:
        result = json.loads(cached.read_text())
        if result.get('signature') == stamp and result.get('version') == 1:
            result['cached'] = True
            return result
    except (OSError, ValueError):
        pass
    result = {'version':1, 'signature':stamp, 'metadata':metadata(path),
              'used':used_tools(path), 'cached':False}
    if signature() != stamp:
        raise ValueError('Print file changed during analysis')
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=str(folder), prefix=key+'.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as stream:
                json.dump(result, stream)
            os.replace(name, cached)
        finally:
            if os.path.exists(name):
                os.unlink(name)
    except OSError:
        pass  # Cache storage is optional, never block printing on it.
    return result


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--analyze':
        raise SystemExit('Expected --analyze PATH')
    if hasattr(os, "nice"):
        os.nice(10)
    print(json.dumps(analyze_file(sys.argv[2])))
