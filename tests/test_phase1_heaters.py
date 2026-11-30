import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'maintenance/diagnostics'))
from lugo_heater_profile import heater_profile
from test_diagnostics_runtime import Fixture, module
import test_factory_qc


class HeaterProfiles(unittest.TestCase):
    def profiles(self):
        for pins, aux in [('PC5, PA7', None), ('PC5, PA7', 'PB7'), ('PA0, PA1', None)]:
            cfg = {'extruder': {'heater_pin': 'multi_pin:dual_hotend_heater'},
                   'multi_pin dual_hotend_heater': {'pins': pins}}
            if aux: cfg['heater_generic Toolhead'] = {'heater_pin': aux}
            yield cfg, 2
        yield {'extruder': {'heater_pin': 'PC5'}, 'heater_generic Toolhead': {'heater_pin': 'PA7'}}, 1

    def test_pin_profiles_and_no_collision(self):
        for cfg, count in self.profiles():
            with self.subTest(cfg=cfg):
                before=copy.deepcopy(cfg)
                profile=heater_profile(cfg)
                self.assertEqual(len(profile['nozzle_pins']), count)
                self.assertEqual(cfg, before)
                cfg['heater_generic Toolhead']={'heater_pin': profile['nozzle_pins'][0]}
                with self.assertRaises(ValueError): heater_profile(cfg)
        for cfg in ({}, {'extruder': {'heater_pin': 'multi_pin:dual_hotend_heater'}}):
            with self.assertRaises(ValueError): heater_profile(cfg)

    def test_screen_diagnostic_modes_and_cleanup(self):
        for cfg, count in self.profiles():
            with self.subTest(cfg=cfg), tempfile.TemporaryDirectory() as tmp, patch.object(module.Path,'home',return_value=Path(tmp)):
                (Path(tmp)/'printer_data/logs').mkdir(parents=True)
                f=Fixture()
                f.states['configfile']['settings'].update(cfg)
                if count == 1: f.states['configfile']['settings'].pop('multi_pin dual_hotend_heater',None)
                f.d.validate('heater');f.d.start('heater');f.tick(.2)
                self.assertEqual(f.d.data['heater_count'], count)
                f.states['extruder']['temperature']=35
                f.tick(10.1)
                if count == 2:
                    f.tick(12.1);f.states['extruder']['temperature']=45;f.tick(10.1)
                self.assertFalse(f.d.active)
                script='\n'.join(f.scripts)
                self.assertEqual('MODE=1' in script,count==2)
                self.assertEqual('MODE=2' in script,count==2)
                self.assertIn('M104 S0', script)
                self.assertNotIn('SET_HEATER_TEMPERATURE', script)
                self.assertEqual(f.d.result['data']['heater_profile'], heater_profile(f.states['configfile']['settings']))

    def test_factory_qc_uses_configured_heater_only(self):
        for cfg, count in self.profiles():
            t=test_factory_qc.TimedTests();t.setUp()
            t.h.cfg.update(cfg)
            t.h.cfg['extruder']['max_temp']=350
            if count==1:t.h.cfg.pop('multi_pin dual_hotend_heater',None)
            t.f.begin(5,'a'*32);t.f.tick(0);t.f.cleanup()
            script='\n'.join(t.h.commands)
            self.assertEqual('SET_MULTI_PIN_MODE' in script,count==2)
            self.assertIn('M104 S250',script)
            self.assertIn('TURN_OFF_HEATERS',script)
            self.assertEqual(len(t.h.data['heater_profile']['nozzle_pins']),count)


if __name__=='__main__':unittest.main()
