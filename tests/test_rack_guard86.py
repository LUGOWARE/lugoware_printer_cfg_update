import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from fast_cancel import FastCancel


class Host:
    _owns_mutex = False

    def script(self, text):
        return self.fast.process_commands(text.splitlines(), False)


class Timer:
    inside_timer = True

    def _gcode_timer_event(self, f, lines):
        return f.process_commands(lines)

    def transition_idle_state(self, f, lines):
        return f.process_commands(lines)


class RackGuard(unittest.TestCase):
    def setUp(self):
        self.f = f = FastCancel.__new__(FastCancel)
        f.requested = False
        f.gcode = NS(error=ValueError)
        self.timers = {}
        f.printer = NS(lookup_object=self.timers.get)
        f.process = lambda lines, ack: list(lines)
        self.h = h = Host()
        f.rack_test = NS(h=h)
        h.fast, h.stop = f, Mock()

    def test_exclusion(self):
        for line in ('G1X10','N3 G28','G91','M220 S200','SET_PIN PIN=p VALUE=1',
                     'M104 S0 S220','M140 TARGET=0 S90','SET_HEATER_TEMPERATURE HEATER=Toolhead TARGET=200 S0',
                     'M104 S0*12 S200','SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=changing VALUE=1',
                     'MANUAL_STEPPER','RUN_SHELL_COMMAND CMD=custom','TEST_CUSTOM','BASE_RESUME',
                     'SDCARD_PRINT_FILE FILENAME=a','M24','TOOLHEAD_DOCK_HEAT TEMP=200',
                     'UPDATE_DELAYED_GCODE ID=duty_guard_check DURATION=0','PREPARE_ACTION ACTION=PARK TOOL=1'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.f.process_commands([line], False)

    def test_owned(self):
        self.h._owns_mutex = True
        with self.assertRaises(ValueError):
            self.f.process_commands(['G28'], False)
        for line in ('G28','G90\nG1 Z21 F600','PREPARE_ACTION ACTION=DOCK TOOL=0','G1 X373 E0.2 F800'):
            self.assertEqual(self.h.script(line), line.splitlines())

    def test_queries(self):
        lines = ['M105','M114','GET_POSITION','QUERY_ENDSTOPS','STATUS','; comment','M115','QUERY_PROBE']
        self.assertEqual(self.f.process_commands(lines), lines)
        self.h.stop.assert_not_called()

    def test_off(self):
        for line in ('M112','LUGO_DIAGNOSTICS_STOP','TURN_OFF_HEATERS','M104 S0','M109 S0.00',
                     'M140 S0','M190 S0','SET_HEATER_TEMPERATURE HEATER=Toolhead TARGET=0'):
            self.h.stop.reset_mock()
            self.assertEqual(self.f.process_commands([line]), [line])
            self.h.stop.assert_called_once_with(None)
        for line in ('CANCEL_PRINT','FAST_CANCEL'):
            self.assertEqual(self.f.process_commands([line]), ['LUGO_DIAGNOSTICS_STOP'])

    def test_timers(self):
        for timer, lines in {
            'duty_guard_check':['SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=high_count VALUE=2',
                                'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=last_temp VALUE=195.4',
                                'UPDATE_DELAYED_GCODE ID=duty_guard_check DURATION=10'],
            'turn_off_toolhead':['SET_GCODE_VARIABLE MACRO=TOOLHEAD_IDLE_STATE VARIABLE=idle_count VALUE=0',
                                 'UPDATE_DELAYED_GCODE ID=turn_off_toolhead DURATION=60'],
            'turn_off_extruder':['SET_GCODE_VARIABLE MACRO=EXT_IDLE_STATE VARIABLE=last_target VALUE=200.0',
                                 'UPDATE_DELAYED_GCODE ID=turn_off_extruder DURATION=60'],
            'turn_off_bed':['UPDATE_DELAYED_GCODE ID=turn_off_bed DURATION=3600'],
        }.items():
            with self.assertRaises(ValueError):
                self.f.process_commands(lines)
            self.timers['delayed_gcode '+timer] = timer_host = Timer()
            self.h.stop.reset_mock()
            with self.assertRaises(ValueError):
                self.f.process_commands(lines)
            self.h.stop.reset_mock()
            self.assertEqual(timer_host._gcode_timer_event(self.f, lines), lines)
            self.h.stop.assert_not_called()
        with self.assertRaises(ValueError):
            self.f.process_commands(['G1 X30'])

    def test_idle(self):
        idle = self.timers['idle_timeout'] = Timer()
        idle.state = 'Printing'
        lines = ['UPDATE_DELAYED_GCODE ID=turn_off_extruder DURATION=60',
                 'UPDATE_DELAYED_GCODE ID=turn_off_bed DURATION=3600']
        self.assertEqual(idle.transition_idle_state(self.f, lines), lines)
        self.h.stop.assert_not_called()
