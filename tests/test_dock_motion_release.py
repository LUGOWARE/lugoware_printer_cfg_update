import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

M = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(M))
import install_xy as xy
import install_toolhead_variant as variant


class DockRelease(unittest.TestCase):
    def test_rack_clearance_all_slots_and_retry(self):
        data = json.loads((M/'toolhead_variant/dock_retry_paths.json').read_bytes())
        for slot, y in enumerate((247, 177, 107, 37)):
            for x in (367.5, 263.5):
                source = (f'[gcode_macro PARK_{slot}]\ngcode:\n    G1 X{x} Y{y+1}.5 F10000\n'
                          f'[gcode_macro DOCK_TOOL_{slot}]\ngcode:\n    G1 Y{y+1}.5 F6000\n'
                          f'    G1 Y{y+1}.7 F1000\n    G1 X{x} Y{y+1}.7 F6000\n')
                for aux in (True, False):
                    out = variant.dock_motion_update(source, aux)
                    self.assertIn(f'G1 X{x} Y{y} F10000', out)
                    self.assertIn(f'G1 Y{y} F6000', out)
                    self.assertIn(f'G1 Y{y}.5 F1000', out)
                    self.assertIn(f'G1 X{x} Y{y+1}.7 F6000', out)
                    self.assertEqual(out, variant.dock_motion_update(out, aux))
            routes = data['paths'][slot]
            self.assertIn(f'G1 Y{y} F2400', routes['park'])
            self.assertIn(f'G1 Y{y}.5 F1000', routes['dock'])
            self.assertEqual(routes['dock'][-2], f'G1 Y{y+1}.5 F2400')

    def test_only_final_prime_returns_to_original_y(self):
        for slot in range(4):
            y = 247 - 70 * slot
            for x in (263.5, 367.5):
                move = f'    G1 Y{y} F6000\n    G1 X{x} F8000\n    M400\n'
                end = move.replace(f'Y{y} ', f'Y{y+1.5} ')
                header = f'[gcode_macro DOCK_TOOL_{slot}]\ngcode:\n'
                wipe = f'    G1 Y{y-3} F6000\n\n'
                manual = (f'[gcode_macro Prime_Calibrate_{slot}]\ngcode:\n'
                          f'    G1 Y{y} F10000\n    G1 X{x} F10000\n')
                for aux in (True, False):
                    source = header + move + wipe + move + manual + move
                    expected = header + move + wipe + end + manual.replace(f'Y{y} ', f'Y{y+1.5} ') + end
                    self.assertEqual(variant.dock_motion_update(source, aux), expected)
                    self.assertEqual(variant.dock_motion_update(expected, aux), expected)

    def test_strokes_preserve_approach_and_non_tool_speeds(self):
        for slot, bottom in enumerate((236,166,96,26)):
            source = ('[gcode_macro CHANGE_TOOL]\ngcode:\n    M220 S50\n    M220 S{(sf * 100)|round(1)}\n'
                      '[gcode_macro PREPARE_ACTION]\ngcode:\n    M220 S100\n'
                      f'[gcode_macro DOCK_TOOL_{slot}]\ngcode:\n    G1 X334 F45000\n'
                      f'    G1 Y{bottom+2} F3000\n' +
                      f'    G1 Y{bottom+6} F6000\n    G1 Y{bottom+2} F2000\n'*8 +
                      f'[gcode_macro PARK_{slot}]\ngcode:\n    G1 Y{bottom+2} F3000\n'
                      f'[gcode_macro Prime_Calibrate_{slot}]\ngcode:\n    G1 X334 F45000\n    G1 Y{bottom+2} F6000\n'
                      '[gcode_macro OTHER]\ngcode:\n    G1 X50 F45000\n')
            result = variant.dock_motion_update(source,True)
            self.assertEqual(result,variant.dock_motion_update(result,True))
            standard = variant.dock_motion_update(result,False)
            self.assertEqual(standard.count(f'G1 Y{bottom+2} F2000'),8)
            self.assertNotIn(f'G1 Y{bottom}.5 F',standard)
            self.assertIn('M220 S80\n    M220 S{(sf * 100)', result)
            self.assertIn("80 if action in ['DOCK', 'PARK'] or (action == 'PRIME' and not sensed) else 100", result)
            self.assertIn('G1 X334 F30000',result)
            self.assertIn(f'G1 Y{bottom}.5 F2000',variant.section(result,f'gcode_macro Prime_Calibrate_{slot}')[0])
            self.assertIn(f'G1 Y{bottom+2} F6000',variant.section(standard,f'gcode_macro Prime_Calibrate_{slot}')[0])
            self.assertIn('G1 X50 F45000',result)
            self.assertIn(f'G1 Y{bottom+2} F3000',result)
            self.assertEqual(result.count(f'G1 Y{bottom}.5 F2000'),9)
            self.assertIn(f'G1 Y{bottom}.5 F3000',result)

    def test_calibration_parks_at_final_commanded_y(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = Path(tmp)
            cfg = h/'printer_data/config'
            cfg.mkdir(parents=True)
            (cfg/'printer.cfg').write_text('[include printer_base.cfg]\n')
            (cfg/'printer_base.cfg').write_text(''.join(
                f'[tmc5160 stepper_{a}]\ncs_pin: {pin}\nrun_current: 2.5\nsense_resistor: 0.033\n'
                for a,pin in zip('xy',('PA6','PB2'))))
            changes = {}
            xy.integrate(h,changes,'W',False)
            d = h/'flex_xy151'
            d.mkdir()
            for p,data in changes.items():
                if p.parent == d:
                    p.write_bytes(data)
            with patch.dict(sys.modules), patch.object(sys,'path',[str(d)]+sys.path):
                import xy151 as x
                for i,y in enumerate((236.5,166.5,96.5,26.5)):
                    x.policy.AUXILIARY = True
                    dev = MagicMock()
                    with patch.object(x,'guard_ready'), patch.object(x,'permit'), patch.object(x,'cancel'), \
                         patch.object(x.time,'sleep'), patch.object(x,'route',return_value=y) as route:
                        x.park(dev,x.TOOLS[i])
                    route.assert_called_once_with(dev,x.TOOLS[i],parking=True)
                    self.assertEqual([call.args[1] for call in dev.at.call_args_list][1:-1],[(x.policy.PARK,y)]*4)

    def test_calibration_checks_metadata_against_verified_moves(self):
        import ast
        import hashlib
        import math
        from types import SimpleNamespace
        src = M/'toolhead_variant/xy/common/xy151.py'
        nodes = [n for n in ast.parse(src.read_bytes()).body if getattr(n, 'name', '') in ('route','check_motion')]
        for aux in (False, True):
            for offset in (0, -104):
                for slot in range(4):
                    tool = 'T%d' % (slot+1)
                    y, prime = variant.dock_targets(slot, aux)
                    x, park = 367.5+offset, 334+offset
                    policy = SimpleNamespace(DOCK=x, PARK=park, EXIT=(x-1.5,x-6.5,x-33),
                                             RACK_MIN=park, AUXILIARY=aux)
                    points = [[x+6,3000],[y,3000],[x-5.5,5000],[park,10000]]
                    dock, release = ['gcode_macro _TOOL_RETRY_'+a+'_XY_'+tool for a in ('DOCK','PARK')]
                    bodies = {dock: f'G1 Y{prime} F2400\nG1 X{x} F8000',
                              release: '\n'.join(f'G1 {axis}{v} F{f}' for axis,(v,f) in zip('XYXX',points))}
                    pins = {k.split('_RETRY_')[1]:hashlib.sha256(v.encode()).hexdigest()
                            for k,v in bodies.items()}
                    ns = dict(ROOT=src.parent,route_pins=SimpleNamespace(), station=lambda tool: (policy.DOCK, policy.EXIT, policy.PARK), policy=policy, math=math, hashlib=hashlib, PINS=pins, AUX_PINS=pins,
                              TOOLS=('T1','T2','T3','T4'))
                    exec(compile(ast.Module(nodes, []), str(src), 'exec'), ns)
                    cfg = {k:dict(gcode=v) for k,v in bodies.items()}
                    status = {'toolhead':dict(axis_minimum=[0,0],axis_maximum=[381,257]),
                              dock:dict(retry_x=x,retry_y=prime,retry_exit=list(policy.EXIT)),
                              release:dict(park_exit=points)}
                    dev = MagicMock()
                    dev.query.return_value = status
                    dev.rpc.return_value = [dict(status=dict(configfile=dict(config=cfg)))]
                    route = ns['route']
                    self.assertEqual(route(dev,tool),prime)
                    self.assertEqual(route(dev,tool,parking=True),y)
                    for invalid in (None, [], [points[0],[y+1,3000],*points[2:]],
                                    [points[0],[y,9000],*points[2:]]):
                        with patch.dict(status[release],park_exit=invalid):
                            with self.assertRaises(ValueError):
                                route(dev,tool)
                    with patch.dict(status[dock],retry_y=prime-1.5):
                        with self.assertRaises(ValueError):
                            route(dev,tool,parking=True)

                    for field in ('retry_x','retry_y','retry_exit'):
                        with patch.dict(status[dock]):
                            del status[dock][field]
                            with self.assertRaises(ValueError):
                                route(dev,tool)
                    with patch.dict(status[release]):
                        del status[release]['park_exit']
                        with self.assertRaises(ValueError):
                            route(dev,tool,parking=True)
                    for invalid in (float('nan'),float('inf'),True,'3000'):
                        with patch.dict(status[release],park_exit=[points[0],[y,invalid],*points[2:]]):
                            with self.assertRaises(ValueError):
                                route(dev,tool)
                    with patch.dict(cfg[release],gcode=bodies[release]+'\nG1 X0 F6000'):
                        with self.assertRaises(ValueError):
                            route(dev,tool)

    def test_company_inventory_and_first_current_only(self):
        for existing in (False,True):
            with tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp).resolve()
                backup = home/'backup'
                directory = backup/'profile-original'
                directory.mkdir(parents=True)
                manifest = directory/'files.json'
                manifest.write_text('[]')
                marker = home/xy.MARK
                marker.parent.mkdir(parents=True)
                if existing:
                    marker.write_bytes(b'1\n')
                xy.company_snapshot(home,backup)
                listed = dict(json.loads(manifest.read_bytes()))
                self.assertEqual(listed[xy.MARK],existing)
                self.assertIn('flex_xy151/route_pins.py',listed)
                self.assertIn('klipper/klippy/extras/flex_xy_guard.py',listed)
                self.assertNotIn('flex_xy151/xy_motor_calibration_shared.json',listed)
                marker.write_bytes(b'1\n')
                base = home/'printer_data/config/printer_base.cfg'
                base.parent.mkdir(parents=True)
                base.write_text(''.join(
                    f'[tmc5160 stepper_{a}]\ncs_pin: {pin}\nrun_current: 1.5\nhold_current: 0.75\nsense_resistor: 0.033\n'
                    for a,pin in zip('xy',('PA6','PB2'))))
                xy.company_currents(home,backup)
                self.assertEqual(base.read_text().count('hold_current: '+('0.75' if existing else '1.5')),2)
