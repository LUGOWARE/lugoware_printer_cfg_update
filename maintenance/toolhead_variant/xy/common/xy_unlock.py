"""Acknowledge a single XY calibration fault. Read-only driver checks, no motion."""
import json, hashlib, os, sys, time, subprocess
from pathlib import Path
from urllib.request import urlopen
from engine import calibration_temperatures_ok

ROOT=Path(__file__).resolve().parent
SENSOR='filament_switch_sensor toolhead_sensor'
TOOL='gcode_macro TOOL_STATE'
AUX='heater_generic Toolhead'

def snapshot(w):
    objects=['webhooks=state','print_stats=state','idle_timeout=state','motion_report=live_velocity,live_extruder_velocity',
             'virtual_sdcard=is_active,file_path','pause_resume=is_paused','flex_xy_guard=state',
             'toolhead=position,homed_axes,max_accel','heaters=available_heaters','heater_bed','extruder',SENSOR,TOOL]
    if w:objects.append(AUX)
    with urlopen('http://127.0.0.1:7125/printer/objects/query?'+'&'.join(objects).replace(' ','%20'),timeout=1) as r:
        return json.load(r)['result']['status']

def check(s,w,confirmed_empty=False):
    if (s['webhooks']['state']!='ready' or s['print_stats']['state'] not in ('standby','complete','cancelled')
        or (s['print_stats']['state']!='standby' and
            (s['virtual_sdcard'].get('file_path',True) is not None
             or s['motion_report'].get('live_extruder_velocity')!=0))
        or s['idle_timeout']['state']!='Idle' and s['idle_timeout']['state']!='Ready'
        or s['motion_report']['live_velocity']!=0 or s['virtual_sdcard']['is_active']
        or s['pause_resume']['is_paused'] or s[TOOL]['changing'] or s['flex_xy_guard']['state']!='locked'):
        raise ValueError('프린터 대기 및 정지 상태를 확인하세요.')
    sense=s[SENSOR]
    mounted=sense['filament_detected']
    slot=s[TOOL]['active_tool']
    if type(mounted)!=bool or type(slot)!=int or slot not in (-1,0,1,2,3) or (not mounted and slot!=-1 and not confirmed_empty):
        raise ValueError('툴 번호와 장착 상태를 확인하세요.')
    heaters=s['heaters']['available_heaters']
    if set(heaters)!=({'extruder','heater_bed',AUX} if w else {'extruder','heater_bed'}):
        raise ValueError('히터 구성을 확인하세요.')
    if w:
        aux=s[AUX]
        if (sense.get('state')==aux.get('sensor_state')=='checking' and not aux.get('power')
                and not aux.get('reconnect_pending') and all(s[h]['target']==0 for h in heaters)):
            return None
        if (sense.get('state')!=('connected' if mounted else 'disconnected')
            or sense.get('sensor_connected') is not mounted):
            raise ValueError('보조 툴 센서 상태를 확인하세요.')
    if w and mounted and type(aux.get('temperature')) in (int,float) and aux['temperature']>=80:
        raise ValueError('보조 툴 온도 80°C 이상 · 발열 및 센서를 확인하세요.')
    if not calibration_temperatures_ok(s,heaters):
        raise ValueError('히터를 끄고 노즐 80°C 미만, 베드 50°C 미만인지 확인하세요.')
    return mounted,slot,s['toolhead']['homed_axes'],tuple(s['toolhead']['position'][:3])

def records(root,token):
    fault=root/'fault.json'
    dirty=root/'restore_required.json'
    if any(p.is_symlink() for p in (fault,dirty)):
        raise ValueError('잠금 파일 확인 필요')
    raw=fault.read_bytes() if fault.exists() else b''
    if fault.exists():
        record=json.loads(raw)
        if record.get('state')!='locked' or not isinstance(record.get('reason'),str) or not record['reason']:
            raise ValueError('출력 감시 정지 또는 알 수 없는 오류는 별도 점검이 필요합니다.')
    if dirty.exists():
        blob=dirty.read_bytes()
        expected=json.loads(blob)
        if not isinstance(expected,dict) or not expected:raise ValueError('복원 파일 확인 필요')
        raw+=b'\0'+blob
    else:
        expected=None
    if not raw or hashlib.sha256(raw).hexdigest()!=token:
        raise ValueError('잠금 기록이 변경됐습니다. 다시 확인하세요.')
    return expected

def valid_fault(root,token):
    records(root,token)
    return root/'fault.json'

def verify_restore(expected,st,device=None):
    if st['toolhead'].get('max_accel')!=16000:
        raise ValueError('가속도 16000 복원 확인 필요')
    if set(expected)=={'mode','max_accel'} and expected['mode'] in ('focus-circle','focus-short','focus-all') and expected['max_accel']==16000:
        return
    if set(expected)!={'X','Y'}:raise ValueError('지원하지 않는 복원 기록')
    if device is None:import device
    import re
    for a in 'XY':
        pair=expected[a]
        if (type(pair)!=list or len(pair)!=2 or any(type(v)!=int for v in pair)
                or pair[0] not in (8,12) or pair[1] not in range(8)):
            raise ValueError('드라이버 복원 기록 확인 필요')
        def reg(name):
            msgs=device.gc('DUMP_TMC STEPPER=stepper_'+a.lower()+' REGISTER='+name)
            return int(re.search(name+r':\s*([0-9a-fA-F]{8})',' '.join(msgs))[1],16)
        if (reg('GCONF')!=pair[0] or device.cool(a)!=pair[1]<<16
                or reg('CHOPCONF') not in (0x14608153,0x14410153)):
            raise ValueError(a+'축 드라이버 모드·SGT·초퍼 복원 확인 필요')

def acknowledge(root,token,w,read=snapshot,device=None,confirmed_empty=False):
    expected=records(root,token)
    deadline=time.monotonic()+2.5
    previous=None
    while True:
        st=read(w)
        current=check(st,w,confirmed_empty)
        if time.monotonic()>=deadline:raise ValueError('센서가 안정된 후 다시 확인하세요.')
        if current is not None and current==previous:break
        if current is not None and previous is not None:raise ValueError('위치 또는 툴 상태가 변경됐습니다.')
        previous=current
        time.sleep(.15)
    if expected is not None:
        verify_restore(expected,st,device)
        final=read(w)
        if check(final,w,confirmed_empty)!=current or final['toolhead'].get('max_accel')!=16000:
            raise ValueError('복원 확인 중 상태 변경')
    f=valid_fault(root,token)
    archive=root/('unlock-'+str(time.time_ns()))
    archive.mkdir()
    from xy_finish import finish
    (archive/'confirmed.json').write_text(json.dumps(dict(timestamp=time.time(),state=current,token=token)))
    if not current[0] and current[1]!=-1:
        valid_fault(root,token)
        if device is None:import device
        device.gc('SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=-1')
        current=(False,-1,*current[2:])
        if check(read(w),w)!=current:raise ValueError('미장착 상태 재확인 필요')
    def recheck():
        valid_fault(root,token)
        if confirmed_empty and check(read(w),w)!=current:raise ValueError('해제 중 상태 변경')
    return finish(root,archive,expected,device,recheck)

def main():
    import fcntl
    if len(sys.argv)!=3 or sys.argv[1]!='--confirmed':raise ValueError('현장 확인이 필요합니다.')
    import xy_policy as policy
    with (ROOT/'run.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise ValueError('보정 중에는 해제할 수 없습니다.')
        return acknowledge(ROOT,sys.argv[2],policy.AUXILIARY,confirmed_empty=True)
if __name__=='__main__':
    try:message=main()
    except Exception as e:print(json.dumps(dict(ok=False,message=str(e)[:120])))
    else:print(json.dumps(dict(ok=True,message=message)))
