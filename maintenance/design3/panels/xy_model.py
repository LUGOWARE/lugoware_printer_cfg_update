"""FLEX4 .151 prototype. Never opens a connection on import."""
import json
from datetime import datetime
import ast
from urllib.request import urlopen
import subprocess
from pathlib import Path
from math import isfinite

TITLE = 'XY 모터 보정'
TOOLS=('T1','T2','T3','T4')
ACTIVE = {'starting','preflight','baseline','running','measuring','test_segment','capture_validate','compare','verifying','validating'}
DONE = {'done','completed','complete','result','report','success'}
STOPPED = {'stopped','cancelled','canceled','aborted'}
ACTIVE.add('homing')

def guidance(data):
    message=str(data.get('message',''))
    code=data.get('reason_code')
    if code=='tool_mismatch' or '툴 번호와 장착 센서 불일치' in message:
        return ('장착 툴 확인 필요',
                '툴 번호와 장착 센서 상태가 일치하지 않습니다.',
                '실제 장착 툴과 센서 상태를 점검한 뒤 다시 확인하세요.')
    if code=='not_homed' or '홈 확인' in message or '원점 미확인' in message:
        return ('원점 확인 필요',
                'XYZ 원점이 확인되지 않았습니다. 이동 경로와 작업자 안전을 먼저 확인하세요.',
                '자동 홈 이후에도 원점이 확인되지 않으면 장치 상태를 점검하세요.')
    if code=='z_clearance' or ('Z' in message and ('안전거리' in message or '안전 거리' in message)):
        return ('Z 안전거리 확인 필요',
                '노즐과 베드 사이의 안전거리를 확인하세요.',
                '위치와 오프셋을 확인하세요. 안전 조건 충족 시 보정 시작 후 Z20 안전거리를 자동 확보합니다.')
    if message.startswith('('):
        return ('위치 및 장치 상태 확인','XY 위치, Z 안전거리 또는 장치 조건을 확인하세요.',
                '정확한 차단 원인을 확인하기 전에는 보정을 시작할 수 없습니다.')
    return ('시작 조건 미충족',message or '시작이 허용되지 않았습니다.',
            '차단 원인을 해결한 뒤 상태를 다시 확인하세요.')

FOCUS=('focus-circle','focus-short','focus-all')

def focus_rows(data):
    result=[]
    for c in data.get('conditions',[]):
        values=[]
        changes=[]
        for axis in 'XY':
            a=c['axes'][axis]
            change=a.get('change')
            changes.append(axis+' '+(f'{change:+g}%' if change is not None else '비교 부족'))
            val=a['deviation']
            value=f'{val:g}%' if val is not None else '표본 부족'
            values.append(axis+' '+value)
        detail=f" · 추가 {c['extra']}회" if c.get('extra') else ''
        if c.get('flagged'):detail+=' · 부하 신호 확인'
        elif c.get('shortage'):detail+=' · '+', '.join(c['shortage'])+' 부족'
        result.append(f"{c['label']} · 가속도 {c['accel']} mm/s²{detail}\n요청 {c['feed']} · 계획 최고 {c['peak']} mm/s\n반복 편차  "+'  /  '.join(values)+'\n4천 대비 SG  '+'  /  '.join(changes))
    return result

def recovery_root():
    return Path.home()/'flex_xy151'

def local(command,target=None):
    if command=='unlock':
        if not isinstance(target,str) or len(target)!=64:raise ValueError('잘못된 기록')
        p=subprocess.run(['python3',str(Path.home()/'flex_xy151'/'xy_unlock.py'),'--confirmed',target],
                         capture_output=True,text=True,check=True,timeout=15)
        return json.loads(p.stdout)
    if command not in ('status','start','stop')+FOCUS:
        raise ValueError(command)
    args=['python3',str(Path.home()/'flex_xy151'/'xy151.py'),command]
    if target is not None:
        if command!='start' and command not in FOCUS:raise ValueError(target)
        if isinstance(target,tuple) and len(target)==2 and target[0] in ('--mounted','--confirm-mounted') and target[1] in TOOLS:
            args.extend(target)
        elif target in TOOLS:
            args+=['--tool',target,'--return-to-origin']
        else:raise ValueError(target)
    p = subprocess.run(args,
                       capture_output=True, text=True, check=True, timeout=5)
    data=json.loads(p.stdout)
    if command=='status' and data.get('state') in ACTIVE|STOPPING:
        if (Path.home()/'flex_xy151'/'fault.json').exists():
            data.update(state='locked',enabled=False,message='이상 기록 확인 중 · 작업 종료 후 점검하세요.')
            data.pop('_lock_id',None)
            return data
    if command=='status' and data.get('state') not in ACTIVE|STOPPING:
        try:
            last=json.loads((Path.home()/'flex_xy151'/'latest_focus.json').read_text())
            title=last['time']+' · 집중 검사'
            if last.get('schema')==2:
                title+=f"\n추가 {last['extra']}회 · 표본 부족 {last['sparse']}건 · 부하 신호 {last['flagged']}건"
            data['_focus']=[title]+focus_rows(last)
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            pass
        try:
            r=json.loads((Path.home()/'flex_xy151'/'last_calibration_report.json').read_text())
            if (isinstance(r,dict) and r.get('outcome') in ('done','held','error','stopped')
                    and all(isinstance(r.get(k),list) for k in ('notes','alerts'))):
                data['_report']=r
        except (OSError,ValueError):
            pass
    if command=='status' and data.get('state') in DONE|{'ready'}:
        root=Path.home()/'flex_xy151'
        data['_history']=history(root)
        if data['state']=='ready' and not data.get('recalibrate'):
            try:
                saved=json.loads((root/'xy_motor_calibration_shared.json').read_text())
                if isinstance(saved,dict) and saved.get('policy')==2:
                    data['_saved']=saved.get('precision',{})
            except (OSError,ValueError):
                pass
    if command=='status' and data.get('state') not in ACTIVE|STOPPING:
        import hashlib
        root=Path.home()/'flex_xy151'
        fault=root/'fault.json'
        dirty=root/'restore_required.json'
        try:
            raw=fault.read_bytes() if fault.exists() else b''
            if fault.exists():
                data.update(state='locked',enabled=False)
                rec=json.loads(raw)
                if rec.get('state')!='locked' or not isinstance(rec.get('reason'),str) or not rec['reason']:
                    return data
            if dirty.is_file():
                raw+=b'\0'+dirty.read_bytes()
                data['_restore']=True
            if raw:
                data['_lock_id']=hashlib.sha256(raw).hexdigest()
                data['state']='locked'
                data['enabled']=False
        except (OSError,ValueError,AttributeError):
            pass
    return data

def rows(x):
    if isinstance(x, dict):
        return [f'{k} · {v}' for k,v in x.items()]
    if isinstance(x, list):
        return [str(v) for v in x]
    return [str(x)] if x else []

ACTIVE.update({'parking','mounting','docking','saving','selecting_sgt'})
GUARD={'starting':'초기화 중','needs_calibration':'보정 필요','armed':'감시 대기',
       'monitoring':'XY 부하 감시 중','observe_only':'관찰 전용','inhibited':'판정 보류',
       'locked':'이동 잠김','error':'감시 오류','unknown':'감시 상태 미확인'}
LAST={'normal':'정상','excluded':'판정 제외','warning':'경고','trip':'이동 차단','none':'기록 없음'}
STOPPING={'stopping','cancelling','canceling'}

def read_guard():
    with urlopen('http://127.0.0.1:7125/printer/objects/query?flex_xy_guard&filament_switch_sensor%20toolhead_sensor=filament_detected',timeout=1.5) as r:
        status=json.load(r)['result']['status']
        guard=status['flex_xy_guard']
        guard['attached']=status.get('filament_switch_sensor toolhead_sensor',{}).get('filament_detected')
        return guard

def settings(value):
    if isinstance(value,str) and len(value)<100:
        try:
            value=ast.literal_eval(value)
        except (SyntaxError,ValueError):
            return '미확인'
    if not isinstance(value,dict) or not all(type(value.get(a)) is int and value[a] in (1,2,3,4,5,6,7) for a in 'XY'):return '미확인'
    return 'X {}   /   Y {}'.format(value.get('X','—'),value.get('Y','—'))

class Flow:
    def __init__(self,transport,guard=None):
        self.call=transport
        self.read=guard
        self.guard={}
        self.selected=None
        self.borrowed=None
        self.intent=None
        self.state='unknown'
        self.data={}
        self.details=False

    def refresh_guard(self):
        if self.read is None:return
        try:
            g=self.read()
            if not isinstance(g,dict) or g.get('state') not in GUARD:raise ValueError()
            self.guard=g
        except Exception:
            self.guard={'state':'unknown'}

    def request(self,cmd,target=None):
        try:
            d=self.call(cmd,target) if target else self.call(cmd)
            s=d['state'].lower().strip()
            n=d['progress']
            if not {'enabled','groups','message','alerts'} <= d.keys():raise ValueError()
            if not s or type(n) not in (float,int) or not isfinite(n) or not 0<=n<=100:raise ValueError()
            if not isinstance(d['alerts'],list) or not isinstance(d['message'],str):raise ValueError()
            self.data,self.state=d,s
            if s=='ready':
                self.borrowed=None
            elif s in ACTIVE and self.borrowed is None and d.get('return_to_origin') is True:
                self.borrowed=d.get('target_tool')
            if s!='ready' or not self.choose_tool or self.selected not in self.available:
                self.selected=None
            if s not in ACTIVE:self.intent=None
            if s in ACTIVE|STOPPING:self.details=False
        except Exception:
            self.data={'message':'통신 상태와 실제 동작 여부를 확인하세요.'}
            self.state,self.intent='unknown',None
            self.selected=None
        if self.state not in ACTIVE|STOPPING:self.refresh_guard()

    @property
    def tool(self):
        g=self.data.get('groups')
        return g.get('장착 툴') if isinstance(g,dict) else None

    @property
    def locked(self):
        return self.guard.get('state')=='locked' or self.state=='locked' or '이상 기록 잠금' in str(self.data.get('message',''))

    @property
    def mounted(self):
        return self.data.get('mounted') is True and self.data.get('return_to_origin') is False

    @property
    def choose_tool(self):
        return self.tool=='미장착' or (self.mounted and self.tool=='번호 확인' and self.data.get('confirm_slot') is True)

    @property
    def ready(self):
        return (self.state=='ready' and self.data.get('enabled') is True
                and (self.choose_tool or self.tool=='T1' or (self.mounted and self.tool in TOOLS)) and self.data.get('progress')==0
                and not self.data.get('alerts') and not self.data.get('reason_code')
                and not self.locked and (self.read is None or self.guard.get('state') in ('armed','needs_calibration')))

    @property
    def available(self):
        tools=self.data.get('available_tools')
        if not isinstance(tools,list) or not self.choose_tool:return ()
        if self.tool=='미장착' and self.data.get('return_to_origin') is not True:return ()
        return tuple(t for t in TOOLS if t in tools)

    @property
    def can_start(self):
        return self.ready and not self.details and (self.tool in TOOLS or self.selected in self.available)

    def start_hint(self):
        """Explain the existing gate. This text never enables an action."""
        if self.can_start or self.details:
            return ''
        if self.locked:
            return '이동 잠김 · 장치 점검이 필요합니다.'
        if self.state=='loading':
            return '시작 조건을 확인하고 있습니다.'
        if self.ready and self.choose_tool:
            if not self.available:
                return '선택 가능한 툴이 없습니다.'
            if self.mounted:
                return '장착된 툴 번호를 선택하세요.'
            return '측정할 툴을 선택하세요.'
        if self.state in STOPPING:
            return '중지 처리가 끝날 때까지 기다리세요.'
        if self.state in STOPPED:
            return '정지와 복원 상태를 확인하세요.'
        if self.state in DONE:
            return '보정 결과를 다시 확인하세요.'
        if self.state=='error':
            return '보정 오류를 먼저 확인하세요.'
        if self.state=='park_required':
            return '툴 장착 상태를 확인하세요.'
        if self.state=='ready' and self.read and self.guard.get('state') not in ('armed','needs_calibration'):
            return '출력 감시 상태를 확인하세요.'
        if self.state=='unknown':
            return '프린터 연결을 확인하세요.'
        title,reason,_=guidance(self.data)
        if title=='시작 조건 미충족':
            return reason if 0<len(reason)<=21 and '\n' not in reason else '시작 조건을 다시 확인하세요.'
        return title

    @property
    def focus_allowed(self):
        return (self.ready and self.mounted and self.data.get('focus_available') is True
                and self.guard.get('state')=='armed' and (self.tool=='T1' or
                (self.choose_tool and self.selected=='T1' and 'T1' in self.available)))

    def act(self,action,visible=lambda:True):
        if action.startswith('clear_xy_'):
            import time,re
            key=action[9:]
            if self.state=='homing' and not self.intent and re.fullmatch('[0-9a-f]{32}',key) and self.data.get('recovery_token')==key:
                root=recovery_root()
                live=json.loads((root/'status.json').read_bytes())
                if (live.get('state')=='homing' and live.get('recovery_token')==key
                        and time.monotonic()<live['recovery_until'] and visible()
                        and not any((root/f).exists() for f in ('stop','fault.json'))):
                    import os
                    tmp=root/('clear-'+key+'.tmp')
                    with tmp.open('x') as stream:stream.write(str(time.monotonic()))
                    os.replace(tmp,root/('clear-'+key))
            self.request('status')
        elif action=='ask_unlock' and self.data.get('_lock_id') and self.locked and not self.details and self.state=='locked':
            self.confirm_lock_id=self.data['_lock_id']
            self.details='confirm_unlock'
        elif action=='confirm_unlock' and self.details=='confirm_unlock' and self.state=='locked' and self.data.get('_lock_id') and visible():
            self.details='unlock_result'
            try:
                if self.data['_lock_id']!=self.confirm_lock_id:raise ValueError('잠금 변경')
                answer=self.call('unlock',self.confirm_lock_id)
                self.unlock_result=(answer.get('ok') is True,answer['message'])
            except Exception:
                self.unlock_result=(False,'상태를 다시 확인하세요.')
        elif action=='guard_refresh':
            self.refresh_guard()
        elif action=='focus' and self.ready and not self.details:
            self.details='focus'
        elif action in FOCUS and self.details=='focus' and self.focus_allowed:
            previous=self.tool
            self.details=False
            self.request('status')
            if self.focus_allowed and self.tool==previous and visible():
                self.request(action,('--confirm-mounted' if self.choose_tool else '--mounted','T1'))
        elif action in ('report','metrics') and self.state not in ACTIVE|STOPPING:
            self.details=action
            self.refresh_guard()
        elif action=='guard' and self.state not in ACTIVE|STOPPING:
            self.details=True
            self.refresh_guard()
        elif action=='summary' and self.details:
            self.details=False
            if self.state in DONE and not self.locked:
                self.refresh_guard()
            else:
                self.request('status')
        elif action=='back':
            self.details=False
            self.request('status')
        elif action=='status':
            self.request('status')
        elif action in TOOLS and not self.details and self.ready and self.choose_tool:
            self.selected=action if action in self.available else None
        elif action=='start' and self.can_start:
            previous=self.tool
            target=self.selected if self.choose_tool else None
            mounted=self.mounted
            self.request('status')
            if self.can_start and self.tool==previous and target==self.selected and visible():
                if mounted!=self.mounted:return self.view()
                self.borrowed=target if previous=='미장착' else None
                if mounted:
                    target=('--confirm-mounted',target) if self.choose_tool else ('--mounted',previous)
                self.request('start',target)
        elif action=='ask' and self.state in ACTIVE:
            self.intent='stop'
        elif action=='continue':
            self.intent=None
        elif action=='stop' and self.intent=='stop' and self.state in ACTIVE:
            self.intent=None
            self.request('status')
            if self.state in ACTIVE:self.request('stop')
        return self.view()

    def guard_view(self):
        g=self.guard
        value=g.get('profile','none')
        source=g.get('source_tool')
        current=g.get('active_tool')
        shared=value=='shared' and source in TOOLS and g.get('scope')=='T1-T4'
        legacy=value=='T1'
        profile=('T1~T4 공통' if shared else 'T1 전용' if legacy else
                 {'none':'없음','invalid':'유효하지 않음'}.get(str(value),'범위 미확인'))
        active=current if current in TOOLS else ('미장착' if 'active_tool' in g and current is None else '미확인')
        if current not in TOOLS and 'attached' in g:
            active='툴 번호 확인 필요' if g['attached'] is True else ('미장착' if g['attached'] is False else '미확인')
        state=g.get('state')
        title=GUARD.get(state,GUARD['unknown'])
        if state=='monitoring' and not ((shared and current in TOOLS) or
                (legacy and ('active_tool' not in g or current=='T1'))):
            title='감시 대상 확인 필요'
        last=str(g.get('last','none'))
        lines=['감시 기준 · '+profile,
               '현재 툴 · '+active,
               'SGT · '+settings(g.get('sgt')),
               '기준 구간 · {}   /   비교 · {}'.format(g.get('groups','—'),g.get('compared','—')),
               '경고 · {}   /   차단 · {}'.format(g.get('warnings','—'),g.get('trips','—')),
               '최근 판정 · '+LAST.get(last,last)]
        if 'suspicions' in g:
            lines.append('탈조 의심 · %s회'%g['suspicions'])
            e=g.get('last_suspicion')
            if isinstance(e,dict):
                lines.append('최근 의심 · %s %s축 %s mm/s · SG %s'%(e.get('tool'),e.get('axis'),e.get('velocity'),e.get('sg_history')))
        note='정속 직선에서만 자동 차단합니다. 복합 경로의 의심 신호는 기록하며 툴 교체 중에는 판정하지 않습니다.'
        if 'dock_events' in g and shared:
            note='정속 직선에서만 자동 차단합니다. 툴 교체 중 접촉 의심은 기록만 합니다.'
            lines.append(f"툴 교체 접촉 의심 {g['dock_events']}건 · 장기 비교 {g.get('trend_groups',0)}구간")
            event=g.get('last_dock')
            if event:
                lines.append(f"최근 교체 중 접촉 의심 · {event['axis']}축 {event['velocity']} mm/s · 정상 접촉일 수도 있습니다.")
            trend=g.get('last_trend')
            if trend:
                lines.append(f"부하 증가 · {trend['tool']} {trend['axis']}축 {trend['velocity']} mm/s · X{trend['x']} Y{trend['y']} 부근 SG {trend['base']} → {trend['sg']}")
        if legacy:note='재보정 전에는 T1만 판정합니다. 복합 경로와 툴 교체는 관찰만 합니다.'
        if self.locked:note='이동이 차단됐습니다. 장치 점검과 복구 확인이 필요합니다.'
        return ('이동 잠김' if self.locked else title,
                note,lines,[('guard_refresh','감시 상태 갱신'),('back','보정 화면으로')])

    def view(self,include_history=True):
        s,d=self.state,self.data
        if self.details:return self.guard_view()
        buttons=[('status','상태 다시 확인')]
        note='장치 상태를 점검한 뒤 다시 확인하세요.'
        lines=rows(d.get('alerts'))+rows(d.get('message'))
        if s=='loading':
            title='시작 조건 확인 중'
            note='프린터 상태를 확인하고 있습니다.'
        elif s in ACTIVE:
            lines=rows(d.get('alerts'))
            if not self.intent:
                return '', '', lines, [('ask','중지')]
            note='중지는 후속 동작만 취소합니다. 진행 중인 이동은 계속될 수 있으며 비상정지가 아닙니다.'
            return '후속 동작을 취소할까요?',note,lines,[('continue','계속 진행'),('stop','중지 요청 확인')]
        elif s in STOPPING:
            title='중지 처리 중'
            note='현재 동작은 계속될 수 있습니다. 정지와 복원 완료를 확인하세요.'
        elif self.locked:
            title='이동 잠김'
            lines=['이상 기록 또는 복원 확인이 필요합니다.']+rows(d.get('alerts'))
            if s in ('blocked','error'):lines+=rows(d.get('message'))
            note='장치 점검과 복구 확인이 필요합니다. 자동으로 재시작하지 않습니다.'
        elif self.ready:
            title='시작 가능'
            if self.tool=='미장착':
                if not self.available:
                    title='자동 거치 지원 확인 필요'
                    lines=['자동 장착과 원위치 거치가 모두 가능한 툴이 없습니다.']
                elif self.selected:
                    lines=[f'원점 및 Z 안전거리 확인 후 {self.selected} 자동 장착',
                           f'정상 완료 후 {self.selected} 원래 거치대로 복귀']
                else:
                    title='툴 선택'
                    lines=['측정할 툴을 선택하세요.','정상 완료 후 원래 거치대로 복귀합니다.']
            elif self.mounted:
                title='장착 툴 확인' if self.choose_tool else '장착 상태로 보정'
                lines=[('실제 장착된 툴을 선택하세요.' if not self.selected else self.selected+' 장착 확인') if self.choose_tool else self.tool+' 장착 유지',
                       '거치대 밖에서 완전히 결합됐는지 확인하세요.']
            else:
                lines=[]
            expanded=d.get('expected_groups')==48
            if d.get('recalibrate'):
                lines.insert(0,'기존 기록 보존 · 설정 변경 또는 기록 오류로 재보정 필요')
            lines.insert(0,'정밀 보정 · 약 21분' if d.get('estimated_seconds')==1260 else '정밀 보정 · 약 32~38분' if d.get('estimated_seconds')==2100 else 'W 정밀 보정 · 약 30분 (추가 측정 시 연장)' if d.get('estimated_seconds')==1800 else '정밀 보정 · 약 23분' if d.get('estimated_seconds')==1380 else 'W 정밀 보정 · 약 37~43분' if d.get('estimated_seconds')==2400 else '정밀 보정 · 약 25~30분' if d.get('estimated_seconds')==1650 else '정밀 보정 · 약 24~26분' if d.get('estimated_seconds')==1500 else '측정 시간 · 약 9분' if expanded else '측정 시간 · 약 7분')
            lines+=['양축 SGT +2~+7 선별 · 12속도 검증 · 복합 8종' if d.get('estimated_seconds')==1260 else 'SGT +1~+7 비교 · 직선 재검증 · 복합 경로 8종' if d.get('estimated_seconds')==2100 else '양축 SGT +2~+7 선별 · 12속도 검증 · 복합 8종' if d.get('estimated_seconds')==1800 else 'SGT +2~+7 선별 · 12속도 검증 · 복합 8종' if d.get('estimated_seconds')==1380 else 'SGT +1~+7 비교 · 직선 재검증 · 복합 경로 8종' if d.get('estimated_seconds')==2400 else 'SGT +1~+5 비교 · 직선 재검증 · 복합 경로 8종' if d.get('estimated_seconds')==1650 else 'SGT +1~+4 비교 · 직선 재검증 · 복합 경로 8종' if d.get('estimated_seconds')==1500 else '직선 48개 구간 · 복합 경로 8종' if expanded else '직선 24개 구간 · 복합 경로 8종' if d.get('workflow') else 'X·Y 양방향 정속 측정 · 24개 구간']
            note='보정 시작 전 이동 경로에 부딪힐 물건이 없는지 확인하세요.'
            if self.tool=='미장착':
                note='센서는 툴 번호를 구분하지 못합니다. 각 툴이 지정된 거치대에 있는지 확인하세요.\n'+note
        elif s in DONE:
            g=d.get('groups',{})
            if not isinstance(g,dict):g={}
            tool=g.get('툴')
            borrowed=self.borrowed or (d.get('target_tool') if d.get('return_to_origin') is not False else None)
            returned=(borrowed in TOOLS and borrowed==tool==d.get('parked_tool')
                      and d.get('target_tool',borrowed)==borrowed and d.get('detached') is True)
            valid=(returned if borrowed else (tool=='T1' or (tool in TOOLS and d.get('mounted_tool')==tool and d.get('detached') is False))) and d.get('expected_groups',24) in (24,48) and g.get('검증 구간')==d.get('expected_groups',24) and d.get('progress')==100 and not d.get('alerts') and g.get('이상')==0 and settings(g.get('SGT'))!='미확인'
            complex_count=d.get('complex_paths',g.get('complex_paths'))
            has_paths=complex_count is not None or bool(d.get('workflow'))
            if has_paths:valid=valid and type(complex_count) is int and complex_count==8
            shared=d.get('scope')=='T1-T4' and tool in TOOLS and d.get('source_tool')==tool
            if 'scope' in d or 'source_tool' in d:
                valid=valid and shared
            title='보정 완료' if valid else '결과 확인 필요'
            lines=rows(d.get('alerts'))+['툴 · '+str(g.get('툴','—')),'검증 구간 · {} / {}'.format(g.get('검증 구간','—'),d.get('expected_groups',24)),
                   'SGT · '+settings(g.get('SGT')),'이상 · '+str(g.get('이상','—'))]
            if has_paths:
                lines[1+len(rows(d.get('alerts')))]=f"직선 {g.get('검증 구간','—')} / {d.get('expected_groups',24)}   ·   복합 경로 {complex_count if type(complex_count) is int else '—'} / 8"
            retries=d.get('retry_count')
            if type(retries) is int and retries>0:
                lines[-1]+=f'   ·   재측정 {retries}개 구간'
            if borrowed:
                lines.append('원위치 거치 완료' if returned else '거치 상태 확인 필요')
            if valid:
                if shared:
                    lines[0]='보정 내역'
                    note='보정값을 공통 프로필로 저장했습니다. 적용 상태는 출력 감시에서 확인하세요.'
                else:
                    note=f'{tool} 보정 기록입니다. 공통 적용 여부는 출력 감시 상태에서 확인하세요.'
                if d.get('_history') and shared:
                    lines[0]+=' · '+d['_history'][0].split('\n')[0]
                if d.get('confirmed_locally'):
                    note='보정 완료 · 선택한 툴 번호는 이번 보정에만 사용했습니다. 출력 전에 장착 정보를 확인하세요.'
            else:note='보정 결과와 툴 상태를 확인하세요. 공통 프로필 저장 여부가 확인되지 않았습니다.'
            buttons=[('status','재보정 준비 확인')]
        elif s in STOPPED:
            title='후속 동작 취소됨'
            if self.borrowed:lines.append('자동 복귀하지 않습니다. 툴 위치를 확인하세요.')
            note='실제 정지, 툴 결합 및 복원 상태를 확인하세요.'
        elif s=='park_required' or (s=='ready' and not self.mounted and self.tool not in ('미장착','T1')):
            title='장착 툴 확인 필요'
            lines=['실제 장착 툴과 센서 상태를 다시 확인하세요.']
            note='다른 툴의 거치 여부와 실제 장착 상태, 원점을 확인하세요.'
        elif s=='ready' and self.read and self.guard.get('state') not in ('armed','needs_calibration'):
            title=GUARD.get(self.guard.get('state'),GUARD['unknown'])
            lines=['출력 감시 상태를 확인한 후 다시 시도하세요.']
        elif s in ('idle','ready','disabled','blocked'):
            title,reason,note=guidance(d)
            lines=[reason]+rows(d.get('alerts'))
        else:
            title='보정 오류' if s=='error' else '상태 확인 필요'
            if self.borrowed:lines.append('자동 복귀하지 않습니다. 툴 위치를 확인하세요.')
            note='정지 및 복원 상태를 확인하세요. 자동 재시도하지 않습니다.'
        records=d.get('_history',[]) if include_history else []
        if self.ready and records:
            lines+=['최근 보정 내역']+records
        elif s in DONE and len(records)>1:
            lines+=['이전 보정 내역']+records[1:]
        if self.read and s not in ACTIVE|STOPPING and s!='loading':
            buttons.append(('guard','출력 감시 상태'))
        return title,note,lines,buttons+[('start','보정 시작')]




    def application(self, result=False):
        g=self.guard
        if self.state in ACTIVE:return '보정 진행 중'
        if self.state in STOPPING:return '설정 복원 확인 중'
        if self.state in DONE and g.get('state')=='locked' and not self.data.get('_lock_id') and not g.get('recovery') and g.get('last')!='trip':
            return '설정 복원 확인 중'
        if self.locked:return '이동 잠김'
        if g.get('state')=='needs_calibration':return '보정 필요'
        if g.get('state') not in ('armed','monitoring','observe_only'):
            return '적용 여부 미확인'
        shared=g.get('profile')=='shared' and g.get('scope')=='T1-T4' and g.get('source_tool') in TOOLS
        if settings(g.get('sgt'))=='미확인' or g.get('groups') not in (24,48):
            return '적용 여부 미확인'
        if result:
            d=self.data
            if (not shared or d.get('scope')!='T1-T4' or d.get('source_tool')!=g.get('source_tool')
                    or d.get('expected_groups',24)!=g.get('groups')
                    or settings(d['groups'].get('SGT'))!=settings(g.get('sgt'))):
                return '새 설정 적용 미확인'
            return '감시 설정 일치'
        if shared:return '보정 적용됨'
        return 'T1만 적용됨' if g.get('profile')=='T1' else '적용 여부 미확인'

    def last_report(self):
        r=self.data.get('_report')
        if not r:return []
        outcome={'held':'기존 기준 유지','done':'새 기준 저장','error':'중단 · 상태 확인 필요','stopped':'사용자 중지'}[r['outcome']]
        notes=r['notes']
        retries=sum(str(n).startswith('재측정') for n in notes)
        skipped=sum(str(n).startswith(('후보 제외','구간 제외','최종 검증 제외')) for n in notes)
        header=f"최근 검사 · {r.get('time','')}\n{outcome} · 재측정 {retries}건 · 제외 {skipped}건"
        diagnostics=r.get('diagnostics',[])
        return [header]+[str(v) for v in r['alerts']+notes]+(diagnostics if isinstance(diagnostics,list) else [])

    def report_rows(self):
        d=self.data
        rows=[]
        precision=d.get('precision') if self.state in DONE else d.get('_saved')
        if isinstance(precision,dict) and precision:
            for axis in 'XY':
                group=precision.get(axis)
                if not isinstance(group,dict):continue
                scores=[]
                for key in '1234567':
                    item=group.get(key)
                    if not isinstance(item,dict):continue
                    score=item.get('score')
                    if type(score) in (int,float) and isfinite(score):
                        text=f'{score:.2f}점'
                        if item.get('selected'):
                            text+=' · 근소한 차이로 낮은 SGT 선택' if item.get('selection')=='near_lower_sgt' else ' · 선정'
                    else:
                        reason=str(item.get('reason') or '유효한 점수 없음')
                        reason=reason.replace('XY/'+axis+'/',axis+'축 ')
                        text='제외 · '+reason.replace('저속 여유 부족','저속 부하 여유 부족').replace('검증 불가','측정값 검증 불가')
                    scores.append(f'+{key}    {text}')
                if scores:rows.append(axis+'축 감도 비교\n'+'\n'.join(scores))
        if not rows:rows.append('저장된 후보 점수가 없습니다.')
        if self.state in DONE:
            g=d.get('groups',{})
            if isinstance(g,dict):
                rows.append('측정 결과\n직선 {} / {} · 복합 {} / 8\n이상 {}건 · 재측정 {}개 구간'.format(
                    g.get('검증 구간','—'),d.get('expected_groups',24),d.get('complex_paths','—'),g.get('이상','—'),d.get('retry_count','—')))
        history=d.get('_history') or []
        rows+=['보정 이력\n'+str(record) for record in history[:10]]
        latest=self.last_report()
        if latest and self.data['_report']['outcome']!='done' and precision:
            latest.append('아래 점수는 이전에 저장한 보정 기준입니다.')
        return latest+rows+self.data.get('_focus',[])

    def screen_view(self):
        """Render summary pages without using presentation text to authorize commands."""
        if self.state=='homing' and not self.intent and self.data.get('recovery_token'):
            d=self.data
            return (f"XY 복구 확인  {d['recovery_number']}/2  ·  {d['recovery_tool']}",
                    '확인 즉시 XY 홈 후 최대 700 mm/s로 재측정합니다.',
                    ['툴이 완전히 결합됐고 걸림·파손이 없는지 확인하세요.',
                     'Z 간격과 홈·측정 경로를 확보하고 손을 떼세요.',
                     '현장 감시와 비상정지가 가능할 때만 진행하세요. 90초 후 만료됩니다.'],
                    [('ask','보정 중지'),('clear_xy_'+d['recovery_token'],'안전 확인 · XY 홈 및 재측정')])
        if self.details=='confirm_unlock':
            return ('이동 잠금을 해제할까요?', '해제 후에도 자동으로 이동하지 않습니다.',
                    ['충돌·탈조·걸림이 없고 실제 위치와 툴 장착 상태가 맞는지 확인하세요.',
                     '위치가 다르거나 확실하지 않으면 취소하고 장치를 점검하세요.'],
                    [('confirm_unlock','점검 완료 · 해제'),('summary','취소')])
        if self.details=='unlock_result':
            ok,msg=self.unlock_result
            return ('잠금 해제 완료' if ok else '해제 보류','', [msg],[('summary','보정 화면으로')])
        if self.state in DONE and self.application()=='설정 복원 확인 중':
            return '설정 복원 확인 중','복원 상태를 다시 확인합니다.',['확인 전에는 새 보정을 시작할 수 없습니다.'],[('status','상태 다시 확인')]
        if self.state=='locked' and self.data.get('_lock_id') and not self.details:
            buttons=[('status','상태 확인')]
            if self.last_report():buttons.append(('report','보정 상세'))
            return ('이동 잠김',('해제 시 드라이버·가속도 복원 상태를 확인합니다.' if self.data.get('_restore') else '장치를 점검한 후 잠금을 해제하세요.'),self.last_report()[:1] or ['XY 보정 중 이상이 기록됐습니다.'],
                    buttons+[('ask_unlock','이동 잠금 해제')])
        if self.state=='focus_done':
            return ('집중 검사 완료','같은 속도 구간의 SG가 낮아지면 부하 증가 가능성이 있습니다. 소음은 직접 비교하세요.',
                    self.data.get('_focus',['상세 기록 확인 필요']),[('status','보정 화면으로')])
        if self.details=='focus' and self.ready:
            options=[('focus-circle','작은 원 시작'),('focus-short','짧은 이동 시작'),('focus-all','전체 시작')] if self.focus_allowed else []
            lines=['작은 원 · 반지름 5 / 7.5 / 10 / 12.5 / 15 / 20 mm\n경로별 요청 200 또는 400 mm/s',
                   '짧은 대각선 · 편도 5 / 10 / 20 mm\n경로별 요청 350 또는 700 mm/s',
                   '경로별 가속도 4천 / 8천 / 1만 2천 / 1만 6천 중심\nR5는 세부 검사 · 표본 부족 시 최대 8회 추가\n전체 57조건 · 약 21분 (추가 측정에 따라 변동)']
            note='시작하면 홈 확인 후 이동합니다. T1 결합과 경로를 확인하고 소음을 비교하세요.' if options else '장착한 T1을 선택하고 감시 대기 상태를 확인하세요.'
            return '구동 집중 검사',note,lines,options+[('summary','돌아가기')]
        if self.details=='report' and (not self.locked or self.data.get('_report')):
            if self.locked:
                return '이동 잠김','기록 조회만 가능합니다.',self.last_report(),[('summary','돌아가기')]
            return ('보정 상세','점수가 높을수록 측정값이 안정적입니다.\n제외된 감도는 선택하지 않습니다.',
                    self.report_rows(),[('summary','돌아가기')])
        if self.details=='metrics' and not self.locked and self.guard.get('state') not in ('error','unknown'):
            g=self.guard
            raw=self.guard_view()[2][2:]
            raw+=['최근 센서값 · {}축  SG {}'.format(g.get('axis','—'),g.get('sg','—'))]
            if isinstance(g.get('reasons'),dict):
                for key,count in g['reasons'].items():
                    reason={'context':'감시 조건 밖','z':'Z축 이동','latency':'응답 지연','driver':'모터 상태 확인 필요','cross_segment':'구간 전환'}.get(key,key)
                    raw.append(f'{reason} · {count}회')
            return '감시 상세','누적 기록은 현재 발생 중인 이상과 다를 수 있습니다.',raw,[('guard','출력 감시로')]
        title,note,lines,buttons=self.view(include_history=False)
        if self.details:
            g=self.guard
            recent=g.get('last_suspicion')
            dock=g.get('last_dock')
            if self.locked:title='이동 잠김'
            elif (g.get('state') in ('monitoring','observe_only') and isinstance(dock,dict)
                  and type(dock.get('sample')) is int and dock['sample']==g.get('samples')):
                title='툴 교체 부하 확인'
            elif title==GUARD['monitoring'] and ((g.get('last')=='warning' and isinstance(g.get('samples'),int)) or
                    (isinstance(recent,dict) and recent.get('sample') is not None and recent.get('sample')==g.get('samples'))):
                title='부하 이상 의심'
            hints={'툴 교체 부하 확인':'교체 중 부하 신호가 반복됐습니다. 결합 상태를 확인하세요.', '감시 대기':'출력이 시작되면 조건에 맞는 구간을 감시합니다.',
                   'XY 부하 감시 중':'출력 중 모터 부하를 확인하고 있습니다.',
                   '부하 이상 의심':'부하가 평소와 다릅니다. 출력 상태를 확인하세요.',
                   '이동 잠김':'이동이 차단된 상태입니다.',
                   '관찰 전용':'지금은 기록만 하고 자동 차단하지 않습니다.'}
            summary=['현재 상태\n'+hints.get(title,'감시 조건을 확인하세요.'),'\n'.join(lines[:2])]
            if self.locked:
                note='장치 점검과 복구 확인이 필요합니다.'
            elif g.get('profile')=='shared' and title in ('감시 대기','XY 부하 감시 중','부하 이상 의심','관찰 전용'):
                note='정속 직선에서만 자동 차단합니다.\n복합 경로는 기록만 합니다.\n툴 교체 중에는 판정하지 않습니다.'
            if not self.locked and g.get('profile')=='shared' and 'dock_events' in g:
                note='정속 직선에서만 자동 차단합니다. 복합 경로와 툴 교체는 기록만 합니다.'
                summary.append(f"재시작 이후 교체 중 접촉 의심 {g['dock_events']}건 · 부하 증가 {g.get('trend_events',0)}건")
            if title=='툴 교체 부하 확인':
                note='부하 신호만으로 충돌이나 탈조를 확정할 수 없습니다.'
            if isinstance(dock,dict) and dock.get('axis') in ('X','Y'):
                summary.append('최근 교체 기록 · '+dock['axis']+'축 · '+('장착 감지' if dock.get('attached') is True else '장착 여부 확인 필요'))
            audit=g.get('slip_verify') or {}
            if isinstance(audit,dict) and (audit.get('errors') or audit.get('dropped')):
                summary.append('기록 확인 · 저장 오류 {}건 · 누락 {}건'.format(audit.get('errors',0),audit.get('dropped',0)))
            evidence=g.get('last_margin')
            if not evidence and isinstance(recent,dict):
                item=recent.get('load_evidence') or recent
                if isinstance(item,dict):
                    values=item.get('window') or recent.get('sg_history')
                    code={'repeated_drop_and_swing':'swing','persistent_low':'persistent',
                          'sustained_drop':'persistent','sustained_near_zero':'persistent',
                          'median_collapse':'persistent','repeated_flag':'contact',
                          'consecutive_flags':'contact'}.get(item.get('reason'))
                    if code and isinstance(values,(list,tuple)) and values:
                        evidence=dict(axis=recent.get('axis'),kind=code,sg=values[-1])
            if isinstance(evidence,dict) and evidence.get('axis') in ('X','Y'):
                label={'contact':'접촉 의심','swing':'반복 급락','persistent':'부하 지속'}.get(evidence.get('kind'))
                if label:summary.append('최근 부하 기록 · '+evidence['axis']+'축 · '+label+' · SG '+str(evidence.get('sg')))
            if g.get('margin_recovered'):summary.append('단발 저하 후 회복 기록 '+str(g['margin_recovered'])+'건')
            if g.get('suspicions'):summary.append('이전 기록 포함 · 이상 의심 {}회'.format(g['suspicions']))
            return title,note,summary,[('metrics','감시 상세'),('summary','보정 화면으로')] if not self.locked else [('summary','보정 화면으로')]
        if self.ready:
            estimate=lines[0].split(' · ')[-1]
            title=self.application()
            note=note.replace('보정 시작 전 이동 경로에 부딪힐 물건이 없는지 확인하세요.', '보정 시작 전 이동 경로에 부딪힐 물건이\n없는지 확인하세요.')
            todo=lines[1:-1]
            if self.choose_tool and not self.available:
                todo=['현재 선택 가능한 툴이 없습니다. 거치 상태를 확인하세요.']
            if not todo:
                todo=['필요할 때만 다시 보정하세요.' if '적용됨' in title else '이동 경로를 확인하고 보정을 시작하세요.']
            lines=['다음 단계\n'+'\n'.join(todo),'예상 시간\n'+estimate]
            if self.last_report():lines.insert(0,self.last_report()[0])
            extra=[('focus','집중 검사')] if self.data.get('focus_available') else []
            return title,note,lines,[('report','보정 상세'),('guard','출력 감시')]+extra+[('start','보정 시작')]
        if self.state in DONE and title=='보정 완료':
            values=settings(self.data['groups']['SGT']).replace('X ','X축  +').replace('Y ','Y축  +')
            shared=self.data.get('scope')=='T1-T4'
            summary=['축별 감도 (SGT)\n'+values,
                     '저장 상태\n'+('공통 설정 저장 완료' if shared else '기존 보정 기록'),
                     '적용 상태\n'+self.application(True)]
            if type(self.data.get('retry_count')) is int and self.data['retry_count']>0:summary.append('재측정 · {}개 구간'.format(self.data['retry_count']))
            if '원위치 거치 완료' in lines:summary.append('원래 거치대로 복귀했습니다.')
            if not self.data.get('confirmed_locally'):
                note='실시간 상태는 출력 감시에서 확인하세요.'
            return title,note,summary,[('report','보정 상세'),('guard','출력 감시'),('status','재보정 준비 확인')]
        if self.state in ('error','locked','blocked','stopped','park_required') and self.last_report():
            if self.state=='error' and not self.locked and self.data['_report']['outcome']=='held':
                title='검증 부족 · 기존 기준 유지'
                note='새 보정값은 저장하지 않았습니다. 툴 장착 상태를 확인하세요.'
            lines+=self.last_report()[:1]
            buttons=[('report','보정 상세')]+[b for b in buttons if b[0]!='start']
        return title,note,lines,buttons

def history(root):
    # Only the UI owns this journal. Never change the worker's status or profile.
    journal=root/'ui_history.json'
    records=[]
    try:
        if journal.exists():
            entries=json.loads(journal.read_text(encoding='utf8'))
            if not isinstance(entries,list) or not all(isinstance(r,dict) and isinstance(r.get('text'),str) for r in entries):
                return []
            records=entries[:10]
        path=root/'status.json'
        stamp=path.stat().st_mtime_ns
        d=json.loads(path.read_text(encoding='utf8'))
        if (path.stat().st_mtime_ns==stamp and isinstance(d,dict) and d.get('state') in DONE
                and d.get('scope')=='T1-T4' and d.get('complex_paths')==8
                and not any(r.get('id')==stamp for r in records)):
            check=Flow(lambda cmd:d)
            check.request('status')
            if check.view()[0]=='보정 완료':
                when=datetime.fromtimestamp(stamp/1e9).strftime('%Y.%m.%d  %H:%M:%S')
                text=when+'\nSGT · '+settings(d['groups']['SGT'])+'\n직선 {0}/{0} · 복합 8/8 · 이상 0'.format(d.get('expected_groups',24))
                if type(d.get('retry_count')) is int and d['retry_count']>0:
                    text+='\n재측정 {}개 구간'.format(d['retry_count'])
                records=[dict(id=stamp,text=text)]+records[:9]
                tmp=journal.with_suffix('.tmp')
                tmp.write_text(json.dumps(records,ensure_ascii=False),encoding='utf8')
                tmp.replace(journal)
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        pass
    return [r['text'] for r in records]
