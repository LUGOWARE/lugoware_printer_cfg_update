"""Capture the original MCU samples, including those in a coalesced USB read."""
from collections import deque
import json
import logging
import math
import os
from pathlib import Path
import time
import threading


class DropTrace:
    def __init__(self, directory=None):
        self.rows = deque(maxlen=128)  # 10 Hz today. Bounded even on corrupt time.
        self.directory = directory
        self.writer = None
        self.lock = threading.Lock()
        self.pending = deque(maxlen=8)
        self.running = False

    def add(self, stamp, raw, temp, state, heater, latest):
        rows = self.rows
        if rows and stamp < rows[-1][0]:
            rows.clear()
        while rows and stamp - rows[0][0] > 5.000001:
            rows.popleft()
        rows.append((stamp, raw, temp, state, heater.target_temp,
                     heater.last_pwm_value, latest))

    def save(self, adapter, now, context, trigger):
        # Called only AFTER commanding OFF. Never wait for flash storage.
        printer = adapter.printer
        fast = printer.lookup_object('fast_cancel', None)
        def status(name):
            obj = printer.lookup_object(name, None)
            try:
                return obj.get_status(now) if obj else {}
            except Exception:
                return {}
        tool, state, filename, blocked = context
        head = status('toolhead')
        tools = status('gcode_macro TOOL_STATE')
        data = dict(schema=1, event='auxiliary_rapid_drop', unix=time.time(),
                    host_monotonic=now, tool_slot0=tool, print_state=state,
                    filename=filename, blocked=blocked, phase=getattr(fast,'phase',None),
                    slot0=getattr(fast,'slot',None), changing=tools.get('changing'),
                    position=list(head.get('position') or [])[:4],
                    homed_axes=head.get('homed_axes'), fan=status('fan').get('speed'),
                    sd_offset=status('virtual_sdcard').get('file_position'),
                    trigger=trigger, columns=['mcu_time','adc_ratio','temp_C','state',
                    'target_C','command_pwm','latest_in_batch'], samples=tuple(self.rows))
        root = self.directory
        if root is None:
            if not hasattr(printer, 'get_start_args'):
                return
            args = printer.get_start_args()
            root = Path(args.get('log_file') or Path.home()/'printer_data/logs/klippy.log').parent
        with self.lock:
            if len(self.pending) == self.pending.maxlen:
                logging.warning('Auxiliary trace queue full, preserving earlier events')
                return
            self.pending.append((Path(root), data))
            if self.running:
                return
            self.writer = threading.Thread(target=self.drain, name='aux-drop-log', daemon=True)
            self.running = True
            try:
                self.writer.start()
            except Exception:
                self.running = False
                raise

    def drain(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.running = False
                    return
                item = self.pending.popleft()
            self.write(*item)

    @staticmethod
    def write(root, data):
        try:
            def clean(x):
                return None if isinstance(x,float) and not math.isfinite(x) else x
            data['samples'] = [[clean(x) for x in row] for row in data['samples']]
            data['trigger'] = {k: clean(v) for k,v in data['trigger'].items()}
            root.mkdir(parents=True, exist_ok=True)
            dest = root / ('aux-drop-%019d.json' % time.time_ns())
            tmp = dest.with_suffix('.tmp')
            payload = json.dumps(data, ensure_ascii=False,allow_nan=False).encode()
            with tmp.open('xb') as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp,dest)
            logging.info('Auxiliary rapid drop saved %s',dest)
            for old in sorted(root.glob('aux-drop-'+'[0-9]'*19+'.json'))[:-50]:
                old.unlink()
        except Exception:
            logging.exception('Auxiliary drop snapshot unavailable')
