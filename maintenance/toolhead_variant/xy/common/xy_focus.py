"""FLEX4 .151 diagnostic only. No changes to driver settings or guard profiles."""
import json,math,time
from collections import defaultdict
from statistics import median
from engine import save
from xy_paths import ring,CENTER
from xy_complex import acquire,point

MODES=('focus-circle','focus-short','focus-all')
ACCELS=tuple(range(4000,16001,2000))
RADII=(5,7.5,10,12.5,15,20)
LENGTHS=(5,10,20)
BASE=4
EXTRA=8
MIN_BANDS=2
BASE_SECONDS={'focus-circle':960,'focus-short':300,'focus-all':1260}


# T1 .151 run 1797309490977062776. Keep a 4000 reference per feed.
def selected_accels(kind,size,feed):
    core=(4000,8000,12000,16000)
    if kind=='circle':
        if size==5 and feed==200:return ACCELS
        if feed==400 or size in (5,20):return core
        if size in (12.5,15):return (4000,16000)
        return ()
    if feed==700 or size==20:return core
    if size==10:return (4000,16000)
    return ()

def comparison_limit(label,accel,count,missing):
    # On this path both feeds lacked overlap even after 12 passes.
    return (label=='짧은 대각선 20 mm' and accel==16000 and count>=8
            and bool(missing) and all(m.endswith('기준 비교') for m in missing))

def plan(mode):
    if mode not in MODES:raise ValueError('지원하지 않는 집중 검사')
    jobs=[]
    for kind in ('circle','short'):
        if mode not in ('focus-all','focus-'+kind):continue
        for size in (RADII if kind=='circle' else LENGTHS):
            if kind=='circle':
                # Same chord resolution as the normal small-circle trial.
                loop=ring(CENTER[0],size)
                pts=loop*math.ceil(50/size)+[loop[0]]
                speeds=(200,400)
                label=f'작은 원 R{size}'
            else:
                d=size/math.sqrt(2)
                origin=(CENTER[0]-d/2,CENTER[1])
                pts=[origin]
                for _ in range(math.ceil(30/size)):
                    for sign in (1,-1):
                        pts.extend([(origin[0]+d,origin[1]+sign*d),origin])
                speeds=(350,700)
                label=f'짧은 대각선 {size} mm'
            pts=tuple((round(x,4),round(y,4)) for x,y in pts)
            if (pts[0]!=pts[-1] or not all(abs(x-CENTER[0])<=21 and abs(y-CENTER[1])<=21 for x,y in pts)
                    or any(not .1<=math.dist(p,q)<=20.001 for p,q in zip(pts,pts[1:]))):
                raise ValueError('집중 검사 경로 범위 오류')
            for feed in speeds:
                for accel in selected_accels(kind,size,feed):
                    jobs.append((label,feed,accel,pts))
    return jobs

def speed_band(velocity):
    return int(abs(velocity)//50)

def summarize(rows):
    # Match axis, sign, phase and speed band across passes before comparing SG.
    groups=defaultdict(lambda:[[] for _ in range(BASE)])
    for r in rows:
        if not r['valid']:continue
        v=r['velocity']
        if r['flag'] or not 0<r['sg']<1023:continue
        k=(r['axis'],r['phase'],v>0,speed_band(v))
        # Four disjoint pools. Every fourth pass stays out of the training data.
        groups[k][r['pass']%BASE].append(r['sg'])
    result={}
    for a in 'XY':
        samples=[r for r in rows if r['valid'] and r['axis']==a]
        drift=[]
        centers={}
        for k,runs in groups.items():
            if k[0]!=a or min(map(len,runs))<3:continue
            base=median([median(g) for g in runs[:3]])
            if base>0:
                drift.append(abs(median(runs[3])-base)/base)
                centers[str(k)]=median([median(g) for g in runs])
        result[a]=dict(centers=centers,samples=len(samples),matched=len(drift),
            deviation=round(100*max(drift),1) if drift else None,
            flags=sum(r['flag'] for r in samples),zeros=sum(r['sg']==0 for r in samples))
    return result

def needs_more(axes,reference=None):
    # A flagged measurement is not an invitation to repeat the motion.
    if any(g['flags'] or g['zeros'] for g in axes.values()):return []
    missing=[]
    for a in 'XY':
        current=axes[a]['centers']
        if len(current)<MIN_BANDS:
            missing.append(a+'축 표본')
        elif reference:
            base=reference[a]
            if (not base['flags'] and not base['zeros'] and len(base['centers'])>=MIN_BANDS
                    and len(current.keys() & base['centers'].keys())<MIN_BANDS):
                missing.append(a+'축 기준 비교')
    return missing

def compare_accels(output):
    # Same path, requested speed, axis, sign, phase and speed band only.
    baseline={}
    for condition in output:
        for axis,group in condition['axes'].items():
            key=(condition['label'],condition['feed'],axis)
            if condition['accel']==ACCELS[0]:baseline[key]=group
            ref=baseline[key]
            deltas=[]
            if not any(g['flags'] or g['zeros'] for g in (group,ref)):
                for band,center in group['centers'].items():
                    start=ref['centers'].get(band,0)
                    if start>0 and center>0:deltas.append((center/start-1)*100)
            group['compared']=len(deltas)
            group['change']=round(median(deltas),1) if len(deltas)>=MIN_BANDS else None

def run(d,mode,slot,root,dirty,status,permit,verify):
    jobs=plan(mode)
    expected=16000
    def check():
        permit()
        return d.state(True,slot,expected_accel=expected)
    def set_accel(value):
        nonlocal expected
        if value not in ACCELS:raise ValueError('가속도 범위 오류')
        d.gc(f'SET_VELOCITY_LIMIT ACCEL={value}')
        expected=value
        if d.query('toolhead')['toolhead']['max_accel']!=value:
            raise ValueError('가속도 적용 확인 필요')
    def reposition(p):
        check()
        d.gc('G90\n'+point(p,200)+'\nM400')
        d.at(check(),p)
    check()
    verify()
    d.start_motion()
    output=[]
    references={}
    stamp=time.time_ns()
    with (root/f'focus-{stamp}.jsonl').open('x') as log:
        d.gc('M400')
        check()
        d.gc('SAVE_GCODE_STATE NAME=XY151_FOCUS')
        save(dirty,dict(mode=mode,max_accel=16000))
        try:
            d.gc('G90')
            import xy_rehome as rh
            session=rh.Session(root,d,slot,check,permit)
            last=None
            for i,(label,feed,accel,pts) in enumerate(jobs):
                def measure():
                    nonlocal last
                    check()
                    if last!=pts[0]:reposition(pts[0])
                    d.at(check(),pts[0])
                    verify()
                    check()
                    set_accel(accel)
                    rows=[]
                    peaks=[]
                    reference=references.get((label,feed))
                    first_missing=[]
                    for j in range(BASE+EXTRA):
                        if j>=BASE:
                            check()
                            d.at(check(),pts[0])
                            verify()
                        status(label,feed,accel,i,len(jobs),j)
                        check()
                        before=d.query('toolhead')['toolhead']['estimated_print_time']
                        batch=acquire(d,pts,feed,j,check,permit)
                        # Peak of Klipper's planned vector speed, never encoder feedback.
                        peak=max(max(v,v+acc*dt) for start,dt,v,acc,_,_ in d.motion if start>=before-.001)
                        if not 0<peak<=feed+.1:raise ValueError('궤적 속도 확인 필요')
                        peaks.append(peak)
                        for row in batch:
                            row.update(label=label,feed=feed,accel=accel,peak=peak)
                            print(json.dumps(row,ensure_ascii=False),file=log)
                        log.flush()
                        rows.extend(batch)
                        if j+1>=BASE:
                            axes=summarize(rows)
                            missing=needs_more(axes,reference)
                            if j+1==BASE:first_missing=missing
                            if not missing or comparison_limit(label,accel,j+1,missing):break
                    if accel==ACCELS[0]:references[label,feed]=axes
                    last=pts[-1]
                    output.append(dict(label=label,feed=feed,accel=accel,
                        peak=round(median(peaks),1),axes=axes,repeats=len(peaks),
                        extra=len(peaks)-BASE,initial_shortage=first_missing,shortage=missing,
                        flagged=any(g['flags'] or g['zeros'] for g in axes.values())))
                    d.at(check(),pts[-1])
                try:measure()
                except rh.RECOVERABLE as exc:
                    def again():
                        nonlocal last
                        last=None
                        del output[i:]
                        if accel==ACCELS[0]:references.pop((label,feed),None)
                        measure()
                    log.flush()
                    session.run(f'{stamp}-{i}-{label}-{feed}-{accel}',verify,again,exc,
                                prepare=lambda:set_accel(16000))
            check()
            verify()
            reposition(CENTER)
        finally:
            try:d.gc('M400')
            finally:
                set_accel(16000)
                d.gc('RESTORE_GCODE_STATE NAME=XY151_FOCUS MOVE=0')
                dirty.unlink()
    check()
    verify()
    compare_accels(output)
    return dict(schema=2,extra=sum(c['extra'] for c in output),
                sparse=sum(bool(c['shortage']) for c in output),
                flagged=sum(c['flagged'] for c in output),stamp=stamp,time=time.strftime('%Y-%m-%d %H:%M'),mode=mode,conditions=output)
