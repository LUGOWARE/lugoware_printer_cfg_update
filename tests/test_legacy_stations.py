import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1]/'maintenance'/'toolhead_variant'
sys.path.insert(0,str(ASSETS.parent))
import install_toolhead_variant as v
import install_xy as xy


class LegacyStations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        cfg = self.home/'printer_data/config'
        cfg.mkdir(parents=True)
        self.path = cfg/'tool_position.cfg'
        db = json.loads((ASSETS/'dock_retry_paths.json').read_bytes())['installed_stock']
        self.stock = '# FLEX4_W_V2.6.3\n# LUGOWARE_W_LEGACY\n'+''.join(
            db['blocks'][h] for h in db['profiles']['Wlegacy'].values())

    def make(self, source):
        return v.LegacyPositions(self.home,source,ASSETS)

    def change(self, text, name, old, new):
        block = v.section(text,'gcode_macro '+name)[0]
        self.assertIn(old,block)
        return text.replace(block,block.replace(old,new,1),1)

    def test_stock_remains_exact_and_repeats(self):
        plan = self.make(self.stock)
        changes = {}
        self.assertEqual(plan.render(self.stock,changes),self.stock)
        self.assertEqual(plan.pins,xy.LEGACY_PINS)
        self.path.write_bytes(changes[self.path])
        changes.clear()
        self.assertEqual(self.make('').render(self.stock,changes),self.stock)
        self.assertFalse(changes)

    def test_exit_and_retry(self):
        for i in range(4):
            s = self.change(self.stock,'DOCK_TOOL_'+str(i),'X366 F3000','X365.75 F3000')
            s = self.change(s,'PARK_TOOL_'+str(i),'X334 F10000','X333.75 F10000')
            s = self.change(s,'DOCK_TOOL_'+str(i),'X357 F6000','X357.2 F1234')
            p = self.make(s)
            out = p.render(self.stock,{})
            self.assertNotIn('F1234',out)
            self.assertEqual(p.ends['T%d'%(i+1)],(367.5,(365.75,361.,334.5),333.75))
            self.assertEqual(out.count('EXIT_X=365.75'),1)
            self.assertEqual(out.count('X357.2 '),4)
            self.assertEqual(out.count('X333.75 '),4)
            self.assertEqual(sum(p.pins[k]!=h for k,h in xy.LEGACY_PINS.items()),2)

    def test_no_foreign_profile(self):
        for tag in ('M','L','W'):
            source=self.stock.replace('# LUGOWARE_W_LEGACY','').replace('FLEX4_W','FLEX4_'+tag).replace('X357 ','X358 ')
            self.assertEqual(self.make(source).render(self.stock,{}),self.stock)

    def test_not_executable(self):
        s=self.change(self.stock,'DOCK_TOOL_0','X357 F6000','X357.1 F6000\n    M112')
        self.assertNotIn('M112',self.make(s).render(self.stock,{}))
        for value in ('nan','-12','1e309','{params.X}','357.1 X357.2','390'):
            with self.assertRaises(ValueError):
                self.make(self.change(self.stock,'DOCK_TOOL_0','X357 F6000','X'+value+' F6000'))

    def test_changed_factory_template_not_approved(self):
        altered=self.change(self.stock,'_TOOL_RETRY_DOCK_XY_T2','G1 X357','M112\n    G1 X357')
        with self.assertRaises(ValueError):
            self.make(self.stock).render(altered,{})

    def test_conflicting_routes(self):
        s=self.change(self.stock,'DOCK_TOOL_0','X357 ','X358 ')
        with self.assertRaises(ValueError):
            self.make(self.change(s,'DOCK_0','X357 ','X357.5 '))

    def test_corrupt_position_data(self):
        saved=self.make(self.stock).serialize()
        for raw in (b'',saved[:500],saved+saved,saved+b'\ncustom = M112',saved.replace(b' = 357 ',b' = inf ',1)):
            self.assertNotEqual(raw,saved)
            self.path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.make(self.stock)
            self.assertEqual(self.path.read_bytes(),raw)

    def test_restore_on_failed_activation(self):
        changes={}
        self.make(self.stock).render(self.stock,changes)
        backup=self.home/'backup'
        v.commit(changes,backup)
        self.assertTrue(self.path.is_file())
        v.restore(backup)
        self.assertFalse(self.path.exists())

    def test_backup_source(self):
        for name,folder in [('BACKUP_DIR','config'),('LUGOWARE_COMPANY_BACKUP','profile-original/printer_data/config')]:
            backup = self.home/'lugoware_backups'/('company-'+name)
            (backup/folder).mkdir(parents=True)
            (backup/folder/'printer_base.cfg').write_bytes(self.stock.encode())
            with patch.dict('os.environ',{name:str(backup)},clear=True):
                self.assertEqual(v.dock_previous(self.home,''),self.stock)

    def test_saved_language(self):
        screen = self.path.with_name('KlipperScreen.conf')
        for code, expected in [('ko','도킹'),('en','Check'),('jp','着脱'),('ja','着脱'),
                               ('zh_CN','请'),('zh_TW','請'),('es','Compruebe')]:
            screen.write_bytes(('language: en\n#~# language = '+code).encode())
            self.assertIn(expected,v.station_error(self.home))
