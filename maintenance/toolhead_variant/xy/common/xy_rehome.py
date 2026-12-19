"""One recovery per measurement session. No implicit permission from planned coordinates."""
import math, time, secrets
from engine import save
import xy_policy as policy
from xy_paths import CENTER

LIMIT=2

def operator(root,token,slot,attempt,check):
    import json
    status=root/'status.json'
    ack=root/('clear-'+token)
    prev=json.loads(status.read_bytes())
    until=time.monotonic()+90
    if ack.exists():raise ValueError('중복 복구 확인')
    save(status,dict(prev,state='homing',recovery_token=token,recovery_until=until,
                     recovery_number=attempt,recovery_tool='T'+str(slot+1),
                     message='XY 홈 및 재측정 전 현장 확인 필요'))
    try:
        while time.monotonic()<until:
            check()
            if ack.exists():
                stamp=float(ack.read_text())
                now=time.monotonic()
                if now>=until or not 0<=now-stamp<=3:raise ValueError('확인 유효시간 초과')
                return dict(token=token,slot=slot,stamp=stamp,clear=True,tool_secure=True,unobstructed=True)
            time.sleep(.4)
        raise ValueError('90초 이내 현장 확인 없음')
    finally:
        ack.unlink(missing_ok=True)
        save(status,prev)

class XYMismatch(RuntimeError): pass
class Slip(ValueError): pass
RECOVERABLE=(XYMismatch,Slip)

def xyz(t):
    pos=tuple(t['position'][:3])
    if len(pos)!=3 or not all(math.isfinite(a) for a in pos):
        raise ValueError('좌표 정보 부족')
    return pos

def check_endpoint(t,p):
    pos=xyz(t)
    if len(p) not in (2,3) or not all(math.isfinite(a) for a in p):
        raise ValueError('목표 좌표 확인 필요')
    if len(p)==3 and abs(pos[2]-p[2])>.05:
        raise ValueError('Z 좌표 불일치')
    if max(abs(a-b) for a,b in zip(pos[:2],p))>.05:
        raise XYMismatch(f'XY 목표 {tuple(p)} / 보고 {pos}')

class Session:
    def __init__(self,root,d,slot,check,cancel):
        self.root,self.d,self.slot,self.check,self.cancel=root,d,slot,check,cancel
        self.used=0
        self.z=xyz(check())[2]

    def guard(self):
        self.cancel()
        if self.d.sensor_changed or (self.root/'fault.json').exists():
            raise ValueError('센서 변경 또는 이동 잠금')

    def snapshot(self):
        self.guard()
        x,y,z=xyz(self.check())
        if not (10<=x<=policy.SAFE_X and 10<=y<=policy.SAFE_Y and z>=20 and abs(z-self.z)<.01):
            raise ValueError('복구 범위 또는 Z 확인 필요')
        return x,y,z

    def drivers(self,verify):
        verify()
        for axis in 'XY':
            self.guard()
            self.d.read(axis)  # device.read raises on driver faults, including thermal flags.

    def run(self,stage,verify,retry,exc,*,blocked=False,prepare=None):
        token=secrets.token_hex(16)
        path=self.root/('incident-'+token+'.json')
        data=dict(stage=stage,token=token,slot=self.slot,at=time.time(),state='held',
                  kind=type(exc).__name__,reason=str(exc),confirmed=False,unit=policy.MODEL)
        if hasattr(exc,'raw'):data['raw']=exc.raw
        save(path,data)
        def record(state,**extra):
            data.update(state=state,**extra)
            save(path,data)
        d=self.d
        try:
            if blocked or self.used>=LIMIT or self.slot not in range(4) or not isinstance(exc,RECOVERABLE):
                raise exc
            self.used+=1
            data["attempt"]=self.used
            self.guard()
            d.gc('M400')
            before=self.snapshot()
            self.drivers(verify)
            if prepare:
                prepare()
                self.snapshot()
            policy.routing.layout(d)
            record('checking',position=before)
            gate=getattr(d,'recovery_clearance',None)
            if not callable(gate) and getattr(d,'operator_panel',False) is True:
                gate=lambda key,slot:operator(self.root,key,slot,self.used,self.snapshot)
            if not callable(gate):raise ValueError('충돌·걸림 및 XY 홈 경로 확인 필요')
            start=time.monotonic()
            proof=gate(token,self.slot)
            if not (isinstance(proof,dict) and proof.get('token')==token and proof.get('slot')==self.slot
                    and all(proof.get(k) is True for k in ('clear','tool_secure','unobstructed'))
                    and start<=proof['stamp']<=time.monotonic()):
                raise ValueError('복구 안전 확인 불일치')
            record('homing')
            d.s.settimeout(60)
            try:
                self.drivers(verify)
                check_endpoint(dict(position=self.snapshot()),before)
                self.guard()
                if time.monotonic()-proof['stamp']>5:raise ValueError('경로 확인 만료')
                d.gc('G28 X Y\nM400')
            finally:
                d.s.settimeout(10)
            self.guard()
            self.drivers(verify)
            t=d.state(True,self.slot,xy_recovery=True)
            check_endpoint(t,(0,255,self.z))
            if abs(xyz(t)[2]-self.z)>=.01:raise ValueError('홈 후 Z 변경')
            self.guard()
            d.gc('G90\nG1 X%g Y%g F3000\nM400'%CENTER)
            check_endpoint(dict(position=self.snapshot()),(*CENTER,self.z))
            self.drivers(verify)
            self.guard()
            record('retry')
            try:
                result=retry()
            except RECOVERABLE as repeat:
                record('interrupted',failure=str(repeat))
                return self.run(stage,verify,retry,repeat,prepare=prepare)
            self.snapshot()
            self.drivers(verify)
            self.guard()
            record('remeasured')
            return result
        except Exception as error:
            record('failed',failure=str(error),step=data['state'])
            raise

def can_rebound(used,low_only,quick,confirm,alerts,healthy):
    return used<LIMIT and not low_only and quick and not confirm and not alerts and bool(healthy)
