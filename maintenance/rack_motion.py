"""Compile per-profile rack settings. Never derive executable code from INI values."""
import configparser
import json
import re

from install_toolhead_variant import (LegacyPositions, DOCK_BLOCK, dock_profile,
    dock_digest, manual_feed_block, clean_aux_dock, station_error)


class Motion(LegacyPositions):
    axis = re.compile(r'(?i)(?<!\S)([XY])([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|\{%|$)')
    feed = re.compile(r'\bF(\d+)(?=\s|$)')
    retry = '_TOOL_RETRY_'

    def __init__(self, home, assets, key, source, legacy=None):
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
        db = json.loads((assets/'dock_retry_paths.json').read_bytes())['installed_stock']
        self.stock = {}
        for name, h in db['profiles'][key].items():
            body = manual_feed_block(name, db['blocks'][h])
            if key.endswith('toolhead') and name.startswith('DOCK_TOOL_'):
                body = clean_aux_dock(body)
            self.stock[name] = body
        if dock_profile(source)==key and 'variable_retry_exit_feeds:' in source:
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
        self.validate()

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
        lines = []
        for station in ('common','T1','T2','T3','T4'):
            lines.append('['+self.header+'.'+station+']')
            keys = [k for t,k in self.defaults if t==station]
            for k in sorted(keys,key=lambda k:self.field(k)==k):
                lines.append(self.field(k)+' = '+self.number(self.values[station,k]))
            lines.append('')
        return '\n'.join(lines).encode()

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
        for k,raw in fields.items():
            self.require(re.fullmatch(r'\d{1,5}(?:\.\d{1,4})?',raw),'.'.join(k))
        return {k:float(raw) for k,raw in fields.items()}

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
            self.incoming = self.parse(self.path.read_text(encoding='utf-8-sig')) if self.path.exists() else self.previous.copy()
        except (configparser.Error,UnicodeError,KeyError,TypeError,json.JSONDecodeError) as exc:
            raise ValueError(self.error) from exc
        self.values = self.incoming.copy()
        changed = {}
        if self.legacy and self.state.exists() and self.legacy.path.exists():
            # The Wlegacy source backup may predate this motion file.
            # Once migrated, use its settings instead of re-importing old feeds.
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
                    value = float(row[axis][0])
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
        if not self.path.exists() or self.migrate_names or self.incoming!=self.values:
            changes[self.path] = self.serialize()
        snapshot = json.dumps({'applied':self.serialize().decode(),'retry':self.next_retry},sort_keys=True).encode()
        if not self.state.exists() or self.state.read_bytes()!=snapshot:
            changes[self.state] = snapshot
        return text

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
        if not self.legacy and self.values == self.defaults:
            return
        feeds = {t:self.service(t) for t in self.ends}
        key = 'AUX_PINS' if self.key.endswith('toolhead') else 'PINS'
        other = 'PINS' if key=='AUX_PINS' else 'AUX_PINS'
        changes[path] = (f'{key} = {self.pins!r}\n{other} = {{}}\nSTATIONS = {self.ends!r}\n'
                         f'SERVICE_LIMITS = {feeds!r}\n').encode()
