"""Printer-free regression checks for per-job tool flow and inspection gates."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
from fast_cancel import FastCancel
from lugo_tool_temperature import ToolTemperature


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.f = FastCancel.__new__(FastCancel)
        self.t = ToolTemperature.__new__(ToolTemperature)
        self.t.reset()
        self.t.active = True
        self.t.depth = 0
        self.f.requested = self.f.cleaning = self.f.critical = False
        self.f.phase, self.f.slot, self.f.message = 'normal', -1, ''
        self.f.exit_veto = self.f.dock_abort = False
        self.f.reactor = Obj(monotonic=lambda: 1.)
        self.t.gcode = self.f.gcode = Mock(error=ValueError)
        self.f.gcode.create_gcode_command.side_effect = lambda name, raw, args: args
        self.pause = Obj(is_paused=False)
        self.move = Obj(extrude_factor=1.)
        def change(command):
            self.move.extrude_factor = float(command['S']) / 100.
        self.move.cmd_M221 = change
        stats = Obj(get_status=lambda now: {'state': 'paused' if self.pause.is_paused else 'printing'})
        self.t.tool = lambda: self.tool
        self.tool = 0
        self.objs = dict(print_stats=stats, fast_cancel=self.f, gcode_move=self.move, pause_resume=self.pause)
        self.f.printer = self.t.printer = Obj(
            is_shutdown=lambda: False, lookup_object=self.objs.get, get_reactor=lambda: self.f.reactor)

    def test_four_rates_and_job_lifetime(self):
        for i, value in enumerate((96, 110, 101, 125)):
            self.t.set_flow(Mock(get_int=lambda field, **kw: i if field == 'TOOL' else value))
            self.assertEqual(self.move.extrude_factor, .96)
        for i in (2, 1, 3, 0):
            self.tool = i
            self.t.apply_flow()
            self.assertEqual(self.move.extrude_factor, self.t.flow_rates[i] / 100.)
        self.t.reset()
        self.assertEqual(self.t.flow_rates, [100]*4)

    def test_pause_defers_adjustment(self):
        self.pause.is_paused = True
        self.t.set_flow(Mock(get_int=lambda field, **kw: 2 if field == 'TOOL' else 103))
        self.tool = 2
        self.t.apply_flow()
        self.assertEqual(self.move.extrude_factor, 1.)
        self.pause.is_paused = False
        self.t.apply_flow()
        self.assertEqual(self.move.extrude_factor, 1.03)

    def test_no_flow_during_cancel(self):
        self.f.requested = True
        with self.assertRaises(ValueError):
            self.t.set_flow(Mock(get_int=lambda name, **kw: 0 if name == 'TOOL' else 111, error=ValueError))
        self.assertEqual(self.t.flow_rates, [100]*4)

    def test_unverified_exit_blocks_sd_and_resume(self):
        self.f.exit_veto = True
        self.f.motion_handlers = {'BASE_RESUME': Mock(), 'RESUME': Mock()}
        self.f.resume_sd = Mock()
        with self.assertRaises(ValueError):
            self.f.checked_sd_resume()
        for name, handler in self.f.motion_handlers.items():
            with self.assertRaises(ValueError):
                self.f.motion_command(name, Mock(error=ValueError))
            handler.assert_not_called()
        self.f.resume_sd.assert_not_called()
        self.assertEqual(self.f.get_status(1.)['aux_inspection'], 'blocked')

    def test_stale_prime(self):
        self.f.prime_pose = (1, (10., 20., 30.))
        for actual in (None, (11., 20., 30.), (10., 20., 31.)):
            self.f._pose = lambda: actual
            with self.assertRaises(ValueError):
                self.f._check_prime(Mock(error=ValueError), 1)
        self.f._pose = lambda: (10., 20., 30.)
        self.f._check_prime(Mock(error=ValueError), 1)
