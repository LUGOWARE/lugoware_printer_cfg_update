"""One shot policy. No automatic retry from a disconnected or unknown sensor."""
import time
from engine import save

class Lockout(Exception): pass

def trip(path,reason,tool):
    save(path,dict(state='locked',reason=reason,tool=tool,ts=time.time()))

def recover(path, read, home, route):
    import json
    record=json.loads(path.read_text())
    if record['state']!='locked': raise Lockout('이미 시도한 복구')
    def guard(expected,homed=False):
        for _ in range(3):
            st=read()
            if any(st.get(k) is not True for k in ('stopped','clear','tool_verified','z_safe',
               'route_clear','thermal_safe','retry_idle','sensor_valid','slot_verified')):
                raise Lockout('복구 안전 조건 확인 필요')
            if st.get('attached') is not expected or st.get('tool')!='T1':
                raise Lockout('툴 상태 불일치')
            if homed and st.get('fresh_xy_home') is not True:
                raise Lockout('원점 복귀 확인 실패')
    if record['tool'] not in ('T1','empty'): raise Lockout('툴 확인 필요')
    attached=record['tool']=='T1'
    guard(attached)
    record['state']='attempted'
    save(path,record)
    home()
    guard(attached,True)
    route('park' if attached else 'dock')
    guard(not attached,True)
    record['state']='verified'
    save(path,record)
    return record
