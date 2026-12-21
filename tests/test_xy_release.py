import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os

M = Path(__file__).resolve().parents[1]/'maintenance'
sys.path.insert(0,str(M))
import install_toolhead_variant as variant

def drivers():
    return ''.join(f'[tmc5160 stepper_{a}]\ncs_pin: {p}\nspi_software_sclk_pin: PB13\nspi_software_mosi_pin: PB15\nspi_software_miso_pin: PB14\nrun_current: 2\nhold_current: 1\nsense_resistor: 0.033\nstealthchop_threshold: 99999\ndriver_PWM_OFS: 30\n'
                   for a,p in zip('xy',('PC2','PB2'))) + '[tmc2209 extruder]\nrun_current: 0.7\n'

class XYRelease(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h=Path(tmp.name)
        self.cfg=self.h/'printer_data/config'
        self.cfg.mkdir(parents=True)
        self.base=self.cfg/'printer_base.cfg'
        self.header=self.cfg/'printer.cfg'
        self.header.write_text('[include printer_base.cfg]\n[include printer_custom.cfg]\n#*# <---------------------- SAVE_CONFIG ---------------------->\n#*# x\n')
        self.custom=self.cfg/'printer_custom.cfg'
        self.custom.write_text('')
        self.base.write_text(drivers())
        self.root=self.h/'flex_xy151'
        self.root.mkdir()
        self.record=self.root/'xy_motor_calibration_shared.json'

    def plan(self,model='W',aux=True):
        from install_xy import integrate
        changes={}
        integrate(self.h,changes,model,aux)
        return changes
    def test_first_and_repeat(self):
        changes=self.plan()
        self.assertNotIn(self.record,changes)
        variant.commit(changes,self.h/'backup')
        b=self.base.read_text()
        for line in ('run_current: 2.5','hold_current: 1.5','driver_SGT: 2'):
            self.assertEqual(b.count(line),2)
        self.assertIn('cs_pin: PC2',b)
        self.assertIn('run_current: 0.7',b)
        self.assertNotIn('driver_PWM',b)
        self.assertNotIn('stealthchop_threshold',b)
        self.assertEqual(self.header.read_text().count('[flex_xy_guard]'),1)
        self.assertTrue(self.header.read_text().endswith('#*# x\n'))
        self.record.write_bytes(b'{"unchanged":true}')
        changed=b.replace('run_current: 2.5','run_current: 1.5').replace('hold_current: 1.5','hold_current: 0.75')
        self.base.write_text(changed)
        variant.commit(self.plan(),self.h/'again')
        self.assertEqual(changed,self.base.read_text())
        self.assertEqual(self.record.read_bytes(),b'{"unchanged":true}')
        variant.restore(self.h/'backup')
        self.assertEqual(self.base.read_text(),drivers())
        self.assertIn(self.base,self.plan())
    def test_both_or_neither(self):
        for b in (drivers().replace('tmc5160','tmc2209',1), drivers().replace('0.033','0.051'),drivers().replace('stepper_x','stepper_y')):
            self.base.write_text(b)
            with self.assertRaisesRegex(ValueError,"XY"):self.plan()
    def test_rollback(self):
        changes=self.plan()
        def interrupt(src,dest):
            if dest==self.header:raise OSError('interrupted')
            replace(src,dest)
        replace=os.replace
        with patch.object(os,'replace',side_effect=interrupt),self.assertRaises(OSError):
            variant.commit(changes,self.h/'backup')
        self.assertEqual(self.base.read_text(),drivers())
        self.assertIn(self.base,self.plan())
    def test_marker_loss_keeps_axis_currents_and_rebuilds_files(self):
        import install_xy as xy
        variant.commit(self.plan(),self.h/'initial')
        (self.h/xy.MARK).unlink()
        (self.root/'xy151.py').unlink()
        (self.h/'klipper/klippy/extras/flex_xy_guard.py').unlink()
        self.record.write_bytes(b'untouched')
        tuned=self.base.read_text().replace('run_current: 2.5','run_current: 1.5',1).replace('hold_current: 1.5','hold_current: 1.0',1)
        self.base.write_text(tuned)
        variant.commit(self.plan(),self.h/'repair')
        self.assertEqual(self.base.read_text(),tuned)
        self.assertEqual(self.record.read_bytes(),b'untouched')
        for f in (self.h/xy.MARK,self.root/'xy151.py',self.h/'klipper/klippy/extras/flex_xy_guard.py'):
            self.assertTrue(f.is_file())
        self.assertEqual(self.header.read_text().count('[flex_xy_guard]'),1)

    def test_record_only_preserves_currents_through_company_finish(self):
        import install_xy as xy
        import json
        self.record.write_bytes(b'old-profile')
        self.base.write_text(drivers().replace('run_current: 2','run_current: 1.5'))
        bk=self.h/'company'
        folder=bk/'profile-original'
        folder.mkdir(parents=True)
        (folder/'files.json').write_text('[]')
        xy.company_snapshot(self.h,bk)
        variant.commit(self.plan(),self.h/'apply')
        xy.company_currents(self.h,bk)
        self.assertEqual(self.base.read_text().count('run_current: 1.5'),2)
        self.assertEqual(self.base.read_text().count('hold_current: 1\n'),2)
        self.assertEqual(self.record.read_bytes(),b'old-profile')
        self.assertNotIn('stealthchop_threshold',self.base.read_text())

    def test_existing_marker_repairs_legacy_and_missing_options(self):
        import install_xy as xy
        marker=self.h/xy.MARK
        marker.parent.mkdir(parents=True)
        marker.write_bytes(b'1\n')
        self.base.write_text(drivers().replace('hold_current: 1\n','').replace('driver_PWM_OFS: 30','driver_SGT: 6'))
        variant.commit(self.plan(),self.h/'repair')
        t=self.base.read_text()
        self.assertEqual(t.count('driver_TBL: 1'),2)
        self.assertEqual(t.count('driver_SGT: 6'),2)
        self.assertNotIn('stealthchop_threshold',t)
        self.assertNotIn('hold_current:',t)
        self.assertEqual(t.count('run_current: 2\n'),2)
        self.assertNotIn(self.base,self.plan())

    def test_old_managed_options_are_replaceable(self):
        self.base.write_text(drivers().replace('driver_PWM_OFS: 30','driver_PWM_OFS: 30\ndriver_PWM_OFS: 31'))
        self.assertIn(self.base,self.plan())
        self.assertNotIn(b'driver_PWM_OFS',self.plan()[self.base])

    def test_model_from_released_header(self):
        template=''.join('['+k+']\n' for k in variant.HEADER_ORDER)+'model: W\n'
        self.assertEqual(variant.header_layout('# old header','toolhead',template)[1],'W')

    def test_duplicate_cs_blocked_before_install(self):
        import install_xy as xy
        self.base.write_text(drivers().replace('cs_pin: PC2','cs_pin: PB2'))
        with self.assertRaisesRegex(ValueError,'XY'):
            xy.preflight(self.h)
        with self.assertRaisesRegex(ValueError,'XY'):
            self.plan()

    def test_no_driver_omission_on_legacy_header(self):
        with self.assertRaisesRegex(ValueError,'model'):
            self.plan(None)

    def test_new_install_with_missing_current_but_known_hardware(self):
        self.base.write_text(drivers().replace('run_current: 2\n',''))
        self.assertEqual(self.plan()[self.base].count(b'run_current: 2.5'),2)
        self.record.touch()
        with self.assertRaisesRegex(ValueError,'XY'):
            self.plan()

    def test_preflight_retains_guard_history_before_header_replacement(self):
        import install_xy as xy
        backup=self.h/'backup'
        backup.mkdir()
        previous=self.header.read_text()
        self.header.write_text('[flex_xy_guard]\n'+previous)
        with patch.dict(os.environ,BACKUP_DIR=str(backup)):
            xy.preflight(self.h)
            self.header.write_text(previous)
            self.assertEqual(self.plan()[self.base].count(b'run_current: 2\n'),2)

    def test_models(self):
        for model in 'MLW':
            for aux in (True,False):
                c=self.plan(model,aux)
                for p in ('flex_xy_guard','flex_pause17','flex_slip_verify','flex_load_protection','lugo_motor_monitor'):
                    self.assertIn(self.h/f'klipper/klippy/extras/{p}.py',c)
                self.assertNotIn(b'192.168.',c[self.root/'xy_policy.py'])
                self.assertIn(model.encode(),c[self.root/'xy_unit.py'])
                for p,data in c.items():
                    if p.suffix=='.py':compile(data,str(p),'exec')
    def test_active_calibration(self):
        (self.root/'restore_required.json').write_text('{}')
        with self.assertRaises(ValueError):self.plan()

    def test_nested_custom_override(self):
        self.custom.write_text('[include nested.cfg]\n')
        (self.cfg/'nested.cfg').write_text('[tmc5160 stepper_y]\nrun_current: 1.5\n')
        with self.assertRaises(ValueError): self.plan()
    def test_bootstrap_assets(self):
        from install_xy import bootstrap_files
        sources=dict(bootstrap_files(M))
        for f in ('toolhead_variant/xy/common/xy151.py','toolhead_variant/xy/compact/device.py',
                  'toolhead_variant/xy/wide/xy_paths.py','design3/manifest.json','design3/panels/xy151_panel.py',
                  'paused_tool_service/paused_tool_service.py','panels/runtime/ks_includes/lugo_tool_cards.py'):
            self.assertTrue(sources[f].is_file())
    def test_monitor_thresholds(self):
        import importlib
        with patch.object(sys,'path',[str(M/'toolhead_variant/xy'),*sys.path]):
            guard=importlib.import_module('extras.flex_xy_guard')
        e=guard.Evidence()
        self.assertEqual(e.feed('X',1,0,0x10080,50),'normal')
        self.assertEqual(e.feed('X',1,0,0x1010000,None),'excluded')
        self.assertEqual([e.feed('Y',1,i*.02,0x1010000,50) for i in range(3)],['warning','warning','trip'])
        self.assertEqual(e.feed('Y',2,.06,0x1010000,50),'warning')
    def test_retention(self):
        from datetime import datetime,timedelta
        with patch.object(sys,'path',[str(M/'toolhead_variant/xy'),*sys.path]):
            from extras.lugo_motor_monitor import DailyLog
        log=DailyLog(self.h)
        for day in range(10):
            log.write(datetime(2026,12,27)+timedelta(days=day),{'sample':day})
        self.assertEqual(len(list(self.h.glob('*.log'))),5)
        self.assertTrue((self.h/'lugoware_motor_monitor_2027-01-01.log').exists())
    def test_marker_and_legacy_sensor(self):
        from install_xy import MARK
        changes=self.plan()
        self.assertEqual(list(changes)[-1],self.h/MARK)
        self.assertLess(list(changes).index(self.h/'klipper/klippy/extras/flex_xy_guard.py'),list(changes).index(self.header))
        self.assertNotIn(self.root/'fault.json',changes)
    def test_invalid_context(self):
        with self.assertRaisesRegex(ValueError,'model'):self.plan('unknown')
        self.base.write_text(drivers().replace('run_current: 2','run_current: inf'))
        with self.assertRaisesRegex(ValueError,"XY"):self.plan()
    def test_partial_packages(self):
        import install_xy
        with patch.object(install_xy,'ASSETS',self.h/'empty'),self.assertRaises((OSError,ValueError)):
            self.plan()
        self.assertEqual(self.base.read_text(),drivers())
    def test_sgt_already_tuned(self):
        self.base.write_text(drivers().replace('driver_PWM_OFS: 30','driver_SGT: 4').replace('stealthchop_threshold: 99999','driver_TBL: 1'))
        self.assertEqual(self.plan()[self.base].count(b'driver_SGT: 4'),2)
    def test_nested_override_after_marker(self):
        variant.commit(self.plan(),self.h/'backup')
        self.custom.write_text('[tmc5160 stepper_y]\nrun_current: 1.5\n')
        self.assertNotIn(self.base,self.plan())
        self.base.write_text('')
        with self.assertRaises(ValueError):self.plan()

    def test_reload_after_update(self):
        import json
        from unittest.mock import Mock
        from types import SimpleNamespace as NS
        import importlib.util
        import install_xy
        spec=importlib.util.spec_from_file_location('xy_monitor',M/'toolhead_variant/xy/extras/flex_xy_guard.py')
        guard=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,flex_pause17=Mock(),flex_slip_verify=Mock(),load_protection=Mock()):
            spec.loader.exec_module(guard)
        guard.ROOT=self.root
        settings={k:{} for k in guard.NAMES}
        data=dict(schema=1,policy=2,scope='T1-T4',source_tool='T1',
                  complex_observations={str(n):{} for n in range(8)},
                  fingerprint=guard.digest(['XY_SHARED',2,settings]),sgt={'X':3,'Y':5},
                  limits={'XY/%s/%+d'%(a,v*s):dict(floor=10,median=100,validation=8,train=24)
                          for a in 'XY' for v in guard.DENSE for s in (-1,1)},speed_grid=guard.DENSE)
        data['checksum']=guard.digest(data)
        raw=json.dumps(data).encode()
        self.record.write_bytes(raw)
        for model in 'MLW':
            for aux in [False,True]:
                variant.commit(self.plan(model,aux),self.h/('first'+model+str(aux)))
                before=self.base.read_bytes()
                backup=self.h/('again'+model+str(aux))
                (backup/'profile-original').mkdir(parents=True)
                (backup/'profile-original/files.json').write_text('[]')
                install_xy.company_snapshot(self.h,backup)
                variant.commit(self.plan(model,aux),backup/'apply')
                install_xy.company_currents(self.h,backup)
                self.assertEqual(self.base.read_bytes(),before)
                self.assertEqual(self.record.read_bytes(),raw)
                live={'X':2,'Y':2}
                def command(s):
                    live[s.split('stepper_')[1][0].upper()]=int(s.split('VALUE=')[1])
                state=dict(print_stats=dict(state='printing'),configfile=dict(settings=settings),
                           pause_resume=dict(is_paused=False),idle_timeout=dict(state='Ready'))
                drivers={a:NS(fields=NS(get_field=lambda k,a=a:live[a] if k=='sgt' else 0)) for a in live}
                g=Mock(version=None,info={},drivers=drivers,status=lambda k,t:state[k])
                g.p.lookup_object.return_value.run_script.side_effect=command
                guard.Guard.refresh(g,1.)
                self.assertEqual(live,{'X':2,'Y':2})
                state['print_stats']['state']='standby'
                guard.Guard.refresh(g,2.)
                self.assertEqual(live,data['sgt'])
                self.assertEqual(g.info['groups'],48)
        settings['stepper_x']['microsteps']=32
        with self.assertRaisesRegex(ValueError,'configuration mismatch'):
            guard.validate(data,settings)
