import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0, str(ROOT))
import install_toolhead_variant as v
from rack_motion import Motion


class RackTests(unittest.TestCase):
    assets = ROOT/'toolhead_variant'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.cfg = self.home/'printer_data/config'
        self.cfg.mkdir(parents=True)

    def fixture(self, key):
        plan = Motion(self.home,self.assets,key,'')
        text = '# FLEX4_'+key[0]+('_V3.6.3' if key.endswith('toolhead') else '_V2.6.3')+'\n'
        text += ''.join(plan.stock.values())
        if key.endswith('toolhead') and '{% set exits =' not in text:
            text += '\n[gcode_macro _PAUSE_RETURN_XY]\ngcode:\n    {% set exits = [] %}\n'
        return plan,text

    def test_preserve_and_verify_all_profiles(self):
        for model in 'MLW':
            for variant in ('standard','toolhead'):
                p, text = self.fixture(model+variant)
                for n in range(4):
                    y = 248.5-70*n
                    tool = 'T'+str(n+1)
                    p.values[tool,'dock_59_y'] = y+.125
                    p.values[tool,'dock_01_f'] = 24000.
                    p.values[tool,'dock_63_f'] = 2000.
                    p.values[tool,'park_07_f'] = 1800.
                    p.values[tool,'park_09_x'] -= .125
                    p.values[tool,'dock_11_y'] += .25
                p.path.write_bytes(p.serialize())
                p = Motion(self.home,self.assets,p.key,text)
                changes = {self.home/'flex_xy151/route_pins.py':b''}
                result = p.render(text,changes)
                p.bind(changes)
                for n in range(4):
                    t = 'T'+str(n+1)
                    y = 248.625-70*n
                    low = (236.75 if variant=='toolhead' else 238.25)-70*n
                    for name in ('DOCK_TOOL_'+str(n),'Prime_Calibrate_'+str(n),'_TOOL_RETRY_DOCK_XY_'+t):
                        b = v.section(result,'gcode_macro '+name)[0]
                        self.assertIn('Y'+str(y)+' ', b)
                        self.assertIn('Y'+str(low)+' ', b)
                    park = v.section(result,'gcode_macro _TOOL_RETRY_PARK_XY_'+t)[0]
                    meta = ast.literal_eval(park.split('variable_park_exit: ')[1].splitlines()[0])
                    self.assertEqual(meta[1],(low,1800))
                    self.assertEqual(meta[-1][0],p.ends[t][-1])
                    self.assertEqual(p.service(t),(24000,6000,(2000,700,5000)))
                    self.assertIn('Y'+str(low)+' ',v.section(result,'gcode_macro PARK_'+str(n))[0])
                    if variant=='toolhead':
                        self.assertIn(str((p.ends[t][-1],low)),result)

    def test_bad_and_conflicting_settings(self):
        for model in 'MLW':
            for variant in ('standard','toolhead'):
                p,text = self.fixture(model+variant)
                for k,bad in [('dock_01_f',30001.),('dock_59_y',253.),('dock_11_y',0.),
                              ('dock_07_f',801.),('dock_64_f',0.),('dock_63_x',p.ends['T1'][0])]:
                    orig = p.values['T1',k]
                    p.values['T1',k] = bad
                    p.path.write_bytes(p.serialize())
                    with self.assertRaises(ValueError):
                        Motion(self.home,self.assets,p.key,text)
                    p.values['T1',k] = orig
                for bad in (b'',p.serialize().replace(b'= 248.5',b'= NaN',1),
                            p.serialize()+b'\n[gcode_macro EXTRA]\ngcode: M112\n'):
                    p.path.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        Motion(self.home,self.assets,p.key,text)
                p.path.write_bytes(p.serialize().replace(b'= 248.5',b'= 248.6',1))
                d=v.section(text,'gcode_macro DOCK_TOOL_0')[0]
                q=Motion(self.home,self.assets,p.key,text.replace(d,d.replace('Y248.5 F6000','Y248.7 F6000')))
                self.assertIn(b'= 248.6',q.serialize())
                b=v.section(text,'gcode_macro _TOOL_RETRY_DOCK_XY_T1')[0]
                with self.assertRaises(ValueError):
                    p.render(text.replace(b,b.replace('gcode:\n','gcode:\n    M112\n')),{})

    def test_manual_feed_cap(self):
        p,text = self.fixture('Wtoolhead')
        p.values['T1','dock_01_f']=22000.
        p.path.write_bytes(p.serialize())
        p=Motion(self.home,self.assets,p.key,text)
        result=p.render(text,{})
        from jinja2 import Environment, StrictUndefined
        env=Environment(variable_start_string='{',variable_end_string='}',undefined=StrictUndefined)
        body=v.section(result,'gcode_macro _TOOL_RETRY_DOCK_XY_T1')[0]
        tpl=env.from_string(next(line for line in body.splitlines() if 'APPROACH_F' in line))
        for params,feed in [({},2400),({'APPROACH_F':30000},22000),({'RECOVERY':1},22000),({'APPROACH_F':6000},6000)]:
            self.assertTrue(tpl.render(params=params).endswith(' F'+str(feed)))

    def test_named_fields_and_numbered_migration(self):
        for model in 'MLW':
            for variant in ('standard','toolhead'):
                p,text = self.fixture(model+variant)
                new = p.serialize()
                old = v.LegacyPositions.serialize(p)
                self.assertEqual(p.parse(new.decode()),p.defaults)
                self.assertEqual(p.parse(old.decode()),p.defaults)
                for entry in (b'prime_y = 248.5', b'manual_dock_exit_speed = 15000',
                              b'dock_approach_speed = 30000', b'park_exit_x = '):
                    self.assertIn(entry,new)
                p.path.write_bytes(old.replace(b'dock_59_y = 248.5',b'dock_59_y = 248.625'))
                q = Motion(self.home,self.assets,p.key,text)
                changes = {}
                q.render(text,changes)
                self.assertIn(b'prime_y = 248.625',changes[p.path])
                with self.assertRaises(ValueError):
                    p.parse(new.decode().replace('prime_y = 248.5','prime_y = 248.5\ndock_59_y = 248.6'))

    def test_restart_without_reinstall(self):
        import runpy
        from rack_motion import parse_sections
        from unittest.mock import Mock
        p,text = self.fixture('Wtoolhead')
        header = self.cfg/'printer.cfg'
        base = self.cfg/'printer_base.cfg'
        changes = {header:b'[include printer_base.cfg]\n',
                   self.home/'flex_xy151/route_pins.py':b'PINS = {}\nAUX_PINS = {}\n'}
        changes[base] = p.render(text,changes).encode()
        p.bind(changes)
        for path,data in changes.items():
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_bytes(data)
        extra = self.home/'klipper/klippy/extras/lugo_motion.py'
        module = runpy.run_path(str(extra))
        cfg = Mock(error=ValueError)
        cfg.get_printer().lookup_object.side_effect = lambda n,*a: Mock() if n=='configfile' else None
        def boot():
            cfg.fileconfig = parse_sections(base.read_text(encoding='utf8'))
            return module['load_config'](cfg).get_status(0)
        before = boot()
        src = p.path.read_bytes()
        p.path.write_bytes(src.replace(b'prime_y = 248.5',b'prime_y = 248.625')
                           .replace(b'dock_exit_first_speed = 3000',b'dock_exit_first_speed = 1900'))
        after = boot()
        self.assertNotEqual(before['generation'],after['generation'])
        self.assertIn('Y248.625 ',cfg.fileconfig['gcode_macro DOCK_TOOL_0']['gcode'])
        self.assertEqual(module['preview'](extra)[2]['limits']['T1'][2][0],1900)
        self.assertEqual(base.read_bytes(),changes[base])
        p.path.write_bytes(src)
        # Only the profile controls travel, even with the default values.
        base.write_bytes(changes[base].replace(b'Y248.5 F6000',b'Y248.85 F5400')
                         .replace(b'DOCKING T1.', b'Local message T1.'))
        self.assertIn(b'Y248.85',base.read_bytes())
        restored = boot()
        body = cfg.fileconfig['gcode_macro DOCK_TOOL_0']['gcode']
        self.assertIn('Y248.5 F6000',body)
        self.assertNotIn('Y248.85',body)
        if b'DOCKING T1.' in changes[base]:
            self.assertIn('Local message T1.',body)
        base.write_bytes(changes[base])
        self.assertEqual(before['generation'],restored['generation'])
        self.assertNotEqual(before['session'],restored['session'])
        for broken in [src.replace(b'prime_y = 248.5',b'prime_y = 999'),src+b'\n[unknown]\n']:
            p.path.write_bytes(broken)
            with self.assertLogs(level='ERROR'), self.assertRaises(ValueError):
                boot()
        p.path.write_bytes(src)
        extra.with_suffix('.json').write_bytes(b'{}')
        with self.assertLogs(level='ERROR'), self.assertRaises(ValueError):
            boot()

    def test_grouped_roles(self):
        for lang,word in [('ko','프라임'),('en','Prime'),('jp','プライム'),
                          ('zh_CN','预挤出'),('zh_TW','預擠出'),('es','cebado')]:
            (self.cfg/'KlipperScreen.conf').write_text('language: '+lang,encoding='utf8')
            plan,_ = self.fixture('Wtoolhead')
            raw = plan.serialize().decode()
            self.assertEqual(plan.parse(raw),plan.defaults)
            self.assertIn(word,raw)
            self.assertEqual(raw.count('  # '), 8)
            self.assertEqual(raw.count('  3/3'), 4)
            self.assertLess(raw.index('dock_03_y'),raw.index('dock_contact_x'))
            self.assertLess(raw.index('dock_58_y'),raw.index('prime_y ='))
            self.assertLess(raw.index('prime_y ='),raw.index('park_approach_x'))

    def test_staged_profile_never_approves_rounded_import(self):
        import rack_motion as rack
        p, text = self.fixture('Wtoolhead')
        block = next(m[0] for m in rack.DOCK_BLOCK.finditer(text)
                     if m[1]=='Prime_Calibrate_1')
        edited = text.replace(block,block.replace('X367.5 ', 'X367.55555 ',1))
        for existing in (False, True):
            if existing:
                p.path.write_bytes(p.serialize())
            q = Motion(self.home,self.assets,p.key,edited,staging=True)
            if existing:
                self.assertFalse(q.pending_values)
                self.assertNotIn(b'367.55555',q.serialize())
                continue
            self.assertTrue(q.pending_values)
            changes = {}
            q.render(text,changes)
            self.assertIn(b'prime_x = 367.55555',changes[p.path])
            p.path.write_bytes(changes[p.path])
            with self.assertRaisesRegex(rack.MotionRangeError,'T2.prime_x'):
                Motion(self.home,self.assets,p.key,'')
        with self.assertRaises(ValueError):
            p.numeric('367.5000000000000001', ('T2','dock_60_x'))

    def test_staging_limits_are_not_syntax_exceptions(self):
        p, text = self.fixture('Wtoolhead')
        for bad in (b'NaN',b'1e3',b'300\n[gcode_macro EXTRA]'):
            p.path.write_bytes(p.serialize().replace(b'248.5',bad,1))
            with self.assertRaises(ValueError):
                Motion(self.home,self.assets,p.key,text,staging=True)
