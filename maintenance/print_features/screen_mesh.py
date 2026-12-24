"""Per-job mesh selection and restart-free persistent mesh for FLEX4."""
import json
import logging
import math
import os
import tempfile
import time
from .bed_mesh import ZMesh


MESSAGES = {'en': ['Unable to load saved mesh. Remeasuring before printing.', 'File missing', 'Invalid or unreadable data', 'Changed setting'],
            'ko': ['저장된 베드 메시를 불러올 수 없어 다시 측정합니다.', '파일 없음', '데이터 오류 또는 읽기 실패', '변경된 설정'],
            'jp': ['保存したベッドメッシュを読み込めないため再測定します。', 'ファイルなし', 'データが無効または読み取り不可', '変更された設定'],
            'zh_CN': ['无法加载已保存的热床网格，将重新测量。', '文件缺失', '数据无效或无法读取', '设置已更改'],
            'zh_TW': ['無法載入已儲存的熱床網格，將重新測量。', '檔案遺失', '資料無效或無法讀取', '設定已變更'],
            'es': ['No se puede cargar la malla guardada. Se volverá a medir.', 'Falta el archivo', 'Datos no válidos o ilegibles', 'Ajuste modificado'],
            'ar': ['تعذر تحميل شبكة السرير المحفوظة. سيعاد القياس.', 'الملف مفقود', 'البيانات غير صالحة أو غير قابلة للقراءة', 'الإعداد المتغير'],
            'bg': ['Запазената мрежа не се зарежда. Следва ново измерване.', 'Липсва файл', 'Невалидни или нечетими данни', 'Променена настройка'],
            'cs': ['Uloženou síť nelze načíst. Proběhne nové měření.', 'Chybí soubor', 'Neplatná nebo nečitelná data', 'Změněné nastavení'],
            'da': ['Det gemte net kan ikke indlæses. Måler igen.', 'Filen mangler', 'Ugyldige eller ulæselige data', 'Ændret indstilling'],
            'de': ['Gespeichertes Bettnetz kann nicht geladen werden. Erneute Messung.', 'Datei fehlt', 'Ungültige oder unlesbare Daten', 'Geänderte Einstellung'],
            'et': ['Salvestatud võrku ei saa laadida. Mõõdan uuesti.', 'Fail puudub', 'Vigased või loetamatud andmed', 'Muudetud säte'],
            'fa': ['شبکه ذخیره\u200cشده بارگذاری نشد. اندازه\u200cگیری تکرار می\u200cشود.', 'فایل موجود نیست', 'داده نامعتبر یا ناخوانا', 'تنظیم تغییر یافته'],
            'fr': ['Impossible de charger le maillage enregistré. Nouvelle mesure.', 'Fichier absent', 'Données invalides ou illisibles', 'Paramètre modifié'],
            'he': ['לא ניתן לטעון את הרשת השמורה. המדידה תתבצע שוב.', 'קובץ חסר', 'נתונים לא תקינים או לא קריאים', 'הגדרה שהשתנתה'],
            'hr': ['Spremljena mreža ne može se učitati. Mjerenje se ponavlja.', 'Nedostaje datoteka', 'Neispravni ili nečitljivi podaci', 'Promijenjena postavka'],
            'hu': ['A mentett háló nem tölthető be. Újramérés következik.', 'Hiányzó fájl', 'Érvénytelen vagy olvashatatlan adatok', 'Módosított beállítás'],
            'it': ['Impossibile caricare la griglia salvata. Nuova misurazione.', 'File mancante', 'Dati non validi o illeggibili', 'Impostazione modificata'],
            'lt': ['Nepavyko įkelti išsaugoto tinklelio. Matuojama iš naujo.', 'Nėra failo', 'Netinkami arba neįskaitomi duomenys', 'Pakeistas nustatymas'],
            'nl': ['Opgeslagen raster kan niet worden geladen. Opnieuw meten.', 'Bestand ontbreekt', 'Ongeldige of onleesbare gegevens', 'Gewijzigde instelling'],
            'pl': ['Nie można wczytać zapisanej siatki. Pomiar zostanie powtórzony.', 'Brak pliku', 'Nieprawidłowe lub nieczytelne dane', 'Zmienione ustawienie'],
            'pt': ['Não foi possível carregar a malha guardada. Nova medição.', 'Ficheiro em falta', 'Dados inválidos ou ilegíveis', 'Definição alterada'],
            'pt_BR': ['Não foi possível carregar a malha salva. Nova medição.', 'Arquivo ausente', 'Dados inválidos ou ilegíveis', 'Configuração alterada'],
            'rs': ['Sačuvana mreža se ne može učitati. Merenje se ponavlja.', 'Nedostaje datoteka', 'Nevažeći ili nečitljivi podaci', 'Izmenjeno podešavanje'],
            'ru': ['Не удалось загрузить сохранённую сетку. Повторное измерение.', 'Файл отсутствует', 'Данные повреждены или недоступны', 'Изменён параметр'],
            'sk': ['Uloženú sieť nemožno načítať. Meranie sa zopakuje.', 'Chýba súbor', 'Neplatné alebo nečitateľné údaje', 'Zmenené nastavenie'],
            'sl': ['Shranjene mreže ni mogoče naložiti. Meritev se bo ponovila.', 'Datoteka manjka', 'Neveljavni ali neberljivi podatki', 'Spremenjena nastavitev'],
            'sv': ['Det sparade nätet kan inte läsas in. Mäter igen.', 'Filen saknas', 'Ogiltiga eller oläsbara data', 'Ändrad inställning'],
            'tr': ['Kayıtlı ağ yüklenemedi. Yeniden ölçülecek.', 'Dosya eksik', 'Geçersiz veya okunamayan veri', 'Değişen ayar'],
            'uk': ['Не вдалося завантажити збережену сітку. Повторне вимірювання.', 'Файл відсутній', 'Недійсні або нечитабельні дані', 'Змінено параметр'],
            'vi': ['Không thể tải lưới đã lưu. Sẽ đo lại.', 'Thiếu tệp', 'Dữ liệu không hợp lệ hoặc không đọc được', 'Cài đặt đã thay đổi'],
            'de_formal': ['Gespeichertes Bettnetz kann nicht geladen werden. Erneute Messung.', 'Datei fehlt', 'Ungültige oder unlesbare Daten', 'Geänderte Einstellung']}


class ScreenMesh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.path = os.path.expanduser(config.get('path'))
        self.job = self.mesh_bytes = None
        self.language = 'en'
        self.gcode.register_command('SCREEN_MESH_SAVE_OFFSET', self.auto_save)
        if hasattr(self.printer, 'register_event_handler'):
            self.printer.register_event_handler('klippy:ready', self.observe_offsets)
        self.pending = True
        self.last_action = ''
        self.stored = os.path.isfile(self.path)
        self.gcode.register_command('SCREEN_MESH_SELECT', self.select)
        self.gcode.register_command('SCREEN_MESH_PREPARE', self.prepare)
        self.gcode.register_command('SCREEN_MESH_STORE', self.store_command)
        self.gcode.register_command('SCREEN_MESH_AUDIT', lambda gcmd: self.audit('after_docking'))

    def observe_offsets(self):
        # Preserve Klipper's original parser and handler, including its errors.
        handlers = getattr(self.gcode, 'ready_gcode_handlers', {})
        original = handlers.get('SET_GCODE_OFFSET')
        if original is None:
            return

        def observe(gcmd):
            result = original(gcmd)
            if self.job is not None:
                try:
                    self.track_adjustment(gcmd.get_command_parameters())
                except Exception:
                    self.job = None
                    logging.exception('Screen mesh: adjustment tracking disabled')
            return result
        handlers['SET_GCODE_OFFSET'] = observe

    def z_origin(self):
        return self.printer.lookup_object('gcode_move').get_status()['homing_origin'][2]

    def remember(self):
        try:
            sd = self.printer.lookup_object('virtual_sdcard', None)
            if (sd and sd.current_file is not None and sd.is_cmd_from_sd()
                    and self.z_origin() == 0 and self.mesh_bytes):
                self.job = sd.current_file
                self.adjusted = 0.
        except Exception:
            logging.exception('Screen mesh: cannot verify print session')

    def track_adjustment(self, params):
        if not ('Z' in params or 'Z_ADJUST' in params):
            return
        sd = self.printer.lookup_object('virtual_sdcard')
        now = self.printer.get_reactor().monotonic()
        state = self.printer.lookup_object('print_stats').get_status(now)['state']
        if (self.job is not sd.current_file or sd.is_cmd_from_sd()
                or state != 'printing' or not sd.is_active()
                or params.get('MOVE') != '1'
                or set(params) - {'Z_ADJUST', 'MOVE', 'MOVE_SPEED', 'Z'}):
            self.job = None
            return
        if 'Z' in params:
            if float(params['Z']) != 0 or 'Z_ADJUST' in params:
                self.job = None
                return
            self.adjusted = 0.
        else:
            self.adjusted += float(params['Z_ADJUST'])
        if not math.isclose(self.adjusted, self.z_origin(), rel_tol=0., abs_tol=1e-8):
            self.job = None

    def candidate(self, cancelled_file):
        if self.job is None or not self.adjusted or self.printer.run_result is not None:
            return
        sd = self.printer.lookup_object('virtual_sdcard')
        if cancelled_file is None:
            if not sd.is_cmd_from_sd() or self.job is not sd.current_file:
                return
        elif self.job is not cancelled_file or sd.current_file is not None:
            return
        config = self.printer.lookup_object('configfile').get_status(0)
        if config['save_config_pending'] or config['save_config_pending_items']:
            return
        z = self.z_origin()
        initial = self.printer.lookup_object('gcode_macro Z_OFFSET_TRACKER').get_status(0)
        if initial['initial_z_offset'] != 0 or not math.isclose(
                z, self.adjusted, rel_tol=0., abs_tol=1e-8):
            return
        signature = json.loads(json.dumps(self.signature(), allow_nan=False))
        data = json.loads(self.mesh_bytes)
        if (signature['stepper_z']['endstop_pin'] != 'probe:z_virtual_endstop'
                or data['signature'] != signature or data['version'] != 1):
            return
        value = '%.3f' % (float(signature['probe']['z_offset']) - z)
        if not math.isfinite(float(value)):
            return
        return data, value

    def auto_save(self, gcmd=None, cancelled_file=None):
        # Never repeat or suppress either original command on metadata failure.
        entry = None
        try:
            entry = self.candidate(cancelled_file)
        except Exception:
            logging.exception('Screen mesh: offset provenance unavailable')
        self.job = None
        self.gcode.run_script_from_command('Z_OFFSET_APPLY_PROBE')
        self.gcode.run_script_from_command('SAVE_CONFIG LUGO_FIRMWARE_RESTART=1')
        if (entry is None or self.printer.is_shutdown()
                or getattr(self.printer, 'run_result', None) != 'firmware_restart'):
            return
        try:
            data, value = entry
            config = self.printer.lookup_object('configfile').get_status(0)
            if config['save_config_pending_items'] != {'probe': {'z_offset': value}}:
                return
            with open(self.path, 'rb') as stream:
                if stream.read() != self.mesh_bytes:
                    return
            data['signature']['probe']['z_offset'] = float(value)
            self.persist(data)
            logging.info('Screen mesh: print adjustment saved, probe Z=%s', value)
        except Exception:
            logging.exception('Screen mesh: retaining original mesh after auto-save')


    def get_status(self, eventtime):
        return {'offset_save': True, 'enabled': self.pending, 'last_action': self.last_action,
                'stored': self.stored}

    def select(self, gcmd):
        self.pending = bool(gcmd.get_int('ENABLE', 1, minval=0, maxval=1))

        lang = getattr(gcmd, 'get', lambda *a: 'en')('LANG', 'en').replace('-', '_')
        base = lang.split('_')[0].lower()
        self.language = lang if lang in MESSAGES else {
            'ja': 'jp', 'sr': 'rs', 'zh': 'zh_TW' if lang.lower() == 'zh_tw' else 'zh_CN'
        }.get(base, base)

    def signature(self):
        settings = self.printer.lookup_object('configfile').get_status(0)['settings']
        return {name: settings.get(name, {}) for name in
                ('probe', 'axis_twist_compensation', 'bed_mesh', 'stepper_z')}

    def write_mesh(self):
        mesh = self.printer.lookup_object('bed_mesh').get_mesh()
        if mesh is None:
            raise ValueError('No active mesh to save')
        data = {'version': 1, 'saved_at': time.time(),
                'signature': self.signature(),
                'points': mesh.get_probed_matrix(),
                'mesh_params': dict(mesh.get_mesh_params())}
        self.persist(data)

    def persist(self, data):
        encoded = json.dumps(data, allow_nan=False).encode('utf-8')
        folder = os.path.dirname(self.path)
        os.makedirs(folder, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.mesh-', dir=folder)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self.mesh_bytes = encoded
            self.stored = True
            directory = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def restore(self):
        self.stored = os.path.isfile(self.path)
        with open(self.path, 'rb') as stream:
            encoded = stream.read()
        data = json.loads(encoded)
        # Normalize tuples from runtime settings to JSON lists.
        signature = json.loads(json.dumps(self.signature()))
        saved_signature = data.get('signature', {})
        # Tension changes interpolation only, not the measured bed coordinates.
        saved_signature = json.loads(json.dumps(saved_signature))
        for item in (saved_signature, signature):
            for key in ('bicubic_tension', 'move_check_distance', 'split_delta_z'):
                item.get('bed_mesh', {}).pop(key, None)
        if data.get('version') != 1 or saved_signature != signature:
            if data.get('version') == 1:
                for section, settings in signature.items():
                    old = saved_signature.get(section, {})
                    if old != settings:
                        self.changed = section
                        for key in settings:
                            if old.get(key) != settings[key]:
                                self.changed += '.' + key
                                break
                        break
            raise ValueError('Saved mesh does not match current configuration')
        params, points = dict(data['mesh_params']), data['points']
        settings = self.signature().get('bed_mesh', {})
        params['tension'] = float(settings.get('bicubic_tension', .2))
        if len(points) != params['y_count'] or any(
                len(row) != params['x_count'] for row in points):
            raise ValueError('Invalid saved mesh dimensions')
        if not all(math.isfinite(float(v)) for row in points for v in row):
            raise ValueError('Invalid saved mesh values')
        mesh = ZMesh(params, 'screen_last')
        mesh.build_mesh(points)
        self.printer.lookup_object('bed_mesh').set_mesh(mesh)
        self.mesh_bytes = encoded

    def audit(self, phase):
        now = self.printer.get_reactor().monotonic()
        mesh = self.printer.lookup_object('bed_mesh').get_mesh()
        points = mesh.get_probed_matrix() if mesh else None
        move = self.printer.lookup_object('gcode_move').get_status(now)
        bed = self.printer.lookup_object('heater_bed').get_status(now)
        logging.info('Screen mesh audit: %s', json.dumps({
            'phase': phase, 'action': self.last_action,
            'points': points,
            'params': dict(mesh.get_mesh_params()) if mesh else None,
            'bed_temp': bed['temperature'], 'bed_target': bed['target'],
            'origin': list(move['homing_origin']),
            'gcode_position': list(move['gcode_position']),
            'toolhead_position': list(self.printer.lookup_object('toolhead').get_position()),
        }))

    def store_command(self, gcmd):
        self.job = None
        try:
            self.write_mesh()
        except Exception as exc:
            logging.exception('Mesh save failed')
            raise gcmd.error('Mesh save failed.')
        gcmd.respond_info('Latest mesh saved without restart.')

    def cancelled(self):
        cancel = self.printer.lookup_object('fast_cancel', None)
        if self.printer.is_shutdown() or (cancel is not None and cancel.requested):
            self.last_action = 'cancelled'
            logging.info('Screen mesh: cancellation detected; save and heating skipped')
            return True
        return False

    def prepare(self, gcmd):
        self.job = self.mesh_bytes = None
        self.changed = ''
        language = getattr(self, 'language', 'en')
        self.language = 'en'
        enabled = self.pending
        self.pending = True  # Consume selection once; other print paths default ON.
        if self.cancelled():
            return
        if not enabled:
            try:
                self.restore()
            except Exception as exc:
                logging.warning('Saved mesh unavailable: %s', exc)
                if self.cancelled():
                    return
                text, missing, invalid, changed = MESSAGES.get(language, MESSAGES['en'])
                reason = missing if isinstance(exc, FileNotFoundError) else invalid
                if self.changed:
                    reason = changed + ' ' + self.changed
                self.gcode.respond_raw('echo: %s (%s)' % (text, reason))
            else:
                self.remember()
                self.last_action = 'loaded'
                logging.info('Screen mesh: loaded saved mesh for print')
                self.audit('prepared')
                self.gcode.run_script_from_command('M117 Heating...')
                gcmd.respond_info('Latest saved bed mesh loaded.')
                return
        if self.cancelled():
            return
        self.gcode.run_script_from_command('M117 Bed Mesh...')
        bedmesh = self.printer.lookup_object('bed_mesh')
        bedmesh.set_mesh(None)
        # Errors propagate: never save a partial or stale measurement.
        self.gcode.run_script_from_command('BED_MESH_CALIBRATE')
        # FastCancel intentionally returns normally after safe probe cleanup.
        # Do not mistake that return for a completed calibration.
        if self.cancelled():
            return
        try:
            self.write_mesh()
        except Exception as exc:
            logging.exception('Mesh save failed')
            raise gcmd.error('Mesh save failed.')
        self.remember()
        self.last_action = 'measured_saved'
        logging.info('Screen mesh: measured and saved mesh for print')
        self.audit('prepared')
        gcmd.respond_info('Latest mesh saved without restart.')
        self.gcode.run_script_from_command('M117 Heating...')


def load_config(config):
    return ScreenMesh(config)
