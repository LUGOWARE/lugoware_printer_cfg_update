"""Exercise real SD command filtering, drop detection, inspection and replay."""
import unittest
from types import SimpleNamespace as N
import test_lugo_dock_recovery as recovery
import test_aux_drop_hold as thermal


class DockDrop(unittest.TestCase):
    def setUp(self):
        t = thermal.DropTests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        r = recovery.DockRecoveryTest()
        r.setUp()
        self.t, self.r, self.a, self.h = t, r, t.a, t.h
        v, a, f, sd = t.v, t.a, r.fast, t.sd
        self.v, self.f, self.sd = v, f, sd
        self.samples = [(10., 180.), (10.1, 171.), (10.2, 137.)]
        self.slot = 2
        self.route = dict(retry_x=367.5, retry_y=108.5, retry_exit=(366.,361.,334.5))
        t.pos[:3] = [367.5, 108.5, 5.89]
        v.tool = -1
        self.live = True
        self.lines = []
        self.retry = False
        v.filename = 'print.gcode'
        v.h.target_temp = 220.
        v.h.last_pwm_value = 1.
        a.source.prime_temperature_margin = 5.
        a.source.prime_timeout = 60.
        a.source.last = v.now
        a.source.reactor.pause = self.advance
        a.source.gcode.error = ValueError
        a.printer.command_error = ValueError
        a.source.get_status = lambda now: dict(state=v.state, temperature=t.temp)
        a.source.begin_link_check = lambda: None
        a.nozzle_heater.target_temp = 225.
        v.pause.cmd_PAUSE = self.pause
        v.pause.sd_paused = False
        v.objects.update({'fast_cancel': f, 'heater_generic Toolhead': v.h,
            'extruder': N(get_heater=lambda:a.nozzle_heater),
            'toolhead_auxiliary': a.source, 'lugo_tool_temperature': r.temps,
            'configfile': N(get_status=lambda now:dict(settings=r.settings)),
            'gcode_macro _TOOL_RETRY_DOCK_XY_T3': N(get_status=lambda now:self.route),
            'gcode_macro TOOL_STATE': N(get_status=lambda now:dict(active_tool=v.tool,is_parked=0))})
        v.objects['toolhead'].wait_moves = lambda: None
        v.objects['toolhead'].check_busy = lambda now: (1., 2., True)
        v.objects['gcode_move'].get_status = lambda now: dict(position=t.pos, gcode_position=t.pos,
            absolute_coordinates=True,homing_origin=[0.,0.,0.,0.])
        v.objects['gcode_move'].position_with_transform = lambda:t.pos
        t.guard = 'needs_calibration'
        sd.get_file_position = lambda:sd.next_file_position
        sd.is_active = sd.is_cmd_from_sd = lambda:self.live
        sd.do_resume = self.start_sd
        f.sd, f.printer, f.toolhead_adapter = sd, a.printer, a
        f.exit_veto = f.homing_active = f.mesh_active = False
        f.process = self.process
        r.rec.printer = a.printer
        r.rec.reactor = a.source.reactor
        self.cmd = N(get_int=lambda k,d=0: self.token if k=='CONFIRMED' else d,
                     get_float=lambda k,d=0,**kw:220. if k=='TARGET' else d,error=ValueError)

    def advance(self, deadline):
        self.v.now = self.a.source.last = deadline
        return deadline

    def pause(self, g):
        self.f.process_commands(['SAVE_GCODE_STATE NAME=PAUSE_STATE'])
        self.v.pause.is_paused = self.v.pause.sd_paused = True

    def start_sd(self):
        self.live = True
        self.v.pause.is_paused = False

    def process(self, lines, ack):
        for line in lines:
            self.lines.append(line)
            if line == 'START_PRINT':
                self.f.process_commands(['CHANGE_TOOL NEXT_TOOL=2','END_START'])
            elif line.startswith('CHANGE_TOOL'):
                self.f.process_commands(['DOCK_TOOL_2 EXTRUDER_TEMP=220','TAIL'])
            elif line.startswith('DOCK_TOOL'):
                self.f.phase, self.f.slot = 'docking', 2
                self.f.process_commands(['WAIT','PRIME'])
            elif line == 'WAIT':
                self.a.dock_stage = 'preheat'
                self.a.dock_checked_slot = 2
                if self.retry:
                    self.v.state, self.t.temp = 'connected', 220.
                    self.a.valid_samples = 9
                    self.v.h.target_temp = self.a.nozzle_heater.target_temp = 220.
                    self.a.nozzle_heater.last_temp = 220.
                else:
                    def samples(deadline):
                        self.a.source.reactor.pause = self.advance
                        for stamp,temp in self.samples:
                            self.advance(stamp)
                            self.t.temp = temp
                            self.a.sample(stamp,'connected',temp)
                        return self.v.now
                    self.t.temp = 100.
                    self.a.source.reactor.pause = samples
                self.a.wait_for_prime(self.cmd)
            elif line == 'PRIME':
                self.a.prime_complete(self.cmd)
                self.a.verify_dock_exit(self.cmd)
                self.f.phase, self.v.tool = 'docked', 2
            elif line == 'BASE_RESUME':
                self.sd.do_resume()

    def trigger(self, first=True):
        self.f.process_commands(['START_PRINT' if first else 'CHANGE_TOOL NEXT_TOOL=2'])
        self.sd.file_position = self.sd.next_file_position
        self.live = False
        self.v.print_state = 'paused'
        self.assertEqual(self.v.shutdown, [])
        self.assertEqual(self.h.phase, 'preprime')
        self.assertTrue(self.h.outputs_off())
        self.assertTrue(self.v.pause.is_paused and self.sd.must_pause_work)
        self.assertNotIn('PRIME', self.lines)
        self.assertNotIn('TAIL', self.lines)
        self.assertTrue(self.r.rec.available())
        self.assertFalse(any(x.startswith(('G1 ','G28')) for x in self.lines))

    def empty(self):
        self.v.state = 'disconnected'
        self.a.sample(self.v.now+.1,'disconnected',None)
        self.token = self.r.rec.sequence
        self.retry = True

    def test_resume_once(self):
        self.trigger()
        self.empty()
        self.r.rec.resume(self.cmd)
        self.assertEqual(self.lines.count('PRIME'), 1)
        self.assertEqual(self.lines.count('TAIL'), 1)
        self.assertEqual(self.lines.count('END_START'), 1)
        self.assertEqual(self.lines.count('BASE_RESUME'), 1)
        self.assertTrue(self.live)
        self.assertIn('DOCK_TOOL_2 EXTRUDER_TEMP=220 CONTACT_REDOCK=1', self.lines)
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)

    def test_block_bypass(self):
        self.trigger(False)
        self.token = self.r.rec.sequence
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)
        for cmd in ('RESUME','BASE_RESUME','M24','CLEAR_PAUSE','G1 X20','M104 S210','G28'):
            with self.assertRaises(ValueError):
                self.f.process_commands([cmd])
        with self.assertRaises(ValueError):
            self.sd.do_resume()
        with self.assertRaises(ValueError):
            self.a.nozzle_heater.set_temp(200.)
        self.assertTrue(self.h.outputs_off())

    def test_stale_confirmation(self):
        self.trigger()
        self.empty()
        self.h.preprime_edge(False)
        self.h.preprime_edge(True)
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)
        self.assertNotIn('PRIME', self.lines)

    def test_position_change(self):
        self.trigger()
        self.empty()
        self.t.pos[1] += 1.
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)
        self.assertNotIn('PRIME', self.lines)

    def test_resume_wrong_file(self):
        self.trigger()
        self.empty()
        self.sd.current_file = object()
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)

    def test_cancel_during_exit(self):
        self.trigger()
        self.empty()
        self.v.objects['toolhead'].wait_moves = lambda:setattr(self.f, 'requested', True)
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)
        self.assertNotIn('BASE_RESUME', self.lines)
        self.assertTrue(self.h.outputs_off())

    def test_stale_sensor(self):
        self.trigger()
        self.empty()
        self.a.source.last -= 1.
        with self.assertRaises(ValueError):
            self.r.rec.resume(self.cmd)
        self.assertNotIn('PRIME', self.lines)

    def test_invalid_queue_shutdown(self):
        self.v.objects['toolhead'].check_busy = lambda now:(4.,2.,False)
        with self.assertRaises(ValueError):
            self.f.process_commands(['START_PRINT'])
        self.assertTrue(self.v.shutdown)
        self.assertNotIn('PRIME',self.lines)
