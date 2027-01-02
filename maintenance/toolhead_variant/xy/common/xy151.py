import hashlib,json,os,sys,subprocess,time,math
from pathlib import Path
from recovery import trip
import route_pins
from route_pins import PINS,AUX_PINS
import xy_paths as paths
import xy_complex,xy_focus
import xy_policy as policy
from xy_query import while_querying
from load_protection import LegGuard,LoadClassifier,StraightReview
if policy.RECOVERY53:
    from flex_recover53 import Isolated,cal_hold
else:
    class Isolated(Exception):
        pass
from engine import CANDIDATES,FINAL_SWEEP,calibration_temperatures_ok,check_pair,retry_safe,InsufficientSamples,save,load,commit,digest,key,Observer,SPEEDS
ROOT=Path(__file__).resolve().parent
STATUS=ROOT/'status.json'
PROFILE=ROOT/'xy_motor_calibration_shared.json'
STOP=ROOT/'stop'
DIRTY=ROOT/'restore_required.json'
TOOLS=('T1','T2','T3','T4')
# One CLI process per job. Only the lock-owning worker sets this.
TARGET=None
RETURNING=False

def profile_for(tool):
    if tool not in TOOLS: raise ValueError('툴 번호 오류')
    return PROFILE


def check_motion(d):
    if not getattr(route_pins,'RACK_RUNTIME',False):
        if (ROOT.parent/'klipper/klippy/extras/lugo_motion.json').exists():
            raise ValueError('서비스 경로 불일치')
        return
    state = d.query('lugo_motion')['lugo_motion']
    active, session = state['generation'], state['session']
    if not getattr(route_pins,'MOTION_ID',None):
        import runpy
        path = ROOT.parent/'klipper/klippy/extras/lugo_motion.py'
        _,_,meta = runpy.run_path(str(path))['preview'](path)
        if (active!=meta['generation'] or set(meta['stations'])!=set(TOOLS)
                or meta['key'].endswith('toolhead')!=policy.AUXILIARY
                or meta['key']!=getattr(route_pins,'RACK_KEY',None)
                or meta['key'][0]!=policy.MODEL):
            raise ValueError('서비스 경로 불일치')
        dest = AUX_PINS if policy.AUXILIARY else PINS
        dest.clear()
        dest.update(meta['pins'])
        route_pins.STATIONS = meta['stations']
        route_pins.SERVICE_LIMITS = meta['limits']
        route_pins.EXIT_FEEDS = meta['feeds']
        route_pins.MOTION_SESSION = session
        route_pins.MOTION_ID = active
    if not active or active!=route_pins.MOTION_ID or not session or session!=route_pins.MOTION_SESSION:
        raise ValueError('서비스 경로 불일치')


def station(tool):
    if hasattr(route_pins, 'STATIONS'):
        return route_pins.STATIONS[tool]
    return policy.DOCK, policy.EXIT, policy.PARK

def route(d,tool,*,parking=False,display=None):
    if tool not in TOOLS: raise ValueError('툴 선택 필요')
    if display is None:check_motion(d)
    slot=TOOLS.index(tool)
    names=['gcode_macro _TOOL_RETRY_'+a+'_XY_'+tool for a in ('DOCK','PARK')]
    st=d.query('toolhead',*names) if display is None else display
    t=st['toolhead']
    if not (t['axis_maximum'][0]>=policy.RACK_MIN and t['axis_maximum'][1]>=252
            and all(v<=20 for v in t['axis_minimum'][:2])):
        raise ValueError('거치대 범위 확인 필요')
    cfg=(d.rpc('objects/query',objects={'configfile':['config']})[0]['status'] if display is None else display)['configfile']['config']
    for name in names:
        body=cfg[name]['gcode'].strip()
        canonical='\n'.join(line.strip() for line in body.splitlines())
        route_id=name.split('_RETRY_')[1]
        if not isinstance(st[name],dict) or hashlib.sha256(canonical.encode()).hexdigest() != (AUX_PINS if policy.AUXILIARY else PINS)[route_id]:
            raise ValueError(tool+' 서비스 경로 불일치')
    # Macro variables are outside the verified G-code bodies. Compare
    # both endpoints to the signed-off commands before starting motion.
    import re
    def moves(name):
        return re.findall(r'(?m)^\s*G1 ([XY])(\d+(?:\.\d+)?) F\{?(\d+)','\n'.join(line.strip() for line in cfg[name]['gcode'].splitlines()))
    if hasattr(route_pins, 'STATIONS'):
        x, exits, park_x = station(tool)
        if (not isinstance(exits,(tuple,list)) or len(exits)!=3
                or any(type(v) not in (int,float) or not math.isfinite(v)
                       or not t['axis_minimum'][0]<=v<=t['axis_maximum'][0]
                       for v in (x,*exits,park_x))
                or not x>exits[0]>exits[1]>exits[2]):
            raise ValueError(tool+' 도킹 경로 불일치')
        limits = getattr(route_pins, 'SERVICE_LIMITS', {}).get(tool, (30000,6000,(2400,700,5000)))
        if (len(limits)!=3 or len(limits[2])!=3 or
                any(type(v) is not int or not 100<=v<=cap
                    for v,cap in zip((*limits[:2],*limits[2]),(30000,6000,2400,700,5000)))):
            raise ValueError(tool+' 서비스 경로 불일치')
        for name in names:
            for line in cfg[name]['gcode'].splitlines():
                if line.strip().startswith('G1 '):
                    for axis,val in re.findall(r'\b([XY])([\d.]+)',line):
                        i='XY'.index(axis)
                        if not t['axis_minimum'][i] <= float(val) <= t['axis_maximum'][i]:
                            raise ValueError('거치대 범위 확인 필요')
    dock=moves(names[0])[-2:]
    r=st[names[0]]
    if getattr(route_pins,'MOTION_ID',None):
        if tuple(r.get('retry_exit_feeds',())) != route_pins.EXIT_FEEDS[tool]:
            raise ValueError(tool+' 서비스 경로 불일치')
    if ([axis for axis,_,_ in dock]!=['Y','X'] or float(dock[1][1])!=station(tool)[0]
            or (r.get('retry_x'),r.get('retry_y'),r.get('retry_exit'))!=(station(tool)[0],float(dock[0][1]),list(station(tool)[1]))):
        raise ValueError(tool+' 도킹 경로 불일치')
    exit_path=st[names[1]].get('park_exit')
    tail=moves(names[1])[-4:]
    if (not isinstance(exit_path,(list,tuple)) or len(exit_path)!=4
            or [axis for axis,_,_ in tail]!=['X','Y','X','X']
            or any(not isinstance(pair,(list,tuple)) or len(pair)!=2
                   or any(type(v) not in (int,float) or not math.isfinite(v) for v in pair)
                   or tuple(pair)!=(float(move[1]),int(move[2])) for pair,move in zip(exit_path,tail))
            or exit_path[-1][0]!=station(tool)[2]):
        raise ValueError(tool+' 파킹 경로 불일치')
    return exit_path[1][0] if parking else r['retry_y']


def available(d):
    # Share only this read-only menu snapshot. Pickup and parking must
    # independently reload live data and validate the motion generation.
    check_motion(d)
    objects={'toolhead':['axis_minimum','axis_maximum'],'configfile':['config']}
    objects.update({'gcode_macro _TOOL_RETRY_'+a+'_XY_'+t:None
                    for a in ('DOCK','PARK') for t in TOOLS})
    display=d.rpc('objects/query',objects=objects)[0]['status']
    valid=[]
    for tool in TOOLS:
        try: route(d,tool,display=display)
        except (KeyError,TypeError,ValueError,IndexError):continue
        valid.append(tool)
    return valid

def request(args):
    if not args:return None
    if len(args)==3 and args[0]=='--tool' and args[1] in TOOLS and args[2]=='--return-to-origin':
        return args[1]
    raise ValueError('선택 툴과 원래 거치대 복귀 옵션 확인 필요')

def mounted_args(args):
    if len(args)==2 and args[0] in ('--mounted','--confirm-mounted') and args[1] in TOOLS:
        return args[1],args[0]=='--confirm-mounted'
    return None,False

def verify_start(d,mode,selected):
    if selected is None:
        if mode!='T1':raise ValueError('장착 상태 변경 또는 툴 미선택')
    else:
        if mode!='empty':raise ParkRequired('장착 상태 변경 · 툴을 다시 확인하세요.')
        route(d,selected)

def info(state,message,progress=0,groups=None,alerts=None):
    return dict(target_tool=TARGET,return_to_origin=RETURNING,state=state,enabled=state=='ready',message=message,progress=progress,
                groups=groups or {},alerts=alerts or [])

def reg(d,a,r):
    import re
    msgs=d.gc('DUMP_TMC STEPPER=stepper_'+a.lower()+' REGISTER='+r)
    return int(re.search(r+ r':\s*([0-9a-fA-F]{8})',' '.join(msgs))[1],16)

class ParkRequired(ValueError):
    pass

def preflight(d, *, allow_home=False, z_plan=None, expected="T1"):
    if (ROOT/"fault.json").exists(): raise ValueError("이상 기록 잠금. 현장 점검 필요")
    if DIRTY.exists(): raise ValueError('SGT 및 모드 복원 확인 필요')
    st=(d.tool_snapshot if policy.AUXILIARY else d.query)('webhooks','print_stats','toolhead',d.sensor,d.tool,'virtual_sdcard','pause_resume','gcode_move','idle_timeout','motion_report',*d.heaters)
    job=st['print_stats']['state']
    ended=(job in ('complete','cancelled') and st['virtual_sdcard'].get('file_path',True) is None)
    if ended and allow_home:
        ended=(st['idle_timeout']['state'] in ('Idle','Ready')
               and st['motion_report']['live_velocity']==0 and st['motion_report']['live_extruder_velocity']==0)
    if st['webhooks']['state']!='ready' or not (job=='standby' or ended) or st['virtual_sdcard']['is_active'] is not False or st['pause_resume']['is_paused'] is not False:
        raise ValueError('대기 상태에서만 가능합니다')
    if not calibration_temperatures_ok(st,d.heaters):
        raise ValueError('히터 목표 0°C · 노즐 80°C 미만 · 베드 50°C 미만 필요')
    cfg=d.rpc('objects/query',objects={'configfile':['settings']})[0]['status']['configfile']['settings']
    names=['printer','stepper_x','stepper_y','tmc5160 stepper_x','tmc5160 stepper_y']
    if not all(n in cfg for n in names) or cfg['printer']['kinematics']!='cartesian':
        raise ValueError('TMC5160 Cartesian 전용')
    policy.verify_layout(cfg)
    original={}
    snapshot={n:dict(cfg[n]) for n in names}
    for a in 'XY':
        g=reg(d,a,'GCONF')
        chop=reg(d,a,'CHOPCONF')
        cool=d.cool(a)
        if cool & ~(0x7f<<16):
            raise ValueError('COOLCONF 설정 확인 필요')
        sgt=(cool>>16)&127
        if sgt not in (0,1,*CANDIDATES): raise ValueError('지원하지 않는 SGT 보정')
        if g not in (8,12) or chop not in (0x14608153,0x14410153):
            raise ValueError('드라이버 기준 설정 확인 필요')
        if g==12:
            raise ValueError('StealthChop 고정 상태입니다. SpreadCycle 필요')
        snapshot['tmc5160 stepper_'+a.lower()]['_chop']=chop
        original[a]=(g,sgt)
    attached=st[d.sensor]['filament_detected']
    slot=st[d.tool]['active_tool']
    if st[d.tool]['changing']:
        raise ValueError('툴 교체 완료 후 다시 확인하세요.')
    if type(attached)!=bool or type(slot)!=int or slot not in (-1,0,1,2,3) or (not attached and slot!=-1):
        raise ValueError('툴 번호와 장착 센서 불일치')
    if attached:
        observed=TOOLS[slot] if slot>=0 else 'unidentified'
        if expected is not None and observed!=expected:
            raise ParkRequired('장착 툴이 변경되었습니다. 실제 장착 툴을 다시 확인하세요.')
        expected=observed
    t=st['toolhead']
    if t['homed_axes']!='xyz':
        if not allow_home:
            raise ValueError('XYZ 홈 확인 필요')
        if attached and 'z' in t['homed_axes'] and t['position'][2]<20:
            raise ValueError('XY 원점 미확인 · Z 안전거리 부족')
        if (t['extruder']!='extruder' or t['max_accel']!=16000 or t['max_velocity']!=1100
            or st['gcode_move']['speed_factor']!=1):
            raise ValueError('이동 설정 확인 필요')
    else:
        if t['position'][2]<20:
            if not allow_home and z_plan is None:
                raise ValueError('Z 안전거리 부족')
            x,y,z=t['position'][:3]
            g=st['gcode_move']
            if not (10<=x<=policy.SAFE_X and 10<=y<=policy.SAFE_Y and 0<=z<20<t['axis_maximum'][2]-1
                    and t['extruder']=='extruder' and t['max_accel']==16000 and t['max_velocity']==1100
                    and g['speed_factor']==1 and len(g.get('gcode_position',[]))>=3
                    and all(abs(a-b)<.001 for a,b in zip(g['gcode_position'][:3],(x,y,z)))):
                raise ValueError('Z 안전거리 자동 확보 불가. 위치, 오프셋 및 이동 한계 확인')
            if z_plan is not None:
                z_plan.append((x,y))
        else:
            t=d.state(attached,slot)
    if not all(t['axis_minimum'][i]<=20 and t['axis_maximum'][i]>=policy.REACH[i] for i in (0,1)):
        raise ValueError('시험 범위 확인 필요')
    tool=expected if attached else 'empty'
    fp=digest(['XY_SHARED',2,{n:cfg[n] for n in names}])
    # Read the driver's configured RMS values only during calibration, not UI polls.
    if not allow_home and all('run_current' in snapshot[n] for n in names[-2:]):
        live=d.query(*names[-2:])
        for n in names[-2:]:
            for k in ('run_current','hold_current'):
                configured=snapshot[n].get(k)
                if configured is None or not abs(float(live[n][k])-configured)<.04:
                    snapshot=None
                    break
            if snapshot is None:break
    d.health_config=snapshot
    return tool,fp,original

def restore(d,original):
    errors=[]
    for a,(g,sgt) in original.items():
        try:
            d.setsg(a,sgt)
        except Exception as e: errors.append(str(e))
        try:
            if g==12: d.gc('SET_TMC_FIELD STEPPER=stepper_'+a.lower()+' FIELD=en_pwm_mode VALUE=1')
            if reg(d,a,'GCONF')!=g or d.cool(a)!=((sgt&127)<<16): errors.append(a)
        except Exception as e: errors.append(str(e))
    if errors: raise RuntimeError('복원 확인 실패 '+str(errors))

def cancel():
    if (ROOT/"fault.json").exists(): raise ValueError("이상 기록 잠금")
    if STOP.exists(): raise InterruptedError('후속 이동 취소')

def permit(d):
    cancel()
    check_motion(d)
    if (ROOT/'fault.json').exists() or DIRTY.exists() or d.sensor_changed:
        raise ValueError('잠금 또는 툴 센서 변경')

def service_move(d, command):
    # state() requires a 100% starting factor. Set an absolute override only for
    # this move, finish it, then restore before any subsequent state check.
    # The enclosing SAVE/RESTORE also handles script errors and cancellation.
    d.gc('M220 S80\n'+command+'\nM400\nM220 S100')


def pickup(d,tool,progress=None):
    guard_ready(d)
    y=route(d,tool)
    slot=TOOLS.index(tool)
    t=d.state(False,-1)
    if t['axis_maximum'][0]<policy.RACK_MIN or t['axis_maximum'][1]<252 or d.sensor_changed:
        raise ValueError('도킹 범위 또는 센서 확인 필요')
    cancel()
    if progress:progress('baseline',tool+' 거치대로 이동 준비',paths.DOCK)
    d.s.settimeout(45)
    d.gc('SAVE_GCODE_STATE NAME=XY151_PICK')
    try:
        d.state(False,-1)
        permit(d)
        d.gc('G90\nCHECK_TOOL_STATE STATE=DETACHED')
        d.state(False,-1)
        permit(d)
        approach, _, exit_feeds = getattr(route_pins, 'SERVICE_LIMITS', {}).get(tool,(30000,6000,(2400,700,5000)))
        service_move(d,f'_TOOL_RETRY_DOCK_XY_{tool} SERVICE=1 APPROACH_F={approach}')
        if progress:progress('baseline',tool+' 도킹 완료 · 결합 확인 중',paths.DOCK)
        for _ in range(3):
            cancel()
            time.sleep(.2)
            d.at(d.state(True,-1,True),(station(tool)[0],y))
        cancel()
        d.gc(f'CHECK_TOOL_STATE STATE=ATTACHED\nSET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE={slot}')
        d.sensor_changed=False
        d.monitor(True)
        for x,f in zip(station(tool)[1],exit_feeds):
            cancel()
            d.state(True,slot,True)
            permit(d)
            service_move(d,'G1 X%s F%d'%(str(x) if hasattr(route_pins, 'STATIONS') else '%g'%x,f))
            d.at(d.state(True,slot,True),(x,y))
        cancel()
        d.state(True,slot,True)
        permit(d)
        service_move(d,policy.CENTER_CMD+' F6000')
        d.at(d.state(True,slot),paths.CENTER)
    finally:
        d.gc('RESTORE_GCODE_STATE NAME=XY151_PICK MOVE=0')
        d.s.settimeout(10)

def guard_ready(d,wait=False):
    # During calibration the guard deliberately suspends itself until
    # restore_required.json disappears. Wait for a fresh idle status.
    for _ in range(16 if wait else 1):
        permit(d)
        state=d.query('flex_xy_guard')['flex_xy_guard']['state']
        if state in ('armed','needs_calibration'):return
        if state!='locked' or not wait:break
        time.sleep(.1)
    raise ValueError('출력 감시 잠금 또는 상태 확인 필요')

def park(d,tool):
    guard_ready(d,wait=True)
    slot=TOOLS.index(tool)
    y=route(d,tool,parking=True)
    d.s.settimeout(45)
    d.gc('SAVE_GCODE_STATE NAME=XY151_PARK')
    try:
        guard_ready(d)
        d.at(d.state(True,slot),paths.CENTER)
        permit(d)
        approach = getattr(route_pins, 'SERVICE_LIMITS', {}).get(tool,(30000,6000,()))[1]
        service_move(d,f'G90\nCHECK_TOOL_STATE STATE=ATTACHED\n_TOOL_RETRY_PARK_XY_{tool} SERVICE=1 APPROACH_F={approach}')
        for _ in range(3):
            cancel()
            time.sleep(.2)
            d.at(d.state(False,slot,True),(station(tool)[2],y))
        cancel()
        d.gc('CHECK_TOOL_STATE STATE=DETACHED\nSET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=-1')
        d.sensor_changed=False
        d.monitor(False)
        d.at(d.state(False,-1,True),(station(tool)[2],y))
        permit(d)
        service_move(d,policy.CENTER_CMD+' F6000')
        d.at(d.state(False,-1),paths.CENTER)
        permit(d)
    finally:
        d.gc('RESTORE_GCODE_STATE NAME=XY151_PARK MOVE=0')
        d.s.settimeout(10)

def old_profile_matches(profile,fp):
    return len(load(profile,fp))==4*len(SPEEDS)

def start_preflight(d,selected_tool,mounted,confirm):
    if mounted is not None and (mounted not in TOOLS or selected_tool is not None):
        raise ValueError('장착 툴 선택 오류')
    if confirm and not mounted:raise ValueError('장착 툴 확인 필요')
    expected='unidentified' if confirm else (mounted or 'T1')
    result=preflight(d,allow_home=True,expected=expected)
    if mounted:
        if result[0]!=expected:raise ValueError('장착 상태 변경')
    else:
        verify_start(d,result[0],selected_tool)
    return result

class VerifiedResume(dict):
    @classmethod
    def from_700(cls,root,stamp,history):
        from engine import fit
        prior=cls()
        prior.history=list(history)
        for index in range(1,5):
            path=root/f'candidate-{index}-run-{stamp}.jsonl'
            rows=list(map(json.loads,path.read_text().splitlines()))
            if not retry_safe(rows) or any(r['sgt']!=index or r['attempt'] not in (0,1)
                    or r['pass'] not in range(4) for r in rows):
                raise ValueError('재개 기록 이상')
            retried={r['key'] for r in rows if r['attempt']}
            rows=[r for r in rows if r['attempt'] or r['key'] not in retried]
            if index==4:
                rows=[r for r in rows if abs(int(r['key'].split('/')[-1]))<700]
                expected={key('XY',a,v*s,'cruise') for a in 'XY' for v in SPEEDS if v<700 for s in (-1,1)}
                if set(fit(rows))!=expected:raise ValueError('재개 구간 누락')
            prior[index]=rows
        return prior

def focus_ready(target,fp,orig):
    if target!='T1' or not old_profile_matches(PROFILE,fp):raise ValueError('T1과 유효한 공통 보정 필요')
    data=json.loads(PROFILE.read_text())
    if (data.get('source_tool')!=target or data.get('policy')!=2 or
            any(orig[a]!=(8,data['sgt'][a]) for a in 'XY')):
        raise ValueError('기존 T1 감도와 구동 모드 확인 필요')

class FirstLoad:
    """XY candidate screening only. No commands, retries or direction changes."""
    def __init__(self,enabled):
        self.enabled=enabled
        self.first=True
        self.since=None
        self.clean=0

    def observe(self,row):
        valid=row['valid']
        bad=row['flag'] or row['sg']==0
        if row['decision']=='suspect':
            return 'stop'
        if self.since is not None:
            dt=row['t']-self.since
            if (not valid or bad or not 0<row['sg']<1023 or row['decision']=='watch'
                    or dt<=0 or (self.clean<3 and dt>.12)):
                return 'stop'
            self.clean+=1
            return 'recovered' if self.clean==3 else 'observing'
        if not valid:return 'ignored'
        first=self.first
        self.first=False
        if not bad:return 'normal'
        if not (self.enabled and first and row['decision']=='unavailable'):
            return 'stop'
        self.since=row['t']
        return 'pending'

    def exclude(self):
        if self.since is None:return False
        if self.clean<8:
            raise ValueError('첫 부하 신호 이후 정상 표본 부족 · 후속 이동 차단')
        return True

class StraightCheckpoint:
    # Explicitly opened by the supervised repair job, never by a normal start.
    def __init__(self,root,hashes,fp,position):
        from engine import fit,rank_axis,choose,cross_validate
        self.fp=fp
        self.position=position
        self.scores={a:{1:dict(score=None,reason='50 mm/s 저속 여유 부족')} for a in 'XY'}
        def read(prefix):
            name=prefix+'run-1797315349262336213.jsonl'
            raw=(root/name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=hashes[name]:raise ValueError('직선 기록 변경')
            rows=[json.loads(line) for line in raw.splitlines()]
            required={key('XY',a,v*sign,'cruise') for a in 'XY' for v in SPEEDS for sign in (-1,1)}
            if (not retry_safe(rows) or set(fit(rows))!=required
                or any(r['pass'] not in range(4) or r['attempt']!=0 or r['key'] not in required for r in rows)):
                raise ValueError('재개용 직선 기록 이상')
            return rows
        for i in range(2,8):
            rows=read(f'candidate-{i}-')
            for a in 'XY':self.scores[a][i]=rank_axis(rows,a,i)
        self.selected=choose(self.scores)
        self.rows=read('')
        if any(r['sgt']!=self.selected[r['key'].split('/')[1]] for r in self.rows):
            raise ValueError('독립 검증 감도 불일치')
        cross_validate(self.scores,self.selected,self.rows)


def save_load_event(log,rows,tool,fp,reason):
    # Written only after the normal stop and restoration sequence.
    last=rows[-1]
    segment=[r for r in rows[-64:] if all(r[k]==last[k] for k in
             ('key','sgt','attempt','pass')) and 0<=last['t']-r['t']<=1.0]
    save(ROOT/('load-event-'+log.stem+'.json'),dict(
        source=log.name,tool=tool,fingerprint=fp,reason=reason,
        contact_confirmed=None,position_loss_confirmed=None,
        timestamp=time.time(),samples=segment))

def calibrate(d,selected_tool=None,mounted=None,confirm=False,prior=None,notes=None,focus=None,low_only=False):
    if prior is not None:raise ValueError("이전 좌표의 측정 기록은 재개할 수 없습니다. 새 보정을 시작하세요.")
    if low_only and (not policy.RECOVERY53 or mounted!='T2' or prior or selected_tool or focus):
        raise ValueError('저속 점검은 장착 T2 전용')
    if notes is None:notes=[]
    rejected=[]
    mode,fp,orig=start_preflight(d,selected_tool,mounted,confirm)
    target=selected_tool or mounted or 'T1'
    expected=mode if mode!='empty' else 'T1'
    profile=profile_for(target)
    if focus:
        if focus not in xy_focus.MODES or mounted!='T1' or prior or selected_tool:
            raise ValueError('장착된 T1 전용 검사')
        focus_ready(target,fp,orig)
    checkpoint=prior if isinstance(prior,StraightCheckpoint) else None
    if checkpoint:
        if (mounted!='T1' or mode!='T1' or selected_tool or confirm or fp!=checkpoint.fp
            or orig!={'X':(8,2),'Y':(8,2)} or PROFILE.exists()):
            raise ValueError('재개 조건 또는 기존 설정 불일치')
        d.at(d.state(True,0),checkpoint.position)
        notes.extend(['후보 제외 · X축 +1 · 저속 여유 부족','후보 제외 · Y축 +1 · SG 0 반복',
                      '기존 직선 측정 48구간 재검증 · 복합 경로 재개'])
    elif prior:
        restart700=isinstance(prior,VerifiedResume) and max(prior)==4 and confirm
        if mounted!='T1' or (confirm and not restart700) or selected_tool or not old_profile_matches(profile,fp):
            raise ValueError('재개할 툴 또는 설정 불일치')
        resume_index=max(prior)
        if resume_index not in (3,4):raise ValueError('재개 후보 확인 필요')
        resume_speed=700 if restart700 else {3:700,4:350}[resume_index]
        if restart700:
            from engine import fit
            if len(prior)!=4 or len(fit(prior[4]))!=44 or any(
                    abs(int(r['key'].split('/')[-1]))>=700 for r in prior[4]):
                raise ValueError('재개 표본 확인 필요')
            notes.extend(prior.history)
        d.at(d.state(True,-1 if confirm else 0),[policy.RESUME_X[0 if resume_speed==700 else 1],paths.CENTER[1]])
    flow=paths.Workflow(bool(selected_tool))
    retries=[]
    def progress(state,message,stage,fraction=0,repeat=0,retry=0,sweep=0,axis=None):
        if retry and repeat==1 and (not retries or retries[-1]!=message):
            retries.append(message)
        status=info(state,message)
        status.update(flow.fields(stage,fraction,repeat),sweep=sweep,axis=axis,retry_index=retry,retry_count=len(retries),target_tool=target,return_to_origin=bool(selected_tool))
        save(STATUS,status)
    def report(name,part,j,v,retry=0):
        progress('verifying' if j==4 else 'measuring',f'{target} {name} {v} mm/s {j}/4',name,part,j,retry)
    attached=mode!='empty'
    recovered=False
    def check(home=False):
        cancel()
        if (ROOT/'fault.json').exists():raise ValueError('이동 잠금')
        st=d.state(attached,TOOLS.index(target) if attached and not confirm else -1,
                   **({'xy_recovery':True} if home else {}))
        if d.sensor_changed: raise ValueError('툴 센서 변경')
        return st
    d.s.settimeout(10)
    d.monitor(attached)
    cancel()
    if d.sensor_changed: raise ValueError('툴 센서 변경')
    progress('homing','XYZ 원점을 확인하고 있습니다.',paths.HOME)
    d.s.settimeout(120)
    try:
        cancel()
        d.gc('HOME_CHECK\nM400')
    finally:
        d.s.settimeout(10)
    cancel()
    if d.sensor_changed: raise ValueError('툴 센서 변경')
    z_plan=[]
    if preflight(d,z_plan=z_plan,expected=expected)!=(mode,fp,orig):
        raise ValueError('원점 확인 중 툴 또는 설정 변경')
    if z_plan:
        progress('homing','Z20 안전거리를 확보하고 있습니다.',paths.HOME,.8)
        cancel()
        if d.sensor_changed: raise ValueError('툴 센서 변경')
        d.gc('SAVE_GCODE_STATE NAME=XY151_Z')
        try:
            cancel()
            d.gc('G90\nG1 Z20 F1200\nM400')
        finally:
            d.gc('RESTORE_GCODE_STATE NAME=XY151_Z MOVE=0')
        cancel()
        if d.sensor_changed: raise ValueError('툴 센서 변경')
        if preflight(d,expected=expected)!=(mode,fp,orig):
            raise ValueError('Z 이동 중 툴 또는 설정 변경')
        end=check()['position']
        if any(not abs(a-b)<.01 for a,b in zip(end,(*z_plan[0],20))):
            raise ValueError('Z 안전거리 도달 확인 실패')
    if focus:
        def update(label,feed,accel,i,total,j):
            count=f'{j+1}/4' if j<4 else f'추가 {j-3}/{xy_focus.EXTRA}'
            message=f'{label} · {feed} mm/s · {accel} mm/s² · {count}'
            save(STATUS,dict(info('measuring',message,int(100*(i*4+min(j,3))/(total*4))),
                             focus=focus,stage=label,condition=i+1,conditions=total))
        def verify_focus():
            cancel()
            if d.sensor_changed:raise ValueError('툴 센서 변경')
            for a in 'XY':
                if d.cool(a)!=orig[a][1]<<16 or reg(d,a,'GCONF')!=8:
                    raise ValueError('집중 검사 중 드라이버 변경')
        try:
            data=xy_focus.run(d,focus,-1 if confirm else 0,ROOT,DIRTY,update,cancel,verify_focus)
            if preflight(d,expected=mode)!=(mode,fp,orig):raise ValueError('검사 후 설정 확인 필요')
        except InterruptedError:raise
        except Exception as exc:
            trip(ROOT/'fault.json',str(exc),mode)
            raise
        data.update(sgt={a:orig[a][1] for a in 'XY'},tool=target,fingerprint=fp)
        save(ROOT/('focus-%s.json'%data['stamp']),data)
        save(ROOT/'latest_focus.json',data)
        return dict(info('focus_done','집중 검사 완료',100),focus=focus)
    if not attached:
        try:
            pickup(d,target,progress)
            attached=True
            mode,after_fp,current=preflight(d,expected=target)
            if mode!=target or after_fp!=fp or current!=orig or d.sensor_changed:
                raise ValueError(target+' 설정 재확인 필요')
        except Exception as e:
            trip(ROOT/'fault.json',str(e),'unknown')
            raise
    health_start=getattr(d,'health_config',None)
    try: old=load(profile,fp)
    except (OSError,ValueError,KeyError,TypeError): old={}
    saved=json.loads(profile.read_text()) if old else {}
    if saved and (saved.get('fingerprint')!=fp or saved.get('limits')!=old or
                  saved.get('checksum')!=digest({k:v for k,v in saved.items() if k!='checksum'})):
        raise ValueError('기존 기준 변경 확인 필요')
    old_sgt=saved.get('sgt',dict(X=2,Y=2)) if old else {}
    reference=old if saved.get('source_tool')==target and saved.get('policy')==2 else None
    detector=Observer(old)
    rows=[]
    required=set()
    from engine import screening_grid,complete_candidates
    quick=prior is None
    grid=screening_grid(paths.MODEL) if quick else SPEEDS
    missing=len(SPEEDS)-len(grid)
    planned=16*(len(CANDIDATES)*len(grid)+(1 if policy.W else 2)*missing+len(SPEEDS))
    count=0
    log=ROOT/('run-%d.jsonl'%time.time_ns())
    event=None
    active_log=log
    def go(cmd, expected=None):
        if low_only:cmd=cmd.replace('F30000','F3000')
        current=check()
        if expected is not None:
            d.at(current,expected)
        cancel()
        if d.sensor_changed: raise ValueError('툴 센서 변경')
        d.gc('G90\n'+cmd+'\nM400')
    check()
    d.gc('SAVE_GCODE_STATE NAME=XY151')
    save(DIRTY,orig)
    try:
        for a in 'XY':
            check()
            if orig[a][0]==12: d.gc('SET_TMC_FIELD STEPPER=stepper_'+a.lower()+' FIELD=en_pwm_mode VALUE=0')
            if reg(d,a,'GCONF')!=8: raise ValueError('SpreadCycle 전환 실패')
        import copy,xy_rehome as rh
        session=rh.Session(ROOT,d,TOOLS.index(target) if not confirm else -1,check,cancel)
        def retry(stage,verify_settings,fn,exc):
            nonlocal recovered
            blocked=low_only or confirm or bool(prior)
            recovered=True
            notes.append(f'{stage} · {exc} · XY 복구 조건 확인')
            progress('homing','XY 복구 조건 확인',paths.LINE,count/planned)
            result=session.run(stage,verify_settings,fn,exc,blocked=blocked)
            notes.append(f'XY 홈 및 재측정 완료 · 누적 {session.used}/2')
            return result
        def collect_checked(dev,path,setting,*args,**kwargs):
            def collect(dest):
                return xy_complex.collect(dev,dest,setting,*args,**kwargs)
            try:return collect(path)
            except rh.RECOVERABLE as exc:
                return retry(path.name,verify,lambda:collect(path.with_suffix(f'.retry{session.used}.jsonl')),exc)
        def sweep(index,path,velocities=SPEEDS,axes="XY"):
            nonlocal count,detector
            previous=count,copy.deepcopy(detector),rejected[:]
            expected={a:selected[a]<<16 if a in axes else d.cool(a) for a in 'XY'}
            def verify_settings():
                for a in 'XY':
                    if d.cool(a)!=expected[a] or reg(d,a,'GCONF')!=8:
                        raise ValueError('복구 중 감도 또는 모드 변경')
            try:return _sweep(index,path,velocities,axes)
            except rh.RECOVERABLE as exc:
                def again():
                    nonlocal count,detector
                    count,detector,rejected[:]=previous[0],copy.deepcopy(previous[1]),previous[2]
                    return _sweep(index,path.with_suffix(f'.retry{session.used}.jsonl'),velocities,axes)
                return retry(path.name,verify_settings,again,exc)
        def _sweep(index,path,velocities=SPEEDS,axes="XY"):
            nonlocal count,active_log,recovered
            active_log=path
            guard=LegGuard()
            classifiers={a:LoadClassifier() for a in axes}
            rows.clear()
            required.clear()
            excluded=set()
            failed_quality=set()
            if prior and index==resume_index:
                rows.extend(prior[index])
                count+=16*SPEEDS.index(resume_speed)
            for a in axes:
                check()
                if d.cool(a)!=selected[a]<<16:d.setsg(a,selected[a])
                if d.cool(a)!=selected[a]<<16 or reg(d,a,'GCONF')!=8:
                    raise ValueError('감도 적용 실패')
            with path.open('x') as f:
                endpoint=None
                for r in rows:print(json.dumps(r),file=f)
                for v in velocities:
                    if prior and index==resume_index and v<resume_speed:continue
                    for a in axes:
                        span=paths.span_for(a,v)
                        if a in excluded:
                            count+=8
                            continue
                        label=f'{a}축 +{selected[a]} · {v} mm/s'
                        final=index==FINAL_SWEEP
                        if final:label='최종 '+label
                        start=list(paths.CENTER)
                        i='XY'.index(a)
                        start[i]-=span/2
                        go('G1 X%g Y%g F30000'%tuple(start),endpoint)
                        first=len(rows)
                        initial=count
                        origin=start.copy()
                        for attempt in range(1 if prior and index==3 and a=='X' else 0,2):
                            try:
                                queued=None
                                def enqueue(sign):
                                    # Klipper reports the last commanded endpoint, not an encoder position.
                                    d.at(check(),start)
                                    if d.cool(a)!=selected[a]<<16 or reg(d,a,'GCONF')!=8:
                                        raise ValueError('측정 중 설정 변경')
                                    cancel()
                                    if d.sensor_changed:raise ValueError('툴 센서 변경')
                                    start[i]+=sign*span
                                    d.gc('G1 %s%g F%d\nG4 P0'%(a,start[i],60*v))
                                    t=d.query('toolhead')['toolhead']
                                    remaining=t['print_time']-t['estimated_print_time']
                                    if not 0<remaining<2 or t['max_accel']!=16000:
                                        raise ValueError('직선 이동 시간 또는 가속도 확인 필요')
                                    return t.get("_eventtime",d.now())+remaining
                                j=0
                                while j<4:
                                    mark=len(rows)
                                    for sign in (1,-1):
                                        k=key('XY',a,v*sign,'cruise')
                                        required.add(k)
                                        progress('verifying' if j==3 else 'measuring',
                                            '%s %s %d mm/s %d/4'%(target,a,v,j+1),paths.LINE,min(.99,count/planned),j+1,attempt,FINAL_SWEEP if final else selected[a],a)
                                        end=enqueue(sign) if queued is None else queued
                                        queued=None
                                        endpoint=start.copy()
                                        barrier=sign==-1 and (j==3 or (j==0 and v==50))
                                        initial_leg=(not final and v==50 and j==0 and sign==1 and attempt==0
                                                     and (old_sgt.get(a)!=selected[a] or k not in old))
                                        probe=StraightReview(classifiers[a])
                                        left=end-span/v+.018
                                        right=end-v/16000-.015
                                        if right<=d.now():raise ValueError('직선 측정 시간 초과')
                                        detector.prev.clear()
                                        next_read=left
                                        def sample():
                                            nonlocal next_read
                                            cancel()
                                            if d.sensor_changed:raise ValueError('툴 센서 변화')
                                            now=d.now()
                                            if now>=right:return .01
                                            if now<next_read:return min(.005,next_read-now)
                                            raw,dt=d.read(a)
                                            stamp=d.now()
                                            sg=raw&1023
                                            flag=bool(raw&(1<<24))
                                            valid=0<=dt<.025 and stamp<right and not raw>>31
                                            decision=detector.feed(k if old_sgt.get(a)==selected[a] else None,stamp,sg,flag,valid)
                                            row={'attempt':attempt,'sgt':selected[a],'key':k,'pass':j,'sg':sg,'t':stamp,'flag':flag,'valid':valid,'decision':decision,'raw':raw}
                                            # Invert the commanded trapezoid, including its final deceleration.
                                            remaining=end-stamp+dt/2
                                            ramp=v/16000
                                            if index==FINAL_SWEEP and valid and ramp<=remaining<=span/v:
                                                row['mm']=round(endpoint[i]-sign*v*(remaining-ramp/2),2)
                                            action=probe.feed(row,old.get(k,{}).get('median') if old_sgt.get(a)==selected[a] else None)
                                            anomaly=guard.feed(row)
                                            if not anomaly and row.get('classification',{}).get('label')=='suspected_slip':
                                                anomaly=row['classification']
                                            if anomaly:
                                                row['load_anomaly']=anomaly
                                                isolated=(action=='normal' and decision not in ('watch','suspect')
                                                          and anomaly['reason']=='median_collapse'
                                                          and min(anomaly['window'])>10)
                                                action='stop'
                                            row['load_check']=action
                                            rows.append(row)
                                            print(json.dumps(row),file=f,flush=True)
                                            if action=='stop':
                                                reason=anomaly['reason'] if anomaly else decision
                                                if policy.RECOVERY53 and anomaly and isolated and not (attempt or recovered or confirm or prior or detector.alerts or low_only):
                                                    raise Isolated(label+' · 부하 이상')
                                                if (anomaly or decision=='suspect') and valid:
                                                    raise rh.Slip(f'{label} · {k} {j+1}회차 · {reason}')
                                                raise ValueError(f'{label} · {k} {j+1}회차 · SG {sg}, 신호 {int(flag)}, {reason} · 부하 이상 의심. 후속 이동 차단')
                                            if action=='pending':
                                                notes.append(f'부하 신호 · {label} · SG {sg} · 신호 {int(flag)}')
                                            if d.sensor_changed:
                                                raise ValueError('툴 센서 변화')
                                            next_read=stamp+max(.002,min(.025,span/v/28)-dt)
                                            return max(.002,next_read-stamp)
                                        while d.now()<right:
                                            cancel()
                                            # Status RPCs can wait for the next 250 ms Klipper refresh.
                                            # Continue reading the current leg on the command socket.
                                            if (not barrier and queued is None and end-d.now()<=.55
                                                    and probe.since is None and not (initial_leg and probe.first)):
                                                # A sampled leg must pass before its reversal enters the MCU queue.
                                                with while_querying(d,sample,end):
                                                    check()
                                                while d.now()<right:
                                                    time.sleep(sample())
                                                cancel()
                                                if probe.since is not None:
                                                    break
                                                queued=enqueue(-sign)
                                                if queued-end < span/v+v/16000-.025:
                                                    raise ValueError('이동 시각 불일치')
                                                continue
                                            time.sleep(sample())
                                        if initial_leg and probe.first:
                                            raise InsufficientSamples(label+' · 출발 표본 없음 · 후속 이동 차단')
                                        if probe.exclude():
                                            d.gc('M400')
                                            d.at(check(),endpoint)
                                            if d.sensor_changed:raise ValueError('툴 센서 변화')
                                            excluded.add(a)
                                            notes.append(f'후보 제외 · {label} · 순간 부하 후 정상 {probe.clean}건 · 복귀 시험 생략')
                                            count=initial+8
                                            break
                                        if barrier:
                                            d.gc('M400')
                                            d.at(check(),endpoint)
                                        elif queued is None:
                                            raise ValueError('다음 구간 예약 지연')
                                        count+=1
                                    if a in excluded:break
                                    if v==50 and j==0:
                                        # Screen both directions before accepting the first pass.
                                        sample=[r for r in rows[mark:] if r['valid']]
                                        if any(sum(r['key']==key('XY',a,sign*v,'cruise') for r in sample)<8 for sign in (-1,1)):
                                            d.at(check(),endpoint)
                                            raise InsufficientSamples(f'{a}축 50 mm/s 표본 부족')
                                        if max(r['sg'] for r in sample)>=1023:
                                            raise ValueError('저속 측정 포화')
                                        if min(r['sg'] for r in sample)<20:
                                            if final:
                                                if not retry_safe(sample):raise ValueError('선정값 저속 이상 신호')
                                                rejected.append(label)
                                                failed_quality.add(a)
                                                notes.append(f'구간 제외 · {label} · 저속 여유 부족')
                                                j+=1
                                                continue
                                            notes.append(f"후보 제외 · {label} · 최저 SG {min(r['sg'] for r in sample)} < 20")
                                            excluded.add(a)
                                            count+=6
                                            break
                                    j+=1
                                d.at(check(),endpoint)
                                patterns=[]
                                if a not in excluded and not check_pair(rows[first:],a,v,screen=index in CANDIDATES,repeated=bool(attempt),notes=patterns,
                                        reference=reference if old_sgt.get(a)==selected[a] else None,defer_quality=quick):
                                    from engine import fit
                                    issues={}
                                    fit(rows[first:],issues)
                                    notes.append(('구간 제외' if final else '후보 제외')+' · '+label+' · '+' / '.join(patterns or list(issues.values())))
                                    if final:rejected.append(label)
                                    failed_quality.add(a)
                                break
                            except Isolated as exc:
                                recovered=True
                                session.used+=1
                                save_load_event(active_log,rows,target,fp,str(exc))
                                def hold_report(cmd):
                                    progress('verifying','이동 정지 · 경로와 장착 확인 후 '+cmd,paths.LINE)
                                cal_hold(ROOT,d,target,origin,endpoint,check,hold_report,path.name)
                                start=origin.copy()
                                endpoint=start.copy()
                                d.at(check(),start)
                                notes.append(label+' · XY 원점 복귀 후 구간 재측정')
                                del rows[first:]
                                count=initial
                            except InsufficientSamples as exc:
                                d.at(check(),endpoint)
                                if not retry_safe(rows[first:]):
                                    raise ValueError('이상 신호 동반 · 재측정 차단') from exc
                                action=('구간 제외' if final else '후보 제외') if attempt else '재측정'
                                notes.append(f'{action} · {label} · {exc}')
                                if attempt:
                                    if final:rejected.append(label)
                                    failed_quality.add(a)
                                    count=initial+8
                                    break
                                cancel()
                                del rows[first:]
                                count=initial
                go(policy.CENTER_CMD+' F30000',endpoint)
                d.at(check(),list(paths.CENTER))
            return excluded | failed_quality

        from engine import rank_axis,choose,cross_validate
        from engine import sensitive_rank,choose_sensitive,independent_clearance
        score_axis=sensitive_rank if quick else rank_axis
        scores={a:{} for a in 'XY'}
        if low_only:
            if orig!={'X':(8,2),'Y':(8,2)}:raise ValueError('저속 검사 설정 확인')
            selected=dict.fromkeys('XY',2)
            planned=32
            failed=sweep(2,log.with_name('low-'+log.name),(50,100))
            if failed or detector.alerts:raise ValueError('저속 측정 확인 필요')
            return info('done','저속 점검 종료 · 실제 중앙 복귀 확인 필요 · 보정값 미변경',100)
        cache={}
        if checkpoint:
            scores=checkpoint.scores
        for index in (() if checkpoint else CANDIDATES):
            if policy.AUXILIARY and not health_start:raise ValueError('XY 전류 설정 재확인 필요')
            selected=dict.fromkeys('XY',index)
            if prior and index<resume_index:
                excluded=set()
                rows[:]=prior[index]
                count+=16*len(SPEEDS)
            else:
                excluded=sweep(index,log.with_name('candidate-%d-%s'%(index,log.name)),grid,'XY')
            if quick:cache[index]=list(rows)
            for a in 'XY':
                scores[a][index]=dict(score=None,reason='측정 품질 미달') if a in excluded else score_axis(rows,a,index,grid)
                if scores[a][index]['score'] is None:
                    notes.append(f"후보 제외 · {a}축 +{index} · {scores[a][index].get('reason') or '측정 품질 미달'}")
        if quick:
            supplements=0
            def supplement(picks,missing,attempt):
                nonlocal selected,planned,supplements
                selected=dict(picks)
                supplements+=1
                if supplements>(1 if policy.W else 2):planned+=8*len(picks)*len(missing)
                path=log.with_name('supplement-%d-%s'%(supplements,log.name))
                excluded=sweep(next(iter(picks.values())),path,missing,tuple(picks))
                return list(rows),excluded
            scores=complete_candidates(scores,cache,grid,supplement,notes)
            planned=count+16*len(SPEEDS)
        progress('selecting_sgt','축별 감도 선정',paths.LINE,count/planned)
        selected=choose_sensitive(scores) if quick else choose(scores)
        if quick:
            for a,i in selected.items():
                notes.append(f'{a}축 +{i} · 12속도 교차 검증 통과 최저 SGT')
        if checkpoint:
            if health_start is None or selected!=checkpoint.selected:raise ValueError('직선 기준 변경')
            rows[:]=checkpoint.rows
            required.update(r['key'] for r in rows)
            for a in 'XY':
                check()
                d.setsg(a,selected[a])
                if d.cool(a)!=selected[a]<<16 or reg(d,a,'GCONF')!=8:raise ValueError('재개 감도 불일치')
            go(policy.CENTER_CMD+' F6000',checkpoint.position)
            d.at(check(),paths.CENTER)
        def verify():
            for a in 'XY':
                if d.cool(a)!=selected[a]<<16 or reg(d,a,'GCONF')!=8:
                    raise ValueError('복합 경로 설정 변경')
        from engine import next_sensitive,repeated_axes
        verified_rows={}
        def on_clear(axis,endpoint):
            nonlocal recovered
            if not rh.can_rebound(session.used,low_only,quick,confirm,detector.alerts,health_start):
                raise ValueError('반복 부하 또는 복귀 조건 미달')
            session.used+=1
            recovered=True
            notes.append(f'{axis} +{selected[axis]} 연속 신호 후 회복 · 후보 제외')
            progress('homing',notes[-1]+' · XY 홈',paths.LINE,count/planned)
            policy.routing.home(d,TOOLS.index(target),endpoint,check,cancel,verify)
            notes.append('XY 홈 및 중앙 복귀 확인 · 다음 후보 검증')
        d.watch_rebound=quick and not confirm
        axes='XY'
        trial=0
        while True:
            trial_log=log if not trial else log.with_name(f'retry-{trial}-{log.name}')
            if quick and policy.W:
                # Only failed candidates skip the expensive independent sweep.
                # No probe sample enters the profile or the final 8-path check.
                for a in 'XY':
                    check()
                    if d.cool(a)!=selected[a]<<16:d.setsg(a,selected[a])
                verify()
                def probe_report(name,part,j,v,retry=0):
                    progress('measuring',f'후보 선별 · {name} {v} mm/s {j}/4',paths.LINE,count/planned,j,retry)
                try:
                    probe=collect_checked(d,trial_log.with_suffix('.probe.jsonl'),selected,
                                             check,cancel,go,verify,probe_report,notes,probe=True,on_clear=on_clear)
                    failed=repeated_axes(probe)
                except xy_complex.RejectedGroup as exc:
                    failed=exc.axes
                if failed:
                    cancel()
                    for a in sorted(failed):
                        verified_rows.pop(a,None)
                        notes.append(f'사전 검증 반복 신호 · {a}축 +{selected[a]} 제외')
                    selected=next_sensitive(scores,cache,grid,supplement,notes,failed)
                    axes=tuple(a for a in 'XY' if a not in verified_rows)
                    planned=count+8*len(axes)*len(SPEEDS)
                    trial+=1
                    continue
            failed=set() if checkpoint else sweep(FINAL_SWEEP,trial_log,axes=axes)
            missing_keys={key('XY',axis,sign*v,'cruise') for axis in axes if axis not in failed for v in SPEEDS for sign in (-1,1)}-required
            if detector.alerts or missing_keys or (failed and not quick):
                raise ValueError('직선 측정 이상')
            if quick:
                for a in axes:
                    if a in failed:continue
                    axis_rows=[r for r in rows if r['key'].split('/')[1]==a]
                    try:
                        precision=cross_validate(scores,selected,axis_rows,defer_quality=True,axes=a)
                        independent_clearance(scores,selected,axis_rows,axes=a)
                    except InsufficientSamples as exc:
                        failed.add(a)
                        notes.extend('최종 검증 제외 · '+item for item in str(exc).split(' / '))
                    if a not in failed:
                        verified_rows[a]=axis_rows
                if not failed:
                    rows[:]=verified_rows['X']+verified_rows['Y']
                    required.update(r['key'] for r in rows)
                    for a,i in selected.items():
                        precision[a][str(i)]["independent_clearance"]=scores[a][i]["independent_clearance"]
            else:
                # Legacy resumes have no four-speed candidate cache.
                try:
                    precision=cross_validate(scores,selected,rows)
                except InsufficientSamples as exc:
                    rejected.append(str(exc))
                    notes.extend('최종 검증 제외 · '+item for item in str(exc).split(' / '))
            if not quick or not failed:
                verify()
                try:
                    complex_data=collect_checked(d,trial_log.with_suffix('.complex.jsonl'),selected,
                                                    check,cancel,go,verify,report,notes,stop_on_repeat=quick,on_clear=on_clear if quick else None)
                except xy_complex.RejectedGroup as exc:
                    if not quick or not exc.axes:raise
                    failed=exc.axes
                    complex_data=None
                else:
                    if set(complex_data)!=set(paths.NAMES):raise ValueError('복합 경로 불완전')
                    for name,(_,speeds) in paths.plan().items():
                        if set(complex_data[name])!=set(map(str,speeds)):rejected.append(name)
                    if rejected:raise InsufficientSamples('검증 미달 · '+rejected[0])
                    failed=repeated_axes(complex_data)
                if not failed:break
                for a in sorted(failed):
                    notes.append(f'복합 경로 부하 신호 반복 · {a}축 +{selected[a]} 제외')
                if not quick:
                    raise InsufficientSamples(notes[-1]+' · 전체 보정 필요')
            cancel()
            axes=tuple(sorted(failed))
            for a in axes:
                verified_rows.pop(a,None)
            rejected.clear()
            selected=next_sensitive(scores,cache,grid,supplement,notes,failed)
            planned=count+8*len(axes)*len(SPEEDS)
            trial+=1
            notes.append(f'독립 검증 재시도 {trial} · X +{selected["X"]} Y +{selected["Y"]}')
    except (InterruptedError,InsufficientSamples):
        raise
    except Exception as e:
        trip(ROOT/'fault.json',str(e),mode)
        if rows and rows[-1].get('load_check')=='stop':
            event=str(e)
        raise
    finally:
        try: d.gc('M400')
        finally:
            restore(d,orig)
            d.gc('RESTORE_GCODE_STATE NAME=XY151 MOVE=0')
            DIRTY.unlink()
        if event:
            try:save_load_event(active_log,rows,target,fp,event)
            except (OSError,TypeError,KeyError,ValueError):
                notes.append('부하 이벤트 별도 저장 실패 · 원시 기록 확인')
    cancel()
    if preflight(d,expected=mode)!=(mode,fp,orig): raise ValueError('기준 설정 변경')
    if detector.alerts:raise ValueError('보정 이상 신호')
    progress('saving',target+' 검증 결과 확인',paths.VERIFY)
    pending=profile.with_suffix('.pending')
    try:
        limits=commit(pending,fp,rows,required,selected,complex_data,target,precision)
        if len(limits)!=4*len(SPEEDS):raise ValueError('검증 구간 부족')
        check()
        if selected_tool:
            progress('parking',target+' 원래 거치대로 복귀 중',paths.PARK)
            try:
                park(d,target)
                attached=False
            except Exception as exc:
                trip(ROOT/'fault.json',str(exc),'unknown')
                try:
                    from engine import quarantine
                    q=quarantine(pending,log.stem,exc)
                    if not isinstance(exc,InterruptedError):
                        from xy_finish import bind
                        bind(ROOT,q,profile)
                    notes.append(f'파킹 확인 실패 · X +{selected["X"]} Y +{selected["Y"]} 검증 기록 별도 보관 · 미적용')
                except (OSError,ValueError,TypeError):
                    notes.append('미적용 결과 보관 실패 · 원시 기록 확인')
                raise
        check()
        permit(d)
        progress('saving',target+' 보정값 저장',paths.SAVE)
        permit(d)
        # Both axes keep one SGT pair for every verified attached slot.
        if all(g==8 for g,v in orig.values()):
            save(DIRTY,orig)
            try:
                check()
                for a in 'XY':
                    cancel()
                    if orig[a][1]!=selected[a]: d.setsg(a,selected[a])
                    if d.cool(a)!=selected[a]<<16: raise ValueError('SGT 적용 실패')
                check()
                os.replace(pending,profile)
            except Exception:
                restore(d,orig)
                DIRTY.unlink()
                raise
            DIRTY.unlink()
        else:
            os.replace(pending,profile)
    finally:
        pending.unlink(missing_ok=True)
    try:
        from health151 import report as health_report
        clean=not any(g['flags'] for feeds in complex_data.values() for axes in feeds.values() for g in axes.values())
        verified=health_start if health_start==getattr(d,'health_config',None) else None
        diagnostics=health_report(ROOT,verified,target,selected,rows,limits,complex_data,clean)
    except Exception as exc:
        # Optional diagnostics must not undo or misreport an already-published profile.
        diagnostics=['추가 진단 자료 확인 필요 · '+str(exc)[:100]]
    result=info('done',target+' 보정 완료',100,{'툴':target,'검증 구간':len(limits),'SGT':str(selected),'이상':detector.alerts})
    result.update(mounted_tool=mounted,confirmed_locally=confirm,expected_groups=4*len(SPEEDS),target_tool=target,return_to_origin=bool(selected_tool),detached=not attached)
    result.update(flow.fields(paths.SAVE,1))
    if prior is None:
        result['completed_run']=log.stem[4:]
    result.update(diagnostics=diagnostics,measurement_notes=notes,precision=precision,retry_count=len(retries),progress=100,eta_seconds=0,complex_paths=len(complex_data),source_tool=target,scope='T1-T4')
    if selected_tool:result['parked_tool']=target
    return result

def stop_epoch():
    try:
        return (ROOT/'stop.epoch').read_text(encoding='ascii')
    except FileNotFoundError:
        return ''

def cli(cmd,args=()):
    selected=None if mounted_args(args)[0] else request(args)
    if cmd in xy_focus.MODES and mounted_args(args)[0]!='T1':raise ValueError('T1 장착 확인 필요')
    if args and cmd!='start' and cmd not in xy_focus.MODES:raise ValueError('잘못된 옵션')
    if cmd=='stop':
        # A waiting launcher may not have acquired run.lock yet.
        try:
            save(ROOT/'stop.epoch',os.urandom(16).hex())
        except OSError:
            STOP.touch()
            raise
    epoch=os.environ.get('FLEX_XY_EPOCH')
    if epoch is None and cmd not in ('stop','status'):
        epoch=stop_epoch()
    with (ROOT/'run.lock').open('a') as lock:
        return locked_cli(lock,cmd,args,selected,epoch)

def locked_cli(lock,cmd,args,selected,epoch):
    import fcntl
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        if cmd=='stop':
            STOP.touch()
            result=info('stopping','현재 동작 후 중지')
            if STATUS.exists():result['target_tool']=json.loads(STATUS.read_text()).get('target_tool')
            return result
        if cmd!='status':
            return info('blocked','보정 작업 중')
        if STOP.exists() and STATUS.exists():return dict(info('stopping','복원 대기'),target_tool=json.loads(STATUS.read_text()).get('target_tool'))
        return json.loads(STATUS.read_text()) if STATUS.exists() else info('starting','시작 중')
    if cmd not in ("stop","status"):
        with (Path.home()/".local/share/lugoware/update.lock").open("a") as update:
            fcntl.flock(update,fcntl.LOCK_SH|fcntl.LOCK_NB)
    if cmd=='stop': return info('stopped','실행 중인 작업 없음')
    if cmd=='status' and STATUS.exists() and time.time()-STATUS.stat().st_mtime<30:
        result=json.loads(STATUS.read_text())
        if result['state'] in ('done','focus_done','stopped','error'): return result
    if cmd not in ('status','start') and cmd not in xy_focus.MODES: raise ValueError('status/start/stop')
    if cmd!='status':
        if stop_epoch()!=epoch:
            return info('stopped','중지 요청으로 확인 취소')
        STOP.unlink(missing_ok=True)
        if stop_epoch()!=epoch:
            STOP.touch()
            return info('stopped','중지 요청으로 확인 취소')
    import device as d
    try:
        mounted,confirm=mounted_args(args)
        if cmd=='status':
            mode,fp,current=preflight(d,allow_home=True,expected=None)
        else:
            mode,fp,original=start_preflight(d,selected,mounted,confirm)
            if cmd in xy_focus.MODES:focus_ready(mounted,fp,original)
    except ParkRequired as exc:
        return info('park_required',str(exc))
    if cmd=='status':
        choices=available(d) if mode=='empty' else []
        try: n=len(load(PROFILE,fp))
        except (OSError,ValueError,TypeError,KeyError): n=0
        result=info('ready','측정할 툴을 선택하세요.' if mode=='empty' else '현재 장착된 툴을 유지합니다.',
                    groups={'장착 툴':'미장착' if mode=='empty' else ('번호 확인' if mode=='unidentified' else mode),'측정 속도':'50~700 mm/s',
                            '임시 설정':'SpreadCycle · 양축 SGT +2~+7','관찰 기준':n})
        result.update(paths.Workflow(mode=='empty').fields())
        result.update(expected_groups=4*len(SPEEDS),scope='T1-T4',available_tools=choices,return_to_origin=bool(choices))
        result['focus_available']=False
        result['recalibrate'] = not n and PROFILE.is_file()
        result['recalibrate'] = not n and PROFILE.is_file()
        if mode in ('T1','unidentified') and n==48:
            try:focus_ready('T1',fp,current)
            except (KeyError,ValueError,OSError,TypeError):pass
            else:result['focus_available']=True
        if mode!='empty':
            result.update(mounted=True,confirm_slot=mode=='unidentified')
            if mode=='unidentified':result['available_tools']=list(TOOLS)
        if mode=='empty' and not choices:
            result.update(state='blocked',enabled=False,message='검증된 장착 및 파킹 경로 없음')
        return result
    if STOP.exists() or stop_epoch()!=epoch:
        return info('stopped','시작 전 중지 요청으로 확인 취소')
    marker=os.environ.get('LUGO_WEB_START') if cmd=='start' else None
    deadline=os.environ.get('LUGO_XY_LAUNCH_BEFORE') if marker else None
    if marker and (not (ROOT/marker).is_file() or
                   (deadline is not None and not time.monotonic()<float(deadline))):
        return info('stopped','중지 요청으로 확인 취소')
    result=dict(info('starting','시작 조건 재확인'),target_tool=selected or mounted or 'T1',return_to_origin=bool(selected))
    result.update(paths.Workflow(bool(selected)).fields())
    if cmd in xy_focus.MODES:result.update(focus=cmd,estimated_seconds=xy_focus.BASE_SECONDS[cmd])
    result['start_id']=marker or os.urandom(16).hex()
    save(STATUS,result)
    if marker and (not (ROOT/marker).is_file() or STOP.exists() or stop_epoch()!=epoch or
                   (deadline is not None and not time.monotonic()<float(deadline))):
        result.update(state='stopped',message='중지 요청으로 확인 취소')
        save(STATUS,result)
        return result
    with (ROOT/'worker.log').open('a') as log:
        subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'_worker',str(lock.fileno()),*args,*([cmd] if cmd in xy_focus.MODES else [])],
            stdin=subprocess.DEVNULL,stdout=log,stderr=log,pass_fds=(lock.fileno(),),start_new_session=True)
    return result

def save_report(result,notes,held):
    state=result['state']
    outcome='held' if held else state
    save(ROOT/'last_calibration_report.json',dict(time=time.strftime('%Y-%m-%d %H:%M'),
         tool=TARGET,outcome=outcome,message=result['message'],notes=notes,
         diagnostics=result.get('diagnostics',[]),alerts=result.get('alerts',[])))

def worker(prior=None):
    global TARGET,RETURNING
    args=sys.argv[3:]
    focus=args.pop() if args and args[-1] in xy_focus.MODES else None
    mounted,confirm=mounted_args(args)
    selected=None if mounted else request(args)
    TARGET=selected or mounted or 'T1'
    RETURNING=bool(selected)
    import fcntl
    fd=int(sys.argv[2])
    if not os.path.samestat(os.fstat(fd),(ROOT/'run.lock').stat()): raise ValueError('lock')
    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    notes=[]
    held=False
    try:
        import device
        cancel()
        guard_ready(device)
        result=calibrate(device,selected,mounted,confirm,prior,notes,focus)
    except InsufficientSamples as e:
        held=True
        result=info('error','검증 부족 · 기존 기준 유지, 장착 상태 확인',alerts=[str(e)[:180]])
    except InterruptedError as e: result=info('stopped',str(e))
    except Exception as e: result=info('error','후속 이동 차단',alerts=[str(e)[:180]])
    if DIRTY.exists(): result=info('error','복원 상태 확인 필요',alerts=['추가 이동 금지'])
    try:
        if not focus:save_report(result,notes,held and not DIRTY.exists())
    except OSError:result['alerts'].append('상세 기록 저장 실패')
    save(STATUS,result)
    if result.get('completed_run') and not focus and not held:
        try:
            from xy_retention import record
            record(ROOT,result)
        except Exception as exc:
            print('Calibration retention deferred',type(exc).__name__,file=sys.stderr)


if __name__=='__main__':
    if sys.argv[1]=='_worker': worker()
    else:
        try: result=cli(sys.argv[1],sys.argv[2:])
        except Exception as e: result=info('blocked',str(e)[:180])
        print(json.dumps(result,ensure_ascii=False))
