"""Publish only the finished run tied to the acknowledged parking fault."""
import hashlib,json,os,re,shutil,time
from engine import save,digest,SPEEDS,repeated_axes
NAME='xy_motor_calibration_shared.json'
KEYS=('printer','stepper_x','stepper_y','tmc5160 stepper_x','tmc5160 stepper_y')
def sha(p):
    if p.is_symlink():raise ValueError('보정 파일 경로 확인 필요')
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

def bind(root,q,profile):
    f=root/'fault.json'
    record=json.loads(f.read_bytes())
    if record['state']!='locked' or (root/'stop').exists() or (root/'restore_required.json').exists():return
    if record['reason'][:240]!=json.loads(q.read_bytes())['reason']:return
    record['finished']=[q.name,sha(q),sha(profile)]
    save(f,record)

def candidate(root,record,device):
    name,h,old=record['finished']
    if not re.fullmatch(r'run-[0-9]+\.unapplied\.json',name) or old!=sha(root/NAME):raise ValueError()
    q=root/name
    if not h or sha(q)!=h:raise ValueError()
    doc=json.loads(q.read_bytes())
    if doc['active'] is not False or doc['reason']!=record['reason'][:240]:raise ValueError()
    obj=doc['candidate']
    if obj['checksum']!=digest({k:v for k,v in obj.items() if k!='checksum'}):raise ValueError()
    if (obj['schema']!=1 or obj['policy']!=2 or obj['scope']!='T1-T4' or obj['source_tool'] not in ('T1','T2','T3','T4')
        or tuple(obj['speed_grid'])!=tuple(SPEEDS) or len(obj['limits'])!=48 or len(obj['complex_observations'])!=8
        or repeated_axes(obj['complex_observations'])):raise ValueError()
    for a in 'XY':
        if type(obj['sgt'][a])!=int or obj['sgt'][a] not in range(1,8):raise ValueError()
        for v in SPEEDS:
            for sign in (-1,1):
                t=obj['limits']['XY/%s/%+d'%(a,v*sign)]
                if not (0<t['floor']<t['median']<1023 and t['train']>=24 and t['validation']>=8):raise ValueError()
    if device is None:import device
    cfg=device.rpc('objects/query',objects={'configfile':['settings']})[0]['status']['configfile']['settings']
    if obj['fingerprint']!=digest(['XY_SHARED',2,{k:cfg[k] for k in KEYS}]):raise ValueError()
    return obj

def finish(root,archive,expected,device,recheck):
    f=root/'fault.json'
    record=json.loads(f.read_bytes()) if f.exists() else {}
    obj=None
    msg='이동 잠금 해제 · 기존 설정 유지 · 새 보정 가능'
    if 'finished' in record and expected is None and not (root/'stop').exists():
        try:obj=candidate(root,record,device)
        except (KeyError,TypeError,ValueError,AttributeError,OSError):
            msg='완료 기록 불일치 · 기존 설정 유지 · 재보정 가능'
    moved=[]
    published=[]
    try:
        recheck()
        for name in ('status.json','stop','xy_motor_calibration_shared.pending'):
            p=root/name
            if p.exists():
                os.replace(p,archive/name)
                moved.append(p)
        if obj:
            msg='보정 저장 · X +%d Y +%d · 이동 잠금 해제'%(obj['sgt']['X'],obj['sgt']['Y'])
            report=dict(time=time.strftime('%Y-%m-%d %H:%M'),tool=obj['source_tool'],outcome='done',message=msg,
                notes=['파킹 오류 점검 후 검증 완료 결과 복원'],diagnostics=[],alerts=[])
            for name,data in ((NAME,obj),('last_calibration_report.json',report)):
                p=root/name
                if p.is_symlink():raise ValueError('파일 경로 확인')
                if p.exists():shutil.copy2(p,archive/name)
                save(p,data)
                published.append(p)
        recheck()
        for p in (f,root/'restore_required.json'):
            if p.exists():
                os.replace(p,archive/p.name)
                moved.append(p)
    except BaseException:
        for p in reversed(published):
            if (archive/p.name).exists():os.replace(archive/p.name,p)
            else:p.unlink(missing_ok=True)
        for p in reversed(moved):os.replace(archive/p.name,p)
        raise
    return msg
