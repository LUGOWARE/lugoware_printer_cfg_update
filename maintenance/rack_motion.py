"""Compile per-profile rack settings. Never derive executable code from INI values."""
import configparser
from decimal import Decimal
import json
import re

import os
import hashlib
from pathlib import Path
_DOCK_WAIT_COMMENT = '    # TEMPERATURE_WAIT SENSOR=extruder MINIMUM={ normal_temp -9 } MAXIMUM={preheat_temp +40}\n'
_DOCK_SET_COMMENT = '    # M104 S{preheat_temp}\n'


def clean_aux_dock(block):
    before, phase, rest = block.partition('    FAST_CANCEL_PHASE PHASE=docking TOOL=')
    if not phase:
        return block
    before = before.replace('\n' + _DOCK_WAIT_COMMENT, '\n', 1)
    entry, barrier, tail = rest.partition('    TOOLHEAD_CHECK_DOCK_READY\n')
    if barrier:
        entry = entry.replace('\n' + _DOCK_SET_COMMENT, '\n', 1)
    return before + phase + entry + barrier + tail


DOCK_BLOCK = re.compile(
    r'(?ms)^\[gcode_macro ((?:(?:DOCK|PARK)_(?:TOOL_)?|Prime_Calibrate_)[0-3]'
    r'|_TOOL_RETRY_(?:DOCK|PARK)_XY_T[1-4]|CHANGE_TOOL|PARK_CURRENT|UNPARK'
    r'|PREPARE_ACTION|_PAUSE_RETURN_XY)\][^\n]*\n.*?(?=^\[|^#\*#|\Z)')


def dock_profile(text):
    tag = re.search(r'(?m)^#\s*FLEX4_([MLW])_V([23])\.', text[:8192])
    if not tag:
        return None
    model, version = tag.groups()
    if '# LUGOWARE_W_LEGACY' in text[:8192]:
        return 'Wlegacy' if model == 'W' and version == '2' else None
    return model + ('standard' if version == '2' else 'toolhead')


def dock_digest(body):
    return hashlib.sha256(body.rstrip().encode()).hexdigest()


def stock_w351(text):
    # 34e0353 W toolhead model compiled by the 1.3.35 installer e8f7cd8.
    # Old factory F45000 (dock) / F40000 (prime) share one modern key.
    # Only recognise the complete unmodified set, never a user-edited path.
    if not re.search(r'(?m)^#\s*FLEX4_W_V3\.5\.1\s*$', text[:8192]):
        return False
    blocks = sorted((m[1], dock_digest(m[0])) for m in DOCK_BLOCK.finditer(text))
    return hashlib.sha256(repr(blocks).encode()).hexdigest() == (
        "eff8b58925f26e1813d5413d378dc67b5f969b1ae47e71c374587c041d96f18f")


def station_error(home):
    messages = {
        'ko': '도킹·파킹 좌표와 속도를 확인하세요',
        'en': 'Check dock and park coordinates and speeds',
        'zh': '请检查取放工具坐标和速度',
        'zh_tw': '請檢查取放工具座標和速度',
        'ja': '着脱位置と速度を確認してください',
        'es': 'Compruebe las coordenadas y velocidades de acople y estacionamiento',
    }
    return "tool_position.cfg · " + messages[language(home)]


def screen_language(home):
    try:
        text = (home/'printer_data/config/KlipperScreen.conf').read_text(encoding='utf-8-sig')
        languages = re.findall(r'(?mi)^(?:#~#)?[ \t]*language[ \t]*[:=][ \t]*([\w-]+)', text)
    except (OSError, UnicodeError):
        languages = []
    lang = languages[-1] if languages else 'system_lang'
    if lang == 'system_lang':
        lang = os.environ.get('LANG', 'en').split('.')[0]
    lang = lang.lower().replace('-', '_')
    return lang


def language(home):
    lang = screen_language(home)
    code = lang if lang=='zh_tw' else lang.split('_')[0]
    return 'ja' if code=='jp' else code if code in ('ko','ja','zh','zh_tw','es') else 'en'


class MotionRangeError(ValueError):
    """Only an otherwise well-formed numeric profile outside its envelope."""


def checked_text(path, limit=131072):
    if path.is_symlink() or path.resolve()!=path:
        raise ValueError(path.name)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size >= limit:
        raise ValueError(path.name)
    return path.read_bytes().decode('utf-8-sig')


def legacy_parts(content):
    # Keep original feed settings, including operator comments, verbatim.
    split = re.search(r'(?m)^[ \t]*\[Wlegacy\.position\.', content)
    if not split:
        return content, None
    return content[:split.start()], content[split.start():]


class LegacyPositions:
    """Bind the reviewed W legacy template to its per-station numeric positions."""
    motion = re.compile(r'(?mi)^[ \t]*G0?[01][ \t]+[^#;\n]*')
    axis = re.compile(r'(?i)(?<!\S)([XY])([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)')
    header = 'Wlegacy.1'

    def require(self, ok, detail):
        if not ok:
            raise ValueError(self.error + ' · ' + detail)

    def moves(self, block):
        result = []
        for line in self.motion.finditer(block):
            tokens = list(self.axis.finditer(line[0]))
            if re.search(r'(?i)(?<!\S)[XY]', self.axis.sub('', line[0])):
                self.require(False, block.splitlines()[0])
            if tokens:
                row = {}
                for token in tokens:
                    key = token[1].lower()
                    self.require(key not in row, block.splitlines()[0])
                    row[key] = (token[2], line.start()+token.start(2), line.start()+token.end(2))
                result.append(row)
        return result

    @staticmethod
    def groups(slot):
        # Zero-based XY move indices, not line numbers. T3's manual pickup
        # intentionally differs from the printing route at three points.
        i = str(slot)
        tool = 'T' + str(slot+1)
        return [
            ('DOCK_TOOL_'+i, 'dock', list(range(65))),
            ('PARK_TOOL_'+i, 'park', list(range(9))),
            ('_TOOL_RETRY_DOCK_XY_'+tool, 'dock', list(range(60))),
            ('_TOOL_RETRY_PARK_XY_'+tool, 'park', list(range(9))),
            ('DOCK_'+i, 'dock', list(range(35))+[58, None, None]),
            ('Prime_Calibrate_'+i, 'dock', [58,59]+list(range(13))+[58,59]),
            ('PARK_'+i, 'park', [{'x':('dock',59),'y':('dock',58)},3,5,6,7,8,None,
                                  0,{'y':('park',2)},3,5,6,7,8,None])]

    def __init__(self, home, source, assets, *, staging=False, unified=False):
        self.error = station_error(home)
        self.home = home
        self.path = home/'printer_data/config/tool_position.cfg'
        self.unified = unified
        self.combined = None
        position_text = None
        if unified:
            motion = home/'printer_data/config/tool_motion_Wlegacy.cfg'
            content = checked_text(motion)
            state = checked_text(home/'.local/share/lugoware/motion_Wlegacy.json')
            migrated = state is not None and json.loads(state).get('one_source') is True
            if content is not None:
                _, self.combined = legacy_parts(content)
            if migrated or isinstance(assets, dict):
                self.require(self.combined is not None, motion.name)
            if self.combined is not None:
                self.header = 'Wlegacy.position'
                self.path = motion
                self.error = self.error.replace('tool_position.cfg', motion.name)
                position_text = self.combined
            elif state is not None:
                self.require(self.path.exists(), self.path.name)
        if position_text is None:
            position_text = checked_text(self.path, 65536)
        db = assets if isinstance(assets,dict) else json.loads((assets/'dock_retry_paths.json').read_bytes())['installed_stock']
        stock = {n:db['blocks'][h] for n,h in db['profiles']['Wlegacy'].items()}
        edits = {}
        if dock_profile(source) == 'Wlegacy' and position_text is None:
            for match in DOCK_BLOCK.finditer(source):
                name = match[1]
                if name in stock and dock_digest(match[0]) not in db['known']['Wlegacy'][name]:
                    self.require(name not in edits, name)
                    edits[name] = match[0]
        self.defaults, self.links, self.values = {}, {}, {}
        for slot in range(4):
            for name, family, indices in self.groups(slot):
                rows = self.moves(stock[name])
                live = self.moves(edits[name]) if name in edits else rows
                self.require(len(rows) == len(indices) == len(live), name)
                links = self.links[name] = []
                for j,(row, actual, index) in enumerate(zip(rows, live, indices)):
                    self.require(row.keys() == actual.keys(), name)
                    link = {}
                    links.append(link)
                    for axis,(raw,_,_) in row.items():
                        ref = index.get(axis) if isinstance(index,dict) else (family,index)
                        group, step = ref or (None,None)
                        key = (group+'_%02d_' % (step+1)+axis) if step is not None else None
                        default = float(raw)
                        station = 'T%d' % (slot+1)
                        if key is None or self.defaults.get((station,key),default) != default:
                            key = '%s_%02d_%s' % (name.lower(),j+1,axis)
                        coord = link[axis] = (station,key)
                        self.defaults[coord] = default
                        val = self.numeric(actual[axis][0], coord)
                        if val != default:
                            self.require(self.values.get(coord,val) == val, station+'.'+key)
                            self.values[coord] = val
        for name in ('CHANGE_TOOL', 'PREPARE_ACTION'):
            key = ('common', name.lower()+'_x')
            self.links[name] = [{'x': key}]
            self.defaults[key] = 334.
            if name in edits:
                rows = self.moves(edits[name])
                self.require(len(rows)==1 and set(rows[0])=={'x'}, name)
                self.values[key] = self.numeric(rows[0]['x'][0], key)
        if position_text is not None:
            parser = configparser.ConfigParser(interpolation=None,inline_comment_prefixes=('#',';'))
            try:
                parser.read_string(position_text)
                self.require(not parser.defaults() and set(parser.sections()) ==
                             {self.header+'.T%d'%n for n in range(1,5)} | {self.header+'.common'}, 'Wlegacy')
                fields = {(s.split('.')[-1],k):v for s in parser.sections() for k,v in parser.items(s)}
                self.require(fields.keys() == self.defaults.keys(), 'T1–T4')
                for coord, raw in fields.items():
                    self.values[coord] = self.numeric(raw, coord)
            except (configparser.Error, UnicodeError) as exc:
                raise ValueError(self.error) from exc
        for coord, value in self.defaults.items():
            self.values.setdefault(coord, value)
        self.check_envelope(staging, self.validate_positions)

    def check_envelope(self, staging, validate):
        self.pending_values = None
        try:
            validate()
        except ValueError as exc:
            if not staging:
                raise MotionRangeError(str(exc)) from exc
            # Build *only* the inert template and its checksums. Keep user
            # input separate. Klipper always reloads it with strict validation.
            self.pending_values = self.values
            self.values = self.defaults.copy()
            self.ends = {}
            validate()

    def validate_positions(self):
        for coord, original in self.defaults.items():
            val = self.values[coord]
            # Never cross stations or expand the verified service envelope.
            self.require(abs(val-original) <= 3 and round(val,4) == val
                         and 10 <= val <= (379 if coord[1].endswith('_x') else 255), '.'.join(coord))
        self.ends = {}
        for slot in range(1,5):
            station = 'T%d'%slot
            def read(key):
                return self.values[station,key]
            dock = read('dock_60_x')
            exits = tuple(read('dock_%02d_x'%j) for j in (63,64,65))
            park = read('park_09_x')
            self.require(dock > exits[0] > exits[1] > exits[2] and
                         read('park_06_x') > read('park_08_x') > park, station)
            for j in (10,12,14,16,28,30,32,34):
                self.require(read('dock_%02d_y'%j) > read('dock_%02d_y'%(j+1)), station)
            self.ends[station] = dock, exits, park

    def numeric(self, raw, coord):
        # Never convert an out-of-envelope edit into a valid rounded position.
        self.require(re.fullmatch(r'[+-]?(?:\d{1,5}(?:\.\d{0,16})?|\.\d{1,16})', raw),
                     '.'.join(coord))
        value = float(raw)
        self.require(Decimal(raw) == Decimal(str(value)), '.'.join(coord))
        return value

    @staticmethod
    def number(v):
        return format(Decimal(str(v)), 'f').rstrip('0').rstrip('.') if v != int(v) else str(int(v))

    def serialize(self):
        lang = language(self.home)
        lines = []
        for station in ('common','T1','T2','T3','T4'):
            lines.append('['+self.header+'.'+station+']')
            for (tool,key) in self.defaults:
                if tool == station:
                    lines.append(key+' = '+self.number((self.pending_values or self.values)[tool,key])+'  # '+hint(key,lang))
            lines.append('')
        return '\n'.join(lines).encode()

    @staticmethod
    def digest(block):
        body = block.split('gcode:\n',1)[1].strip()
        return hashlib.sha256('\n'.join(l.strip() for l in body.splitlines()).encode()).hexdigest()

    def render(self, text, changes):
        seen = set()
        self.raw_input = text
        self.pins = {}
        def update(match):
            name, block = match[1],match[0]
            if name not in self.links:
                return block
            rows = self.moves(block)
            self.require(name not in seen and len(rows)==len(self.links[name]), name)
            seen.add(name)
            retry = name.startswith('_TOOL_RETRY_')
            if retry:
                route = name[len('_TOOL_RETRY_'):]
                self.require(self.digest(block) == LEGACY_PINS[route], name)
            replacements = []
            for row,link in zip(rows,self.links[name]):
                self.require(row.keys()==link.keys(), name)
                for axis,(value,a,b) in row.items():
                    coord = link[axis]
                    self.require(float(value)==self.defaults[coord],name)
                    if self.values[coord] != float(value):
                        replacements.append((a,b,self.number(self.values[coord])))
            for a,b,value in reversed(replacements):
                block = block[:a]+value+block[b:]
            if name in ('CHANGE_TOOL', 'PREPARE_ACTION'):
                return block
            tool = 'T%d'%(int(name[-1]) + (0 if retry else 1))
            dock, exits, park = self.ends[tool]
            if name.startswith('DOCK_TOOL_'):
                block,n = re.subn(r'(?m)(FAST_CANCEL_PRIME STATE=end TOOL=\d EXIT_X=)[\d.]+',
                                   lambda m:m[1]+self.number(exits[0]),block)
                self.require(n==1,name)
            if retry:
                if route.startswith('DOCK'):
                    fields = dict(retry_x=dock,retry_y=self.values[tool,'dock_59_y'],retry_exit=exits)
                else:
                    tail = self.moves(block)[-4:]
                    fields = dict(park_exit=tuple((float(row[axis][0]),feed)
                                  for row,axis,feed in zip(tail,'xyxx',(3000,3000,5000,10000))))
                for key,value in fields.items():
                    block,n = re.subn(r'(?m)^variable_'+key+r':.*$', 'variable_'+key+': '+repr(value),block)
                    self.require(n==1,name)
                self.pins[route] = self.digest(block)
            return block
        text = DOCK_BLOCK.sub(update,text)
        self.require(seen==self.links.keys() and self.pins.keys()==LEGACY_PINS.keys(), 'T1–T4')
        text = re.sub(r'(?m)^([ \t]*EXCLUDE_TOOL_PREPARE [^\n]*\bAPPROACH_X=)[\d.]+',
                      lambda m:m[1]+self.number(self.values['common','change_tool_x']),text)
        if not self.unified and (not self.path.exists() or (not self.pending_values and self.path.read_bytes()!=self.serialize())):
            changes[self.path] = self.serialize()
        return text

    def bind(self, home, changes):
        # Generated only from validated numbers and the pinned factory template.
        path = home/'flex_xy151/route_pins.py'
        self.require(path in changes, 'route_pins')
        changes[path] = ('PINS = %r\nAUX_PINS = {}\nSTATIONS = %r\n'
                         % (self.pins,self.ends)).encode()



def manual_feed_block(name, body):
    if name in ('DOCK_0', 'DOCK_1'):
        return re.sub(r'(?m)^([ \t]*G1 X(?:220|320) )F5000(?=[ \t]*\n\s*G1 X(?:115|165) Y115 F30000\b)',
                      r'\g<1>F15000', body)
    if name == 'Prime_Calibrate_2':
        return re.sub(r'(?m)^([ \t]*G1 X334 Y101 )F40000(?=[ \t]*$)', r'\g<1>F30000', body)
    return body


LEGACY_PINS = {
    "PARK_XY_T1": "bf4f944d564c31907d784956ab120d97a08f853c6c8fcf928d9a301bba254d2b",
    "DOCK_XY_T1": "6b3c2952e7c167e9b3c98db0f3d204244c71e19a5ce77e10a496818da3c9b08f",
    "PARK_XY_T2": "db7f314fc53e06add7cce7ca038de43ac71c6e7c0009e6b9f2c288b2595237ca",
    "DOCK_XY_T2": "44f788be36cffcb65fc0db297d258eb6c0e87ccdca62f6db1561176edcbfb9af",
    "PARK_XY_T3": "a34cca1ee1ca65f8075d4d91c412e963cc4337f2c48725594026444e5545833e",
    "DOCK_XY_T3": "f70f1d031c7c6a06fcd1c0ec2da1c549cf41d892629bac9289e0a15755407a36",
    "PARK_XY_T4": "b231d32fc6a836d6c178fbd06436983d8d292f197c84761d41ce1039f34904ad",
    "DOCK_XY_T4": "cc278ffbc5fe736971133a7910124e24007f2aee0ab9df5ee61a1a222995bc4a"
}


class Motion(LegacyPositions):
    axis = re.compile(r'(?i)(?<!\S)([XY])([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|\{%|$)')
    feed = re.compile(r'\bF(\d+)(?=\s|$)')
    retry = '_TOOL_RETRY_'

    def __init__(self, home, assets, key, source, legacy=None, *, staging=False):
        self.key = key
        self.legacy = legacy
        self.home = home
        self.header = key+'.1'
        self.path = home/'printer_data/config'/('tool_motion_'+key+'.cfg')
        self.state = home/'.local/share/lugoware'/('motion_'+key+'.json')
        self.error = station_error(home).replace('tool_position.cfg', self.path.name)
        self.defaults, self.links, self.values, self.ends = {}, {}, {}, {}
        self.incoming, self.previous, self.edits = {}, {}, {}
        self.last_retry = {}
        self.require(all(not p.is_symlink() and p.resolve()==p and
                         (not p.exists() or (p.is_file() and p.stat().st_size < 131072))
                         for p in (self.path,self.state)), 'path')
        db = assets if isinstance(assets,dict) else json.loads((assets/'dock_retry_paths.json').read_bytes())['installed_stock']
        self.db = db
        self.stock = {}
        for name, h in db['profiles'][key].items():
            body = manual_feed_block(name, db['blocks'][h])
            if key.endswith('toolhead') and name.startswith('DOCK_TOOL_'):
                body = clean_aux_dock(body)
            self.stock[name] = body
        if not self.path.exists() and not self.state.exists():
            spec = home/'klipper/klippy/extras/lugo_motion.json'
            if spec.is_file():
                self.require(json.loads(spec.read_bytes()).get('key') != key, self.path.name)
        if (dock_profile(source)==key and 'variable_retry_exit_feeds:' in source
                and not (key=='Wtoolhead' and stock_w351(source))):
            seen = set()
            for m in DOCK_BLOCK.finditer(source):
                name = m[1]
                self.require(name not in seen, name)
                seen.add(name)
                if (name in self.stock and dock_digest(m[0]) not in db['known'][key][name]
                        and dock_digest(m[0])!=dock_digest(self.stock[name])):
                    self.edits[name] = m[0]
        for i in range(4):
            for name, family, ids in self.groups(i):
                if not legacy:
                    if name.startswith('DOCK_') and not name.startswith('DOCK_TOOL_'):
                        ids[35] = 35
                    elif name.startswith('PARK_') and not name.startswith('PARK_TOOL_'):
                        ids[0]['y'] = ('park',2)
                self.link(name, 'T%d'%(i+1), family, ids)
        for name in ('CHANGE_TOOL','PREPARE_ACTION'):
            self.link(name,'common',name.lower(),[0])
        self.load()
        self.check_envelope(staging, self.validate)

    def rows(self, text, retry=False):
        rows = self.moves(text)
        lines = [m for m in self.motion.finditer(text) if self.axis.search(m[0])]
        for line,row in zip(lines,rows):
            if retry:
                continue
            matches = list(self.feed.finditer(line[0]))
            self.require(len(matches)==1,text.splitlines()[0])
            m = matches[0]
            row['f'] = (m[1],line.start()+m.start(1),line.start()+m.end(1))
        return rows

    def link(self, name, tool, family, ids):
        retry = name.startswith(self.retry)
        stock = self.rows(self.stock[name],retry)
        self.require(len(stock)==len(ids), name)
        links = self.links[name] = []
        for j,(row,index) in enumerate(zip(stock,ids)):
            link = {}
            for axis,(raw,_,_) in row.items():
                ref = index.get(axis) if isinstance(index,dict) else (family,index)
                if isinstance(index,dict) and axis=='f':
                    ref = index.get('y')
                group,step = ref or (None,None)
                if self.legacy and axis!='f':
                    # Existing W legacy station file remains authoritative.
                    link[axis] = None
                    continue
                key = f'{group}_{step+1:02d}_{axis}' if step is not None else None
                if not self.legacy and group=='dock' and step in (11,12,13,14,15,16,27,28,29,30,31,32,33,34):
                    key = ('dock_10_' if step%2 else 'dock_11_')+axis
                if not self.legacy and axis=='y' and ((group=='dock' and step in (24,35)) or (group=='park' and step==2)):
                    key = 'dock_18_y'
                if not self.legacy and axis=='y' and group=='park' and step==6:
                    key = 'dock_11_y'
                if not self.legacy and group=='dock' and step==61:
                    key = 'dock_61_'+axis
                if key is None or self.defaults.get((tool,key),float(raw))!=float(raw):
                    key = f'{name.lower()}_{j+1:02d}_{axis}'
                coord = (tool,key)
                self.defaults[coord] = float(raw)
                link[axis] = coord
            links.append(link)


    # File keys are stable across tools. Step numbers remain internal template IDs.
    labels = {
        'change_tool_01':'tool_change_approach', 'prepare_action_01':'prepare_approach',
        'dock_01':'dock_approach', 'dock_02':'dock_entry', 'dock_07':'dock_contact',
        'dock_10':'dock_align_high', 'dock_11':'dock_align_low',
        'dock_18':'dock_stop', 'dock_19':'dock_seat',
        'dock_59':'prime_y', 'dock_60':'prime_x', 'dock_61':'prime_wipe',
        'dock_63':'dock_exit_first', 'dock_64':'dock_exit_slow', 'dock_65':'dock_exit_final',
        'park_01':'park_approach', 'park_02':'park_entry', 'park_03':'park_align',
        'park_04':'park_insert', 'park_05':'park_contact', 'park_06':'park_release',
        'park_07':'park_push', 'park_08':'park_withdraw', 'park_09':'park_exit',
    }

    @classmethod
    def field(cls, key):
        base, _, axis = key.rpartition('_')
        label = cls.labels.get(base)
        if re.fullmatch(r'dock_[0-3]_3[78]', base):
            label = 'manual_dock_exit' if base.endswith('37') else 'manual_dock_return'
        if not label:
            return key
        if axis in ('x','y') and label.endswith('_'+axis):
            return label
        return label + ('_speed' if axis=='f' else '_'+axis)

    def serialize(self):
        return self.serialize_values(self.values)

    def serialize_values(self,values):
        col = ('ko','en','ja','zh','zh_tw','es').index(language(self.home))
        def title(tags):
            return ' / '.join(_HINTS[tag][col] for tag in tags.split())
        lines = ['# X, Y (mm)    F, speed (mm/min)']
        for station in ('common','T1','T2','T3','T4'):
            lines.extend(['', '# ' + '=' * 56, '['+self.header+'.'+station+']'])
            grouped = {}
            for t,key in self.defaults:
                if t != station:
                    continue
                base, _, axis = key.rpartition('_')
                if t=='common':
                    group, n = (0, 'change_tool_01 prepare_action_01'), 0
                else:
                    family, idx = base.rsplit('_',1)
                    n = int(idx)
                    if family=='dock':
                        group = next((limit,tags) for limit,tags in (
                            (2,'dock_01 dock_02'), (6,'align'), (9,'dock_07'),
                            (17,'round'), (19,'dock_18_speed dock_19'), (27,'seat'),
                            (37,'round2'), (44,'wipe'), (51,'wipe'), (58,'wipe'),
                            (62,'prime dock_61'), (65,'dock_63 dock_65')) if n<=limit)
                    elif family=='park':
                        group = ((70,'park_01 park_03') if n<=3 else
                                 (71,'park_04 park_06') if n<=7 else (72,'park_08 park_09'))
                    elif family.startswith('dock_'):
                        group = (80,'manual_exit manual_return')
                    elif family.startswith('prime_calibrate_'):
                        group = (81,'mounted') if n<3 else (82,'unmounted')
                    elif family.startswith('park_'):
                        group = (83,'from_prime') if n<=7 else (84,'manual_park')
                    else:
                        group = (90,'other')
                grouped.setdefault(group,[]).append((n,key))
            for (limit,tags), fields in sorted(grouped.items()):
                name = title(tags)
                if tags=='wipe':
                    name += '  ' + str((limit-37)//7) + '/3'
                lines.extend(['', '# --- '+name+' '+'-'*max(3,45-len(name)*2)])
                for _,k in sorted(fields,key=lambda x:x[0]):
                    note = '  # '+title(k[:-2]) if k in ('dock_11_y','dock_18_y') else ''
                    lines.append(self.field(k)+' = '+self.number(values[station,k])+note)
        return ('\n'.join(lines)+'\n').encode()

    def require(self, ok, detail):
        if not ok and '.' in detail:
            section, key = detail.rsplit('.',1)
            detail = section+'.'+self.field(key)
        super().require(ok,detail)

    def parse(self, text):
        cfg = configparser.RawConfigParser(strict=True,inline_comment_prefixes=('#',';'))
        cfg.read_string(text)
        self.require(not cfg.defaults() and set(cfg.sections())==
                     {self.header+'.'+s for s in ('common','T1','T2','T3','T4')},self.header)
        fields = {(s.split('.')[-1],k):v for s in cfg.sections() for k,v in cfg.items(s)}
        aliases = {(t,self.field(k)):(t,k) for t,k in self.defaults}
        self.require(len(aliases)==len(self.defaults), 'T1–T4')
        if fields.keys()==aliases.keys():
            fields = {aliases[k]:v for k,v in fields.items()}
        else:
            self.require(fields.keys()==self.defaults.keys(), 'T1–T4')
            self.migrate_names = True
        return {k:self.numeric(raw, k) for k,raw in fields.items()}

    def load(self):
        try:
            if self.state.exists():
                self.require(self.path.exists(), self.path.name)
                record = json.loads(self.state.read_bytes())
                self.previous = self.parse(record['applied'])
                self.last_retry = record['retry']
                self.require(isinstance(self.last_retry,dict),self.state.name)
            else:
                self.previous = self.defaults.copy()
            self.migrate_names = False
            content = self.path.read_text(encoding='utf-8-sig') if self.path.exists() else ''
            if self.legacy and self.legacy.unified:
                content, positions = legacy_parts(content)
                self.require(positions == self.legacy.combined, self.path.name)
            self.incoming = self.parse(content) if self.path.exists() else self.previous.copy()
            self.input_text = content
            self.annotated = content == self.serialize_values(self.incoming).decode()
        except (configparser.Error,UnicodeError,KeyError,TypeError,json.JSONDecodeError) as exc:
            raise ValueError(self.error) from exc
        self.values = self.incoming.copy()
        changed = {}
        if self.path.exists():
            # A saved profile is authoritative even before its first state file.
            # Still reject structural changes to protected retry commands.
            for name in self.edits:
                if name.startswith(self.retry):
                    self.verify_retry(name)
            return
        for name,body in self.edits.items():
            if name not in self.links:
                continue
            retry = name.startswith(self.retry)
            if retry:
                self.verify_retry(name)
                if self.legacy:
                    continue
            rows = self.rows(body,retry)
            self.require(len(rows)==len(self.links[name]),name)
            for row,link in zip(rows,self.links[name]):
                self.require(row.keys()==link.keys(),name)
                for axis,coord in link.items():
                    if coord is None:
                        continue
                    value = self.numeric(row[axis][0], coord)
                    if value == self.previous[coord]:
                        continue
                    self.require(changed.get(coord,value)==value and
                                 self.incoming[coord] in (self.previous[coord],value), '.'.join(coord))
                    changed[coord] = value
        self.values.update(changed)

    def validate(self):
        wide = self.key.startswith('W')
        for coord, default in self.defaults.items():
            tool,k = coord
            val = self.values[coord]
            if k.endswith('_f'):
                # Imported legacy prime approaches can already use F7000.
                # Never raise the dedicated SERVICE or RECOVERY feed.
                cap = default
                if self.legacy and k=='dock_59_f' and (val==self.previous[coord] or
                        val!=self.incoming[coord]):
                    cap = 7000
                self.require(val.is_integer() and 100<=val<=cap, '.'.join(coord))
            else:
                limit = (379 if wide else 275) if k.endswith('_x') else 255
                self.require(abs(val-default)<=3 and round(val,4)==val and
                             10<=val<=limit, '.'.join(coord))
        if self.legacy:
            self.ends = self.legacy.ends
        else:
            for i in range(4):
                tool = 'T%d'%(i+1)
                def val(k):
                    return self.values[tool,k]
                x = val('dock_60_x')
                exits = tuple(val('dock_%02d_x'%j) for j in (63,64,65))
                park = val('park_09_x')
                self.require(x>exits[0]>exits[1]>exits[2] and val('park_06_x')>val('park_08_x')>park,tool)
                self.require(0<val('dock_10_y')-val('dock_11_y')<=6 and
                             val('dock_10_y')<val('dock_18_y')<=val('dock_19_y')<val('dock_59_y'),tool)
                self.ends[tool] = x,exits,park
        if self.key.endswith('toolhead'):
            self.require(max(end[2] for end in self.ends.values())<=min(end[1][-1] for end in self.ends.values())+.1,'park_exit')

    def service(self, tool):
        f = lambda k: int(self.values[tool,k])
        return (min(30000,f('dock_01_f')), min(6000,f('park_01_f')),
                tuple(min(cap,f('dock_%02d_f'%j)) for j,cap in zip((63,64,65),(2400,700,5000))))

    def rate(self, name, j, line):
        # SERVICE and RECOVERY may have distinct lower factory limits.
        family = 'dock' if 'DOCK' in name else 'park'
        ref = self.links[family.upper()+'_TOOL_'+str(int(name[-1])-1)][j]['f']
        limit = int(self.values[ref])
        if limit == self.defaults[ref]:
            return line
        if j==0 and 'F{params.APPROACH_F' in line:
            line = line.replace('F{params.APPROACH_F','F{[params.APPROACH_F').replace('|int}', '|int,'+str(limit)+']|min}')
        return re.sub(r'(?<=F\{)\d+|(?<=\()\d+(?= if params\.)|(?<=else )\d+(?=[)}])',
                      lambda m:str(min(limit,int(m[0]))),line)

    def render(self, text, changes):
        self.raw_input = self.legacy.raw_input if self.legacy else text
        self.pins = {}
        self.next_retry = {}
        seen = set()
        parks = []
        def edit(m):
            name,block = m[1],m[0]
            if name not in self.links:
                return block
            self.require(name not in seen,name)
            seen.add(name)
            retry = name.startswith(self.retry)
            if retry:
                # Only the shipped G-code is allowed to generate calibration pins.
                expected = self.legacy.pins[name[len(self.retry):]] if self.legacy else self.digest(self.stock[name])
                self.require(self.digest(block)==expected,name)
                self.verify_retry(name)
            rows = self.rows(block,retry)
            self.require(len(rows)==len(self.links[name]),name)
            replacements = []
            for row,link in zip(rows,self.links[name]):
                self.require(row.keys()==link.keys(),name)
                for axis,(raw,a,b) in row.items():
                    k = link[axis]
                    if k is not None and float(raw)!=self.values[k]:
                        replacements.append((a,b,self.number(self.values[k])))
            for a,b,raw in reversed(replacements):
                block = block[:a]+raw+block[b:]
            if name in ('CHANGE_TOOL','PREPARE_ACTION'):
                return block
            tool = 'T%d'%(int(name[-1])+(0 if retry else 1))
            x,exits,park = self.ends[tool]
            if name.startswith('DOCK_TOOL_'):
                block,count = re.subn(r'(?m)^([ \t]*(?:FAST_CANCEL_PRIME STATE=end TOOL=\d|TOOLHEAD_PRIME_COMPLETE) EXIT_X=)[\d.]+',
                                       lambda m:m[1]+self.number(exits[0]),block)
                self.require(count==(2 if self.key.endswith('toolhead') else 1),name)
            if retry:
                idx = iter(range(len(rows)))
                block = self.motion.sub(lambda m:self.rate(name,next(idx),m[0]) if self.axis.search(m[0]) else m[0],block)
                route = name[len(self.retry):]
                if route.startswith('DOCK'):
                    y = (self.legacy or self).values[tool,'dock_59_y']
                    feeds = tuple(int(self.values[tool,'dock_%02d_f'%j]) for j in (63,64,65))
                    fields = dict(retry_x=x,retry_y=y,retry_exit=exits,retry_exit_feeds=feeds)
                    service = re.search(r'(?m)^variable_service_exit_feed: (\d+)$',block)
                    if service:
                        manual = self.links['DOCK_'+str(int(tool[1])-1)][-2]['f']
                        fields['service_exit_feed'] = min(int(service[1]),int(self.values[manual]))
                else:
                    tail = self.moves(block)[-4:]
                    lines = [line[0] for line in self.motion.finditer(block) if self.axis.search(line[0])][-4:]
                    pair = tuple((float(row[axis][0]),int(re.search(r' F\{(\d+)',line)[1]))
                                 for row,axis,line in zip(tail,'xyxx',lines))
                    fields = dict(park_exit=pair)
                    parks.append((tool,(park,pair[1][0])))
                for k,v in fields.items():
                    block,count = re.subn(r'(?m)^variable_'+k+r':.*$', 'variable_'+k+': '+repr(v),block)
                    self.require(count==1,name+'.'+k)
                self.pins[route] = self.digest(block)
                self.next_retry[name] = dock_digest(block)
            return block
        text = DOCK_BLOCK.sub(edit,text)
        self.require(seen==self.links.keys() and len(self.pins)==8,'T1–T4')
        if self.key.endswith('toolhead'):
            text,count = re.subn(r'(?m)^([ \t]*\{% set exits = )\[.*?\]( %\})$',
                                 lambda m:m[1]+repr([item[1] for item in sorted(parks)])+m[2],text)
            self.require(count==1,'_PAUSE_RETURN_XY')
        if not self.legacy:
            x = self.number(self.values['common','change_tool_01_x'])
            text = re.sub(r'(?m)^([ \t]*EXCLUDE_TOOL_PREPARE [^\n]*\bAPPROACH_X=)[\d.]+',lambda m:m[1]+x,text)
        # Recovery can request a lower approach feed, never a higher one.
        speed = min(9000, int(self.values['common','change_tool_01_f']))
        text = re.sub(r'(?m)^([ \t]*EXCLUDE_TOOL_PREPARE [^\n]*\bAPPROACH_F=)[\d.]+',
                      lambda m:m[1]+str(speed), text)
        self.output = text
        self.save_input(changes, self.pending_values or self.values)
        if self.legacy and self.legacy.unified:
            if self.legacy.combined is None or self.path in changes:
                feeds = changes.get(self.path)
                if feeds is None:
                    feeds = self.path.read_bytes()
                positions = self.legacy.combined
                if positions is None:
                    positions = self.legacy.serialize().decode().replace('[Wlegacy.1.', '[Wlegacy.position.')
                changes[self.path] = feeds + b'\n' + positions.encode()
        snapshot = json.dumps({'one_source':True,'applied':self.serialize().decode(),'retry':self.next_retry},sort_keys=True).encode()
        if not self.state.exists() or self.state.read_bytes()!=snapshot:
            changes[self.state] = snapshot
        return text

    def save_input(self, changes, values):
        if self.pending_values and self.path.exists() and self.incoming == values:
            return
        if not self.path.exists() or self.migrate_names:
            changes[self.path] = self.serialize_values(values)
        elif self.incoming != values:
            # Preserve operator notes, section order, whitespace and units.
            lines = self.input_text.splitlines(keepends=True)
            station = None
            updates = {(t,self.field(k)):self.number(v) for (t,k),v in values.items()
                       if self.incoming[t,k] != v}
            for i,line in enumerate(lines):
                header = re.match(r'\s*\[.*\.(common|T[1-4])\]', line)
                if header:
                    station = header[1]
                item = re.match(r'\s*(\w+)\s*[:=]\s*([+-]?[\d.]+)', line)
                if item and (station,item[1].lower()) in updates:
                    lines[i] = line[:item.start(2)] + updates[station,item[1].lower()] + line[item.end(2):]
            revised = ''.join(lines)
            self.require(self.parse(revised)==values,self.path.name)
            changes[self.path] = revised.encode()

    def verify_retry(self,name):
        if name not in self.edits:
            return
        if self.last_retry.get(name)==dock_digest(self.edits[name]):
            return
        # Reject different commands, expressions or ordering, even on a single tool.
        def shape(block):
            body = block.split('gcode:\n',1)[1]
            return self.motion.sub(lambda m:self.axis.sub(lambda a:a[1]+'#',m[0]),body).strip()
        self.require(shape(self.edits[name])==shape(self.stock[name]),name)

    def bind(self,changes):
        path = self.home/'flex_xy151/route_pins.py'
        self.require(path in changes,'route_pins')
        header = self.home/'printer_data/config/printer.cfg'
        if self.pending_values or (self.legacy and self.legacy.pending_values):
            self.require(header in changes, header.name)
        if header in changes:
            install_runtime(self,changes)
        if not self.legacy and self.values == self.defaults:
            changes[path] += f'\nRACK_KEY = {self.key!r}\n'.encode()
            return
        feeds = {t:self.service(t) for t in self.ends}
        key = 'AUX_PINS' if self.key.endswith('toolhead') else 'PINS'
        other = 'PINS' if key=='AUX_PINS' else 'AUX_PINS'
        changes[path] = (f'{key} = {self.pins!r}\n{other} = {{}}\nSTATIONS = {self.ends!r}\n'
                         f'SERVICE_LIMITS = {feeds!r}\nRACK_RUNTIME = True\nRACK_KEY = {self.key!r}\n').encode()


# Columns: ko, en, ja, zh, zh_tw, es. Field IDs stay language independent.
_HINTS = {
    row[0]:row[1:] for row in (s.split('|') for s in """
round|도킹 정렬 왕복|Dock alignment strokes|取付位置合わせ往復|取头往复对齐|取頭往復對齊|Vaivén de alineación
round2|밀착 후 재정렬|Realignment after seating|押し込み後の再調整|贴合后再次对齐|貼合後再次對齊|Realineación tras el ajuste
prime|프라임 위치 진입|Prime approach|プライム位置へ移動|进入预挤出位置|進入預擠出位置|Entrada a la posición de cebado
other|추가 이동|Additional moves|追加移動|附加移动|附加移動|Movimientos adicionales
change_tool_01|툴 교환 진입|Tool change approach|ツール交換進入|换头进入|換頭進入|Entrada de cambio
prepare_action_01|출력 준비 진입|Print preparation approach|印刷準備進入|打印准备进入|列印準備進入|Entrada de preparación
dock_01|도킹 진입|Dock approach|取付進入|取头进入|取頭進入|Entrada de acoplamiento
dock_02|거치대 진입|Rack entry|ラック進入|进入工具架|進入工具架|Entrada al soporte
dock_07|툴 접촉|Tool contact|ツール接触|接触工具|接觸工具|Contacto con la herramienta
dock_11_speed|정렬 하단 이동|Alignment downstroke|位置合わせ下端移動|对齐下移|對齊下移|Alineación descendente
dock_18_speed|도킹 정지점 진입|Dock stop approach|取付停止点進入|取头停止点进入|取頭停止點進入|Entrada a la parada de acoplamiento
dock_10|정렬 왕복 상단|Alignment high end|位置合わせ上端|对齐往复上端|對齊往復上端|Extremo superior de alineación
dock_11|정렬 왕복 하단·파킹 밀기|Alignment low end and park push|位置合わせ下端・押し込み|对齐下端及停放推入|對齊下端及停放推入|Extremo inferior y empuje al estacionar
dock_18|도킹 정지·파킹 정렬|Dock stop and park alignment|取付停止・格納位置合わせ|取头停止和放头对齐|取頭停止和放頭對齊|Parada de acoplamiento y alineación
dock_19|도킹 최종 밀착|Final seating|最終押し込み|最终贴合|最終貼合|Ajuste final
dock_59|프라임 Y 진입|Prime Y approach|プライムY進入|预挤出 Y 进入|預擠出 Y 進入|Entrada Y de cebado
dock_60|프라임 X 진입|Prime X approach|プライムX進入|预挤出 X 进入|預擠出 X 進入|Entrada X de cebado
dock_61|프라임 닦기|Prime wipe|プライム拭き取り|预挤出擦拭|預擠出擦拭|Limpieza de cebado
dock_63|도킹 이탈 시작|Initial dock exit|取付離脱開始|取头退出起点|取頭退出起點|Inicio de salida
dock_64|도킹 저속 이탈|Slow dock exit|低速離脱|取头慢速退出|取頭慢速退出|Salida lenta
dock_65|출력 도킹 최종 이탈|Final dock exit during print|印刷時の最終離脱|打印取头最终退出|列印取頭最終退出|Salida final al imprimir
park_01|파킹 진입|Park approach|格納進入|放头进入|放頭進入|Aproximación al soporte
park_02|파킹 안쪽 진입|Inner park entry|格納内側進入|放头内侧进入|放頭內側進入|Entrada interior
park_03|파킹 정렬|Park alignment|格納位置合わせ|放头对齐|放頭對齊|Alineación al estacionar
park_04|거치대 삽입|Rack insertion|ラック挿入|插入工具架|插入工具架|Inserción en soporte
park_05|파킹 접촉|Park contact|格納接触|放头接触|放頭接觸|Contacto al estacionar
park_06|툴 분리|Tool release|ツール取外し|释放工具|釋放工具|Liberación de herramienta
park_07|파킹 밀기|Park push|格納押し込み|放头推入|放頭推入|Empuje al estacionar
park_08|분리 후 후퇴|Withdrawal after release|取外し後退避|释放后退出|釋放後退出|Retirada tras soltar
park_09|파킹 최종 이탈|Final park exit|格納最終離脱|放头最终退出|放頭最終退出|Salida final del soporte
manual_exit|수동 도킹 이탈|Manual dock exit|手動取付離脱|手动取头退出|手動取頭退出|Salida manual
manual_return|수동 도킹 중앙 복귀|Manual return to centre|手動中央復帰|手动返回中央|手動返回中央|Retorno manual al centro
align|도킹 정렬|Dock alignment|取付位置合わせ|取头对齐|取頭對齊|Alineación de acoplamiento
wipe|프라임 전 닦기|Pre-prime wipe|プライム前清掃|预挤出前擦拭|預擠出前擦拭|Limpieza antes del cebado
seat|밀착 후 정렬|Alignment after seating|押し込み後の調整|贴合后对齐|貼合後對齊|Alineación tras el ajuste
park|파킹|Parking|格納|放头|放頭|Estacionamiento
from_prime|프라임 후 수동 파킹|Manual park after priming|プライム後の手動格納|预挤出后手动放头|預擠出後手動放頭|Estacionamiento manual tras cebar
manual_park|수동 파킹|Manual parking|手動格納|手动放头|手動放頭|Estacionamiento manual
mounted|장착 상태 수동 프라임|Manual prime with tool|装着時手動プライム|已装头手动预挤出|已裝頭手動預擠出|Cebado manual con herramienta
unmounted|미장착 수동 프라임|Manual prime without tool|未装着時手動プライム|未装头手动预挤出|未裝頭手動預擠出|Cebado manual sin herramienta
step|구간|step|区間|段|段|tramo
speed|속도|speed|速度|速度|速度|velocidad
""".strip().splitlines())
}


def hint(key,lang):
    col = ('ko','en','ja','zh','zh_tw','es').index(lang)
    base,_,axis = key.rpartition('_')
    unit = _HINTS['speed'][col]+' (mm/min)' if axis=='f' else axis.upper()+' (mm)'
    if base in ('dock_59','dock_60') and axis!='f':
        unit = '(mm)'
    if axis=='f' and base in ('dock_11','dock_18'):
        role = _HINTS[base+'_speed'][col]
    elif base in _HINTS:
        role = _HINTS[base][col]
    elif base in ('change_tool','prepare_action'):
        role = _HINTS[base+'_01'][col]
    else:
        n = int(base.rsplit('_',1)[1])
        if base.startswith('prime_calibrate_'):
            tag = 'mounted' if n<3 else 'unmounted'
        elif base.startswith('park_'):
            tag = 'park' if base.count('_')==1 else ('from_prime' if n<=7 else 'manual_park')
        elif base.count('_')==2 and base.startswith('dock_') and n in (37,38):
            tag = 'manual_exit' if n==37 else 'manual_return'
        else:
            tag = 'wipe' if 38<=n<=58 else 'seat' if 20<=n<=27 else 'align'
        role = _HINTS[tag][col]+' '+_HINTS['step'][col]+' '+str(n)
    return role+' · '+unit



# Klipper loads this extra before any managed macro. The installed input is
# immutable across restarts. No config, Python or calibration files are written.
_SPEC_ID = None


def blocks(text):
    start = re.search(r'(?ms)^\[gcode_macro START_PRINT\][^\n]*\n.*?(?=^\[|^#\*#|\Z)', text)
    return ''.join(m[0].rstrip()+'\n' for m in DOCK_BLOCK.finditer(text)) + (
        start[0].rstrip()+'\n' if start else '')


def install_runtime(plan, changes):
    home = plan.home
    header = home/'printer_data/config/printer.cfg'
    extras = home/'klipper/klippy/extras'
    body = changes[header].decode('utf-8-sig')
    body = re.sub(r'(?m)^\[lugo_motion\][ \t]*\n(?:\n)?','',body)
    changes[header] = ('[lugo_motion]\n\n'+body).encode()
    profiles = plan.db['profiles'][plan.key]
    stock = {'profiles':{plan.key:profiles},
             'blocks':{h:plan.db['blocks'][h] for h in profiles.values()}}
    spec = dict(key=plan.key, stock=stock, source=blocks(plan.raw_input),
                installed=blocks(plan.output))
    payload = json.dumps(spec,ensure_ascii=False,sort_keys=True).encode()
    module = Path(__file__).read_bytes().replace(
        b'_SPEC_ID = None', b'_SPEC_ID = '+repr(hashlib.sha256(payload).hexdigest()).encode(),1)
    for suffix, content in (('.py',module),('.json',payload)):
        path = extras/('lugo_motion'+suffix)
        plan.require(not path.is_symlink() and path.resolve()==path, path.name)
        changes[path] = content
    path = home/'flex_xy151/route_pins.py'
    changes[path] += b'\nRACK_RUNTIME = True\n'


def preview(filename, spec_id=_SPEC_ID):
    file = Path(filename).resolve()
    home = file.parents[3]
    payload = file.with_suffix('.json').read_bytes()
    if hashlib.sha256(payload).hexdigest()!=spec_id:
        raise ValueError('lugo_motion.json')
    spec = json.loads(payload)
    key,stock = spec['key'],spec['stock']
    legacy = LegacyPositions(home,'',stock,unified=True) if key=='Wlegacy' else None
    p = Motion(home,stock,key,'',legacy)
    p.require(p.path.is_file() and p.state.is_file(), p.path.name)
    raw = spec['source']
    if legacy:
        raw = legacy.render(raw,{})
    result = p.render(raw,{})
    generation = hashlib.sha256((key+'\n'+result).encode()).hexdigest()
    feeds = {t:tuple(int(p.values[t,'dock_%02d_f'%j]) for j in (63,64,65)) for t in p.ends}
    return spec['installed'],result,dict(generation=generation, key=key,
        stations=p.ends, pins=p.pins, limits={t:p.service(t) for t in p.ends}, feeds=feeds)


def parse_sections(data):
    cfg = configparser.RawConfigParser(strict=False,inline_comment_prefixes=(';', '#'))
    cfg.read_string('\n'.join(line.split('#',1)[0] for line in data.split('\n')))
    return cfg


class ActiveMotion:
    def __init__(self, generation):
        self.generation = generation
        self.session = os.urandom(16).hex()

    def get_status(self,eventtime):
        return {'generation':self.generation,'session':self.session}


LOCK_TEXT = {
    "en": "Motion is locked. Check and correct the docking and parking coordinates and speeds, then run FIRMWARE_RESTART.",
    "ko": "동작이 잠겼습니다. 도킹·파킹 좌표와 속도를 확인하고 수정한 뒤 FIRMWARE_RESTART를 실행하세요.",
    "jp": "動作がロックされています。ドッキングとパーキングの座標と速度を確認・修正してから、FIRMWARE_RESTART を実行してください。",
    "zh_CN": "运动已锁定。请检查并修正取放工具时的坐标和速度，然后执行 FIRMWARE_RESTART。",
    "zh_TW": "運動已鎖定。請檢查並修正取放工具時的座標和速度，然後執行 FIRMWARE_RESTART。",
    "de": "Bewegungen sind gesperrt. Prüfe und korrigiere die Koordinaten und Geschwindigkeiten für das Andocken und Parken. Führe danach FIRMWARE_RESTART aus.",
    "fr": "Les mouvements sont verrouillés. Vérifiez et corrigez les coordonnées et les vitesses d’accostage et de stationnement, puis exécutez FIRMWARE_RESTART.",
    "es": "El movimiento está bloqueado. Comprueba y corrige las coordenadas y velocidades de acoplamiento y estacionamiento. Después, ejecuta FIRMWARE_RESTART.",
    "it": "Il movimento è bloccato. Controlla e correggi le coordinate e le velocità di aggancio e parcheggio, quindi esegui FIRMWARE_RESTART.",
    "pt": "O movimento está bloqueado. Verifique e corrija as coordenadas e as velocidades de acoplamento e estacionamento e depois execute FIRMWARE_RESTART.",
    "pt_BR": "O movimento está bloqueado. Verifique e corrija as coordenadas e as velocidades de acoplamento e estacionamento. Em seguida, execute FIRMWARE_RESTART.",
    "nl": "Beweging is geblokkeerd. Controleer en corrigeer de coördinaten en snelheden voor het aankoppelen en parkeren. Voer daarna FIRMWARE_RESTART uit.",
    "da": "Bevægelse er låst. Kontrollér og ret koordinater og hastigheder for tilkobling og parkering. Kør derefter FIRMWARE_RESTART.",
    "sv": "Rörelser är låsta. Kontrollera och korrigera koordinaterna och hastigheterna för dockning och parkering. Kör sedan FIRMWARE_RESTART.",
    "ru": "Движение заблокировано. Проверьте и исправьте координаты и скорости стыковки и парковки, затем выполните FIRMWARE_RESTART.",
    "uk": "Рух заблоковано. Перевірте й виправте координати та швидкості стикування й паркування, потім виконайте FIRMWARE_RESTART.",
    "pl": "Ruch jest zablokowany. Sprawdź i popraw współrzędne oraz prędkości dokowania i parkowania, a następnie wykonaj polecenie FIRMWARE_RESTART.",
    "cs": "Pohyb je zablokován. Zkontrolujte a opravte souřadnice a rychlosti dokování a parkování. Poté spusťte příkaz FIRMWARE_RESTART.",
    "sk": "Pohyb je zablokovaný. Skontrolujte a opravte súradnice a rýchlosti dokovania a parkovania. Potom spustite príkaz FIRMWARE_RESTART.",
    "sl": "Premikanje je zaklenjeno. Preverite in popravite koordinate in hitrosti priklopa in parkiranja, nato izvedite ukaz FIRMWARE_RESTART.",
    "hr": "Kretanje je blokirano. Provjerite i ispravite koordinate i brzine spajanja i parkiranja, a zatim izvršite naredbu FIRMWARE_RESTART.",
    "rs": "Kretanje je blokirano. Proverite i ispravite koordinate i brzine spajanja i parkiranja, a zatim izvršite komandu FIRMWARE_RESTART.",
    "bg": "Движението е блокирано. Проверете и коригирайте координатите и скоростите за скачване и паркиране, след което изпълнете FIRMWARE_RESTART.",
    "hu": "A mozgás zárolva van. Ellenőrizze és javítsa a dokkolás és a parkolás koordinátáit és sebességeit, majd futtassa a FIRMWARE_RESTART parancsot.",
    "et": "Liikumine on lukustatud. Kontrollige ja parandage dokkimise ja parkimise koordinaate ning kiirusi, seejärel käivitage käsk FIRMWARE_RESTART.",
    "lt": "Judėjimas užblokuotas. Patikrinkite ir pataisykite prijungimo ir pastatymo į stovą koordinates bei greičius, tada vykdykite komandą FIRMWARE_RESTART.",
    "tr": "Hareket kilitlendi. Takım alma ve park etme koordinatlarını ve hızlarını kontrol edip düzeltin, ardından FIRMWARE_RESTART komutunu çalıştırın.",
    "vi": "Chuyển động đã bị khóa. Hãy kiểm tra và chỉnh lại tọa độ và tốc độ khi gắn đầu in và đưa đầu in về giá, sau đó chạy lệnh FIRMWARE_RESTART.",
    "ar": "تم قفل الحركة. تحقّق من إحداثيات وسرعات تركيب الأداة وإعادتها إلى الحامل وصحّحها، ثم نفّذ الأمر FIRMWARE_RESTART.",
    "fa": "حرکت قفل شده است. مختصات و سرعت‌های اتصال ابزار و بازگرداندن آن به جایگاه را بررسی و اصلاح کنید، سپس فرمان FIRMWARE_RESTART را اجرا کنید.",
    "he": "התנועה נעולה. יש לבדוק ולתקן את הקואורדינטות והמהירויות של חיבור הכלי והחזרתו למעמד, ולאחר מכן להפעיל את הפקודה FIRMWARE_RESTART.",
    "de_formal": "Bewegungen sind gesperrt. Prüfen und korrigieren Sie die Koordinaten und Geschwindigkeiten für das Andocken und Parken. Führen Sie danach FIRMWARE_RESTART aus.",
    "ja": "動作がロックされています。ドッキングとパーキングの座標と速度を確認・修正してから、FIRMWARE_RESTART を実行してください。"
}


def lock_message(home, exc):
    lang = screen_language(home)
    texts = {k.lower().replace('-', '_'):v for k,v in LOCK_TEXT.items()}
    lang = {'zh':'zh_cn', 'zh_hant':'zh_tw','zh_hans':'zh_cn'}.get(lang,lang)
    text = texts.get(lang) or texts.get(lang.split('_')[0],texts['en'])
    name, _, field = str(exc).split(' · ',2)
    return 'LUGO_MOTION_LOCK ' + name + ' · ' + field + ' · ' + text


# Extract only the fields owned by the validated rack template. Never copy
# coordinates or speeds from a live macro into the profile or service pins.
_ROUTE_FIELD = re.compile(
    r'(?mi)^[ \t]*G0?[01][ \t]+(?=[^#;\n]*?(?<!\S)[XY])[^#;\n]*'
    r'|(?<!\S)(?:EXIT_X|APPROACH_X|APPROACH_F)=[+-]?[\d.]+'
    r'|{%\s*set exits = \[[^\n]*?\]\s*%}')
_ROUTE_NUMBER = re.compile(r'(?i)(?<!\S)([XYF])[+-]?[\d.]+(?=\s|{%|$)')


def live_route(section, installed, active, live):
    retry = section.startswith('gcode_macro _TOOL_RETRY_')
    if live == installed:
        return active
    if retry:
        # The complete retry template is pinned, including its branching.
        def shape(body):
            return _ROUTE_NUMBER.sub(r'\1#', body)
        if shape(live) != shape(installed):
            raise ValueError(section)
        return active
    before = list(_ROUTE_FIELD.finditer(installed))
    after = list(_ROUTE_FIELD.finditer(active))
    current = list(_ROUTE_FIELD.finditer(live))
    if len(current)!=len(before) or len(after)!=len(before):
        raise ValueError(section)
    def shape(value):
        if value.startswith('{%'):
            return 'exits'
        if value.lstrip().upper().startswith('G'):
            return _ROUTE_NUMBER.sub(r'\1#', value.strip())
        return value.split('=')[0]
    for old, new, now in reversed(list(zip(before, after, current))):
        if shape(now[0])!=shape(old[0]) or shape(old[0])!=shape(new[0]):
            raise ValueError(section)
        live = live[:now.start()]+new[0]+live[now.end():]
    return live


def load_config(config):
    printer = config.get_printer()
    home = Path(__file__).resolve().parents[3]
    label = station_error(home).replace('tool_position.cfg','tool_motion_*.cfg')
    try:
        installed, active, meta = preview(__file__)
        old, new = parse_sections(installed),parse_sections(active)
        live = config.fileconfig
        if old.sections()!=new.sections():
            raise ValueError('T1–T4')
        pending = []
        for section in old.sections():
            if not live.has_section(section) or printer.lookup_object(section,None) is not None:
                raise ValueError(section)
            if old.options(section)!=new.options(section):
                raise ValueError(section)
            for opt,val in old.items(section):
                updated = new.get(section,opt)
                if opt=='gcode':
                    updated = live_route(section, val, updated, live.get(section,opt))
                elif not section.startswith('gcode_macro _TOOL_RETRY_'):
                    continue
                elif opt not in ('variable_retry_x','variable_retry_y','variable_retry_exit',
                                  'variable_retry_exit_feeds','variable_service_exit_feed',
                                  'variable_park_exit') and live.get(section,opt)!=val:
                    raise ValueError(section+' · '+opt)
                if live.get(section,opt)!=updated:
                    pending.append((section,opt,updated))
        for section,opt,value in pending:
            live.set(section,opt,value)
        printer.lookup_object('configfile')._build_status_config(config)
        motion = ActiveMotion(meta['generation'])
        # Keep the validated runtime rendering separate from editable live macros.
        motion.manual_routes = {name: new.get(name, 'gcode') for name in new.sections()
                                if re.fullmatch(r'gcode_macro (?:PARK_[0-3]|PREPARE_ACTION)', name)}
        motion.auxiliary = meta['key'].endswith('toolhead')
        return motion
    except MotionRangeError as exc:
        import logging
        logging.exception("LUGO_MOTION_LOCK")
        raise config.error(lock_message(home, exc)) from exc
    except Exception as exc:
        import logging
        logging.exception('LUGO_MOTION')
        detail = str(exc) if isinstance(exc,ValueError) else type(exc).__name__
        raise config.error(detail if 'cfg ·' in detail else label+' · '+detail) from exc
