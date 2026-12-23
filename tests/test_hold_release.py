import unittest
import test_contact_resume as manual
import test_print_screen_return as lcd

class HoldRelease(unittest.TestCase):
    def setUp(self):
        m=self.m=manual.Manual()
        m.setUp()
        self.addCleanup(m.doCleanups)
        self.h=m.a.drop_hold

    def test_cancel_and_idle(self):
        check=self.m.rec.before_line
        for line in ('M140 S0','M104 S0','UPDATE_DELAYED_GCODE ID=turn_off_bed DURATION=3600',
                     'UPDATE_DELAYED_GCODE ID=turn_off_extruder DURATION=60',
                     'SET_GCODE_VARIABLE MACRO=EXT_IDLE_STATE VARIABLE=last_target VALUE=0.0',
                     'SET_GCODE_VARIABLE MACRO=EXT_IDLE_STATE VARIABLE=idle_count VALUE=0'):
            check(line,line.split()[0],1)
        for line in ('M140 S1','M104 S0 S200','UPDATE_DELAYED_GCODE ID=turn_off_bed DURATION=0',
                     'SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=0','RESUME','M24'):
            with self.assertRaises(RuntimeError):
                check(line,line.split()[0],1)

    def test_reopen(self):
        self.h.contact_returned=True
        self.h.cold_open()
        self.assertEqual(self.m.rec.record['id'],2)
        with self.assertRaises(RuntimeError):
            self.m.resume()
        self.assertFalse(self.m.events)

    def test_reopen_during_check(self):
        def change(*a):
            self.h.contact_returned=True
            self.h.cold_open()
            return True
        self.m.a.wait_dock_link=change
        with self.assertRaises(RuntimeError):
            self.m.resume()
        self.assertFalse(self.m.events)

    def test_locked_lcd(self):
        for phase in ('waiting','inspect','blocked'):
            p=lcd.PrintScreenTests()
            p.setUp()
            p.fast.update(phase='docked',aux_inspection=phase,dock_recovery_ready=False)
            p.p.resume(None)
            p.answer()
            p.screen._send_action.assert_not_called()
            p.screen.show_popup_message.assert_called_once()


    def test_nested_cancel_only(self):
        gate=self.m.rec.before_line
        with self.assertRaises(RuntimeError):
            gate('PRINT_SENSOR_END','PRINT_SENSOR_END',2)
        gate('CANCEL_PRINT','CANCEL_PRINT',1)
        gate('PRINT_SENSOR_END','PRINT_SENSOR_END',2)
        gate('FAST_CANCEL','FAST_CANCEL',2)
        with self.assertRaises(RuntimeError):
            gate('PRINT_SENSOR_END','PRINT_SENSOR_END',2)

    def test_internal_timers(self):
        from types import SimpleNamespace
        for name, lines in (
          ('turn_off_toolhead', [
            'SET_GCODE_VARIABLE MACRO=TOOLHEAD_IDLE_STATE VARIABLE=last_target VALUE=0.0',
            'SET_GCODE_VARIABLE MACRO=TOOLHEAD_IDLE_STATE VARIABLE=idle_count VALUE=0',
            'UPDATE_DELAYED_GCODE ID=turn_off_toolhead DURATION=60']),
          ('duty_guard_check', [
            'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=high_count VALUE=6',
            'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=last_temp VALUE=213.36',
            'RESPOND TYPE=error MSG="WARNING: heater duty >85% without temp rise (1 min)"',
            'M117 HEATER DUTY WARNING',
            'UPDATE_DELAYED_GCODE ID=duty_guard_check DURATION=10'])):
            timer=SimpleNamespace(inside_timer=False)
            self.m.v.objects['delayed_gcode '+name]=timer
            for line in lines:
                timer.inside_timer=False
                with self.assertRaises(RuntimeError):
                    self.m.rec.before_line(line,line.split()[0],1)
                timer.inside_timer=True
                self.m.rec.before_line(line,line.split()[0],1)
        for line in ('SET_HEATER_TEMPERATURE HEATER=Toolhead TARGET=0','M104 S0','M140 S0'):
            self.m.rec.before_line(line,line.split()[0],1)
        for line in ('SET_HEATER_TEMPERATURE HEATER=Toolhead TARGET=230',
                     'UPDATE_DELAYED_GCODE ID=duty_guard_check DURATION=0',
                     'SET_GCODE_VARIABLE MACRO=DUTY_GUARD VARIABLE=high_count VALUE=-1'):
            with self.assertRaises(RuntimeError):
                self.m.rec.before_line(line,line.split()[0],1)

    def test_no_unconfirmed_internal_permit(self):
        with self.assertRaises(RuntimeError):
            self.h.resume_once(None)
        self.m.v.pause.cmd_RESUME.assert_not_called()
