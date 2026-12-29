import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'maintenance'))
# Only imports are stubbed on Windows. No system operations run in these tests.
if sys.platform == 'win32':
    sys.modules.setdefault('pwd', types.SimpleNamespace())
    sys.modules.setdefault('fcntl', types.SimpleNamespace())
import channel_worker as worker
from install_update_channels import configuration, service_units
from lugoware_updates import UpdateStatus
from install_tool_temperature import install as install_temperature
from install_print_controls import install as install_controls


class ConfigRecoveryTests(unittest.TestCase):
    def test_refresh_includes_all_top_level_variant_assets(self):
        import update_root as root
        src = Path(worker.__file__).parent
        copied = {}
        with patch.object(root, 'active_source', return_value=src), patch.object(
                root, 'write_fixed', side_effect=lambda path,data: copied.update({path:data})):
            root.execute(['refresh-worker'], 'system', {})
        self.assertEqual(copied[root.RUNTIME/'rack_motion.py'], (src/'rack_motion.py').read_bytes())
        for f in (src/'toolhead_variant').iterdir():
            if f.is_file() and f.suffix in ('.py','.json','.js','.cfg'):
                self.assertEqual(copied.get(root.RUNTIME/'toolhead_variant'/f.name), f.read_bytes(), f.name)

    def test_reconcile_only_verified_matching_failure(self):
        for variant in ('standard','toolhead'):
            for case in ('success','changed','sensor','paused','queued','running','new_failure',
                         'other_model','other_commit','no_sync','complete','bad_status','missing'):
                with self.subTest(variant=variant, case=case), tempfile.TemporaryDirectory() as t:
                    home = Path(t)
                    state = home/'.local/share/lugoware'
                    state.mkdir(parents=True)
                    status = state/'config-status.json'
                    backup = home/'backup'
                    backup.mkdir()
                    cfg = home/'printer_data/config'
                    cfg.mkdir(parents=True)
                    base = cfg/'printer_base.cfg'
                    base.write_bytes(b'installed')
                    screen = cfg/'KlipperScreen.conf'
                    screen.write_bytes(b'screen')
                    plan = {base:base.read_bytes(),screen:screen.read_bytes()}
                    if variant == 'toolhead':
                        aux = cfg/'toolhead_auxiliary.cfg'
                        aux.write_bytes(b'aux')
                        plan[aux] = b'aux'
                    old = dict(channel='config',state='failed',run_id='123',detail='missing file')
                    if case == 'complete':
                        old['state'] = 'complete'
                    status.write_text(json.dumps(old))
                    if case == 'bad_status':
                        status.write_text('{')
                    if case == 'missing':
                        status.unlink()
                    def read():
                        return status.read_bytes() if status.exists() else None
                    initial = read()
                    sha = 'a'*40
                    if case != 'no_sync':
                        worker.record_config_install(home, backup, 'FLEX4_W', variant, sha, plan, initial)
                    self.assertEqual(read(),initial)
                    if case == 'changed':
                        (aux if variant == 'toolhead' else base).write_bytes(b'changed')
                    if case == 'sensor':
                        (state/'sensor-pending.json').touch()
                    if case in ('queued','running','new_failure'):
                        status.write_text(json.dumps(dict(old,run_id='456',state='failed' if case=='new_failure' else case)))
                    before = read()
                    with patch.object(worker.fcntl,'flock',create=True), patch.object(worker.fcntl,'LOCK_EX',2,create=True), patch.object(worker,'request',return_value={'state':'shutdown' if case=='paused' else 'ready'}), patch.object(
                            worker,'selected_variant',return_value=variant), patch.object(worker.subprocess,'check_output',
                            side_effect=['FLEX4_M' if case=='other_model' else 'FLEX4_W','b'*40 if case=='other_commit' else sha,'']):
                        worker.reconcile_config(home, backup)
                    if case == 'success':
                        result = json.loads(read())
                        self.assertEqual(result['state'],'complete')
                        self.assertEqual(result['detail'],sha)
                        self.assertEqual((backup/'previous-config-status.json').read_bytes(),initial)
                    else:
                        self.assertEqual(read(),before)


class ChannelTests(unittest.TestCase):
    def test_config_entries_are_idempotent_and_preserve_other_sections(self):
        old = '[server]\nhost: 0.0.0.0\n[update_manager lugoware_config]\ntype: git_repo\n[other]\nvalue: yes\n'
        result = configuration(old, 'FLEX4_W')
        self.assertEqual(result, configuration(result, 'FLEX4_W'))
        self.assertIn('[other]\nvalue: yes', result)
        self.assertEqual(result.count('[update_manager lugoware_config]'), 1)
        self.assertEqual(result.count('[update_manager lugoware_system]'), 1)
        self.assertIn('primary_branch: FLEX4_W', result)
        self.assertIn('primary_branch: main', result)
        self.assertNotIn('managed_services: klipper', result)

    def test_trigger_does_not_restart_running_worker(self):
        units = service_units('biqu', Path('/home/biqu'), 'system')
        self.assertIn('start --no-block', units['lugoware_system.service'])
        self.assertNotIn('restart ', units['lugoware_system.service'])
        self.assertIn('User=biqu', units['lugoware-system-worker.service'])
        self.assertIn('Restart=no', units['lugoware-system-worker.service'])

    def fixture(self, root):
        home, repo, backup = [root / n for n in ('home', 'repo', 'backup')]
        target = home / 'printer_data/config'
        for p in (target, repo, backup): p.mkdir(parents=True)
        for name, value in {'printer_base.cfg': 'old', 'KlipperScreen.conf': '[main]\nlanguage: ko\n',
                            'printer.cfg': '#*# z_offset = 0.543', 'printer_custom.cfg': 'custom',
                            'crowsnest.conf': 'camera'}.items():
            (target / name).write_text(value)
        (repo / 'printer_base.cfg').write_text('[printer]\nkinematics: cartesian\n')
        (repo / 'KlipperScreen.conf').write_text('[main]\nlanguage: en\n[menu __main test]\nname: Test\n')
        return home, repo, backup, target

    def test_broken_screen_keeps_raw_backup_and_restarts_with_readable_config(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as d:
                home, repo, backup, target = self.fixture(Path(d))
                screen = target / 'KlipperScreen.conf'
                raw = screen.read_bytes() + b'[preheat 60??\nname: \x88\n'
                screen.write_bytes(raw)
                with patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), \
                        patch.object(worker, 'activate_config', side_effect=[RuntimeError('offline'), None]
                                     if fail else [None]):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, 'previous files restored'):
                            worker.apply_config(repo, home, backup)
                    else:
                        worker.apply_config(repo, home, backup)
                self.assertEqual((backup / screen.name).read_bytes(), raw)
                text = screen.read_text(encoding='utf-8')
                self.assertIn('language: ko', text)
                self.assertEqual('name: Test' in text, not fail)
                self.assertNotIn('60??', text)

    def test_config_only_changes_two_files_and_keeps_language(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            with patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), patch.object(worker.subprocess, 'run'):
                worker.apply_config(repo, home, backup)
            for name in ('printer.cfg', 'printer_custom.cfg', 'crowsnest.conf'):
                self.assertEqual((target / name).read_bytes(), before[name])
            self.assertIn('language: ko', (target / 'KlipperScreen.conf').read_text())
            self.assertEqual((backup / 'printer_base.cfg').read_bytes(), b'old')

    def test_installed_profile_selects_its_own_base_and_supports_older_releases(self):
        for variant, available, expected in (('standard', True, 'standard'),
                                             ('toolhead', True, 'auxiliary'),
                                             ('toolhead', False, 'standard')):
            with self.subTest(variant=variant, available=available), tempfile.TemporaryDirectory() as d:
                home, repo, backup, target = self.fixture(Path(d))
                (repo / 'printer_base.cfg').write_text('# standard\n[printer]\nkinematics: cartesian\n')
                (repo / 'printer_header.cfg').write_text('standard header')
                if available:
                    (repo / 'printer_header_toolhead.cfg').write_text('auxiliary header')
                    (repo / 'printer_base_toolhead.cfg').write_text('# auxiliary\n[printer]\nkinematics: cartesian\n')
                if available:
                    (repo / 'KlipperScreen_toolhead.conf').write_text(
                        '[menu __main test]\nname: Auxiliary screen\n')
                    (repo / 'toolhead_auxiliary.cfg').write_text('published auxiliary config')
                with patch.object(worker, 'selected_variant', return_value=variant), \
                        patch.object(worker, 'variant_plan', return_value={}) as plan, \
                        patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), \
                        patch.object(worker, 'activate_config'):
                    worker.apply_config(repo, home, backup)
                self.assertTrue((target / 'printer_base.cfg').read_text().startswith('# ' + expected))
                self.assertEqual(plan.call_args.args[1], variant)
                uses_auxiliary = variant == 'toolhead' and available
                self.assertEqual(plan.call_args.kwargs['auxiliary_override'],
                                 'published auxiliary config' if uses_auxiliary else None)
                self.assertEqual('Auxiliary screen' in (target / 'KlipperScreen.conf').read_text(), uses_auxiliary)
                selected_header = ('standard header' if variant == 'standard' else
                                   'auxiliary header' if available else None)
                self.assertEqual(plan.call_args.kwargs['header_template'], selected_header)

    def test_published_configs_preserve_motor_sensor_calibration_and_screen_settings(self):
        for profile, version in (('standard', '2.4.20'), ('toolhead', '3.1.2')):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as d:
                home, repo, backup, target = self.fixture(Path(d))
                local_header = ('[include printer_base.cfg]\n[include printer_custom.cfg]\n'
                                '[mcu]\nserial: /dev/serial/local-mcu\n'
                                '#*# <---------------------- SAVE_CONFIG ---------------------->\n'
                                '#*# [probe]\n#*# z_offset = 0.543\n'
                                '#*# [bed_mesh default]\n#*# points = 0.1, 0.2\n')
                original_base = ('[extruder]\nsensor_pin: PA1\n'
                                 '[tmc5160 stepper_x]\nrun_current: 2.75\nhold_current: 1.20\n'
                                 '[tmc2209 stepper_z]\nrun_current: 1.25\n')
                incoming = ('[extruder]\nsensor_pin: PB5\n'
                            '[tmc5160 stepper_x]\nrun_current: 1.1\n'
                            '[tmc2209 stepper_z]\nrun_current: 0.8\nhold_current: 0.4\n')
                custom = '# user macros\n[gcode_macro LOCAL_CUSTOM]\ngcode: M400\n'
                saved_screen = '#~# --- Do not edit below this line. This section is auto generated --- #~#\n#~# [main]\n#~# font_size = large\n'
                local_screen = ('[main]\nlanguage: ko\n[printer FLEX4]\nmoonraker_host: 127.0.0.1\n'
                                '[menu __print macros]\nname: Local Macros\nenable: True\n' + saved_screen)
                for name, content in (('printer.cfg', local_header), ('printer_custom.cfg', custom),
                                      ('printer_base.cfg', original_base), ('KlipperScreen.conf', local_screen)):
                    (target / name).write_bytes(content.encode())
                base_name = 'printer_base_toolhead.cfg' if profile == 'toolhead' else 'printer_base.cfg'
                screen_name = 'KlipperScreen_toolhead.conf' if profile == 'toolhead' else 'KlipperScreen.conf'
                (repo / base_name).write_bytes(('# FLEX4_W_V' + version + '\n' + incoming).encode())
                (repo / screen_name).write_bytes(
                    b'[main]\nlanguage: en\n[menu __print macros]\nname: Default Macros\nenable: False\n'
                    b'[menu __main changed]\nname: Release menu\n')
                with patch.object(worker, 'selected_variant', return_value=profile), \
                        patch.object(worker, 'variant_plan', return_value={}), \
                        patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), \
                        patch.object(worker, 'activate_config'):
                    worker.apply_config(repo, home, backup)
                base = (target / 'printer_base.cfg').read_text()
                screen = (target / 'KlipperScreen.conf').read_text()
                self.assertTrue(base.startswith('# FLEX4_W_V' + version))
                self.assertIn('sensor_pin: PA1', base)
                self.assertIn('run_current: 2.75', base)
                self.assertIn('hold_current: 1.20', base)
                self.assertIn('run_current: 1.25', base)
                self.assertNotIn('hold_current: 0.4', base)
                self.assertEqual((target / 'printer.cfg').read_bytes(), local_header.encode())
                self.assertEqual((target / 'printer_custom.cfg').read_bytes(), custom.encode())
                self.assertIn('language: ko', screen)
                self.assertIn('moonraker_host: 127.0.0.1', screen)
                self.assertIn('name: Local Macros\nenable: True', screen)
                self.assertIn('name: Release menu', screen)
                self.assertTrue(screen.endswith(saved_screen))

    def test_validation_failure_does_not_touch_files(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            before = {p.name: p.read_bytes() for p in target.iterdir()}
            with patch.object(worker, 'validate_config', side_effect=ValueError('system first')):
                with self.assertRaises(ValueError): worker.apply_config(repo, home, backup)
            self.assertEqual(before, {p.name: p.read_bytes() for p in target.iterdir()})

    def test_printing_blocks_writes_and_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            with patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle', side_effect=SystemExit('printing')), patch.object(worker.subprocess, 'run') as run:
                with self.assertRaises(SystemExit): worker.apply_config(repo, home, backup)
                run.assert_not_called()
            self.assertEqual((target / 'printer_base.cfg').read_text(), 'old')

    def test_write_failure_restores_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            import install_toolhead_variant as variants
            original = variants.os.replace
            count = 0
            def fail_second(path, data):
                nonlocal count
                count += 1
                if count == 2: raise OSError('disk failure')
                original(path, data)
            with patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), patch.object(variants.os, 'replace', side_effect=fail_second), patch.object(worker.subprocess, 'run') as run:
                with self.assertRaises(OSError): worker.apply_config(repo, home, backup)
                run.assert_not_called()
            self.assertEqual((target / 'printer_base.cfg').read_text(), 'old')
            self.assertEqual((target / 'KlipperScreen.conf').read_text(), '[main]\nlanguage: ko\n')

    def test_missing_backend_command_blocks_config(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            extras = home / 'klipper/klippy/extras'
            extras.mkdir(parents=True)
            for name in ('fast_cancel.py', 'lugo_tool_temperature.py'):
                (extras / name).write_text('')
            with patch.object(worker, 'macros'):
                with self.assertRaisesRegex(ValueError, 'system first'):
                    worker.validate_config('[gcode_macro TEST]\ngcode:\n  FAST_CANCEL_NEW_FEATURE\n', '', home)

    def test_activation_failure_restores_config_and_optional_variant_files(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            old = {p.name: p.read_bytes() for p in target.iterdir()}
            optional = target / 'toolhead_auxiliary.cfg'
            calls = []

            def activate():
                calls.append((optional.exists(), (target / 'printer_base.cfg').read_bytes()))
                if len(calls) == 1:
                    raise SystemExit('Klipper did not become ready')

            with patch.object(worker, 'variant_plan', return_value={optional: b'new'}), \
                    patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), \
                    patch.object(worker, 'activate_config', side_effect=activate):
                with self.assertRaisesRegex(RuntimeError, 'previous files restored and services ready'):
                    worker.apply_config(repo, home, backup)
            self.assertTrue(calls[0][0])
            self.assertEqual(calls[1], (False, b'old'))
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, old)

    def test_activation_reports_failed_restart_after_restoration(self):
        with tempfile.TemporaryDirectory() as d:
            home, repo, backup, target = self.fixture(Path(d))
            with patch.object(worker, 'validate_config'), patch.object(worker, 'check_idle'), \
                    patch.object(worker, 'activate_config',
                                 side_effect=[OSError('restart failed'), OSError('service offline')]):
                with self.assertRaisesRegex(RuntimeError, 'automatic recovery did not finish.*service offline'):
                    worker.apply_config(repo, home, backup)
            self.assertEqual((target / 'printer_base.cfg').read_bytes(), b'old')

    def test_waits_for_moonraker_lock_release(self):
        with patch.object(worker, 'request', side_effect=[{'busy': True}, {'busy': False}]), patch.object(worker.time, 'sleep') as sleep:
            worker.wait_manager()
            sleep.assert_called_once_with(2)

    def test_config_waits_for_system_and_rejects_failed_system(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            path = folder / 'system-status.json'
            path.write_text('{"state":"running"}')
            with patch.object(worker.time, 'sleep', side_effect=lambda _: path.write_text('{"state":"complete"}')):
                worker.wait_system(folder)
            path.write_text('{"state":"failed"}')
            with self.assertRaisesRegex(RuntimeError, 'lugoware_system'):
                worker.wait_system(folder)

    def test_system_temperature_installer_preserves_screen_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cfg, screen, klipper, backup = [root / n for n in ('config', 'screen', 'klipper', 'backup')]
            cfg.mkdir(); (screen / 'panels').mkdir(parents=True); (klipper / 'klippy/extras').mkdir(parents=True)
            (cfg / 'KlipperScreen.conf').write_text('[main]\nlanguage: ko\n')
            (cfg / 'printer.cfg').write_text('[lugo_tool_temperature]\n')
            (screen / 'panels/job_status.py').write_text('item = {"panel": "temperature", "extra": extruder}\n')
            with patch.dict('os.environ', {'LUGOWARE_SYSTEM_ONLY': '1'}):
                install_temperature(cfg, screen, klipper, backup)
            self.assertEqual((cfg / 'KlipperScreen.conf').read_text(), '[main]\nlanguage: ko\n')
            self.assertTrue((klipper / 'klippy/extras/lugo_tool_temperature.py').exists())

    def test_system_controls_do_not_rewrite_or_require_new_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d)
            (cfg / 'printer.cfg').write_text('[fast_cancel]\n')
            (cfg / 'printer_base.cfg').write_text('old model configuration')
            with patch.dict('os.environ', {'LUGOWARE_SYSTEM_ONLY': '1'}), patch('install_print_controls.macros', side_effect=AssertionError('must not rewrite')):
                install_controls(cfg, cfg, cfg, cfg / 'backup', config_only=True)
            self.assertEqual((cfg / 'printer_base.cfg').read_text(), 'old model configuration')

    def test_system_fetches_model_config_and_applies_exact_commit(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            responses = ['FLEX4_W', '', 'https://github.com/LUGOWARE/lugoware_printer_cfg_update.git',
                         'a' * 40, b'new base', b'new screen']
            with patch.object(worker.subprocess, 'check_output', side_effect=responses), patch.object(worker.subprocess, 'run') as run, patch.object(worker, 'apply_config') as apply:
                worker.sync_latest_config(home, 'FLEX4_W', home / 'backup')
            snapshot = home / 'backup/source'
            self.assertEqual((snapshot / 'printer_base.cfg').read_bytes(), b'new base')
            self.assertEqual((snapshot / 'KlipperScreen.conf').read_bytes(), b'new screen')
            apply.assert_called_once_with(snapshot, home, home / 'backup')
            self.assertIn('refs/heads/FLEX4_W', run.call_args_list[0].args[0])
            self.assertIn('--ff-only', run.call_args_list[-1].args[0])

    def test_system_rejects_dirty_config_before_fetch_or_apply(self):
        with patch.object(worker.subprocess, 'check_output', side_effect=['FLEX4_M', ' M printer_base.cfg']), patch.object(worker.subprocess, 'run') as run, patch.object(worker, 'apply_config') as apply:
            with self.assertRaisesRegex(RuntimeError, 'edits preserved'):
                worker.sync_latest_config(Path('/home/biqu'), 'FLEX4_M', Path('/unused'))
            run.assert_not_called()
            apply.assert_not_called()

    def test_system_config_failure_is_not_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            responses = ['FLEX4_L', '', 'https://github.com/LUGOWARE/lugoware_printer_cfg_update.git', 'b' * 40, b'base', b'screen']
            with patch.object(worker.subprocess, 'check_output', side_effect=responses), patch.object(worker.subprocess, 'run'), patch.object(worker, 'apply_config', side_effect=RuntimeError('invalid config')):
                with self.assertRaisesRegex(RuntimeError, 'invalid config'):
                    worker.sync_latest_config(Path(d), 'FLEX4_L', Path(d) / 'backup')

    def test_failure_announcement_survives_restart_without_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            status = UpdateStatus.__new__(UpdateStatus)
            status.folder = Path(d)
            status.announcements = Mock()
            status.server = Mock()
            status.server.lookup_component.return_value = None
            (status.folder / 'system-status.json').write_text(json.dumps(dict(run_id='1', state='failed', detail='bad', log='log')))
            status.poll(0)
            status.poll(1)
            status.announcements.add_internal_announcement.assert_called_once()
            self.assertEqual(status.announcements.add_internal_announcement.call_args.args[3], 'high')


if __name__ == '__main__':
    unittest.main()
