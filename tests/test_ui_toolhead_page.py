import ast
from math import isfinite
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

PANELS=Path(__file__).resolve().parents[1]/'maintenance/design3/panels'


class TemperatureTests(unittest.TestCase):
    def test_live_subscription_for_aux_only(self):
        src = PANELS.parent/'ks_includes/MoonrakerApi.py'
        method = next(n for n in ast.walk(ast.parse(src.read_text(encoding="utf8")))
                      if getattr(n, 'name', '') == 'object_subscription')
        ns = dict(logging=logging)
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(src), 'exec'), ns)
        key = 'filament_switch_sensor toolhead_sensor'
        for aux in (False, True):
            obj = {key: ['enabled', 'filament_detected']}
            if aux:
                obj['heater_generic Toolhead'] = ['temperature', 'target', 'power']
            ns['object_subscription'](Mock(), dict(objects=obj))
            self.assertEqual(obj[key] is None, aux)

    def setUp(self):
        self.sensor={'state':'disconnected','filament_detected':False}
        self.data={'temperature':None,'target':0}
        self.printer=Mock(tempstore=None)
        self.printer.get_config_section.return_value={'max_temp':'300'}
        def stat(name,key=None):
            data=self.sensor if name.startswith('filament_') else self.data
            return data.get(key) if key else data
        self.printer.get_stat.side_effect=stat

        class Screen:
            def __init__(panel,screen,title):
                panel._screen=screen
                panel._printer=self.printer
                panel._gtk=Mock()
                panel.content=Mock()
                panel.labels={}

        ns={'_':str,'isfinite':isfinite,'ScreenPanel':Screen,'Keypad':Mock(),
            'HeaterGraph':Mock(),'logging':logging}
        tree=ast.parse((PANELS/'temperature.py').read_text(encoding='utf8'))
        methods=[n for n in ast.walk(tree) if getattr(n,'name',None) in
                 ('change_target_temp','verify_max_temp','_target_available')]
        exec(compile(ast.Module(body=methods,type_ignores=[]),'temperature','exec'),ns)
        ns['SingleHeater']=type('Single',(),{n.name:ns[n.name] for n in methods})
        ns['SingleHeater'].arrange_design3=Mock()
        tree=ast.parse((PANELS/'toolhead_temperature.py').read_text(encoding='utf8'))
        tree.body=[n for n in tree.body if not isinstance(n,(ast.Import,ast.ImportFrom))]
        exec(compile(tree,'toolhead_temperature','exec'),ns)
        self.screen=Mock()
        self.panel=ns['Panel'](self.screen)
        self.ns=ns
        self.heat=self.screen._ws.api.set_heater_temp

    def test_detached_first_open(self):
        self.panel.activate()
        self.ns['SingleHeater'].arrange_design3.assert_called_once_with(self.panel)
        self.assertTrue(self.panel.numpad_visible)
        self.assertIn('keypad',self.panel.labels)
        self.assertIn('da',self.panel.labels)
        self.panel.labels['keypad'].set_sensitive.assert_called_with(False)
        self.panel.change_target_temp(200)
        self.heat.assert_not_called()
        history=self.ns['ToolheadHistory'](self.printer)
        self.assertTrue(history.tempstore)
        self.assertIsNone(history.get_temp_store('heater_generic Toolhead','temperatures',30))
        self.printer.tempstore={'heater_generic Toolhead':{}}
        self.printer.get_temp_store.return_value=[None,None]
        self.assertIsNone(history.get_temp_store('heater_generic Toolhead','temperatures',30))

    def test_reconnection_and_setpoint_limits(self):
        self.sensor.update(state='connected',filament_detected=True)
        self.data['temperature']=26.3
        self.panel.process_update('notify_status_update',{})
        self.panel.labels['keypad'].set_sensitive.assert_called_with(True)
        self.panel.change_target_temp(301)
        self.heat.assert_not_called()
        self.panel.change_target_temp(210)
        self.heat.assert_called_once_with('Toolhead',210)
        self.sensor['state']='checking'
        self.panel.change_target_temp(225)
        self.panel.labels['keypad'].set_sensitive.assert_called_with(False)
        self.assertEqual(self.heat.call_count,1)

    def test_missing_and_invalid_readings(self):
        self.sensor.update(state='connected',filament_detected=True)
        for t in (None,False,float('nan'),float('inf')):
            self.data['temperature']=t
            self.panel.process_update('notify_status_update',{})
            self.panel.change_target_temp(220)
        self.heat.assert_not_called()
