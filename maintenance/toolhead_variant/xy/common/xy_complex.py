"""Collect complex motion separately from the existing T1 straight print guard."""
import json,time
from load_protection import LoadClassifier
from engine import InsufficientSamples,retry_safe
from xy_paths import plan,classify,summarize,CENTER

def point(p,v):
    return 'G1 X%.4f Y%.4f F%d'%(p[0],p[1],v*60)

from xy_rehome import Slip
class LoadStop(Slip):
    recovered=False
    def __init__(self,axis,raw):
        self.axis=axis
        self.raw=raw[-96:]
        super().__init__('복합 경로 연속 부하 이상 '+axis)

def acquire(d,points,v,j,check,cancel):
    d.motion.clear()
    d.at(check(),points[0])
    before=d.query('toolhead')['toolhead']['estimated_print_time']
    cancel()
    if d.sensor_changed:raise ValueError('툴 센서 변경')
    d.gc('\n'.join(point(p,v) for p in points[1:])+'\nG4 P0')
    t=d.query('toolhead')['toolhead']
    offset=t.get('_eventtime',d.now())-t['estimated_print_time']
    end=t['print_time']
    if not 0<end-before<12:raise ValueError('복합 경로 시간 확인 실패')
    raw=[]
    previous={}
    burst=None
    evidence=None
    while d.now()-offset<end-.003:
        cancel()
        if d.sensor_changed:raise ValueError('툴 센서 변경')
        a='XY'[len(raw)%2]
        value,dt=d.read(a)
        stamp=d.now()-offset-dt/2
        raw.append((a,stamp,value,dt))
        if burst:
            if dt>=.025 or (value&(1<<24) or (value&1023)==0) and not value>>31:
                raise LoadStop(burst,raw)
            if evidence is None and a==burst and stamp-trigger_time>=.12:
                raise LoadStop(burst,raw)
            if evidence is None and a==burst:
                from xy_policy import routing
                cleared=routing.cleared
                if cleared(a,raw):evidence=raw[-96:]
            continue
        # A transient flag near a reversal is not a confirmed stall.
        if not value>>31 and value&(1<<24) and (value&1023)==0 and dt<.025:
            last,n=previous.get(a,(-1,0))
            n=n+1 if 0<stamp-last<.08 else 1
            if n>=3:
                if getattr(d,'watch_rebound',False) is not True or end-stamp<.06:raise LoadStop(a,raw)
                burst=a
                trigger_time=stamp
            previous[a]=(stamp,n)
        else:previous.pop(a,None)
        time.sleep(.002)
    d.gc('M400')
    d.at(check(),points[-1])
    if burst:
        exc=LoadStop(burst,evidence or raw)
        exc.recovered=evidence is not None
        raise exc
    # Klipper sends trapq batches asynchronously. Never infer a speed from F.
    for _ in range(15):
        if d.motion and d.motion[-1][0]+d.motion[-1][1]>=end-.001:break
        cancel()
        time.sleep(.025)
        d.query('toolhead')
    moves=[m for m in d.motion if m[0]>=before-.001 and m[0]<end]
    if not moves or abs(moves[-1][0]+moves[-1][1]-end)>.001:
        raise ValueError('복합 경로 모션 기록 부족')
    rows=[]
    for a,t,value,dt in raw:
        matched=classify(moves,t,a)
        valid=bool(matched and 0<=dt<.025 and not value>>31)
        velocity,phase=matched or (0,'excluded')
        rows.append(dict(axis=a,t=t,sg=value&1023,flag=bool(value&(1<<24)),valid=valid,
                         velocity=round(velocity,3),phase=phase,raw=value,**{'pass':j}))
    return rows

def review_batch(batch,guards,notes):
    pending={}
    for r in batch:
        axis=r['axis']
        if r['valid'] and (r['flag'] or not r['sg']):pending[axis,r['t']]=r
        event=guards[axis].feed(r)
        if not event:continue
        r['classification']=event
        if event['label']=='suspected_slip':
            raise Slip('복합 경로 위치 이탈 의심 '+axis)
        if event['label'] in ('likely_transient','transient'):
            origin=pending.get((axis,event['start']))
            if origin and origin['phase'] in ('accel','decel') and not event.get('repeated'):
                origin['load_recovered']=True

PROBE={'짧은 대각선':(350,700),'8자':(200,),'큰 원':(350,)}

class RejectedGroup(Exception):
    """Reject an SGT trial, never return a partial profile."""
    def __init__(self,axes):
        self.axes=axes
        super().__init__('반복 부하 신호: '+','.join(sorted(axes)))

def collect(d,log,selected,check,cancel,go,verify,report,notes=None,*,probe=False,stop_on_repeat=False,on_clear=None):
    from engine import repeated_axes
    routes=plan()
    if probe:
        routes={name:(routes[name][0],feeds) for name,feeds in PROBE.items()}
    d.start_motion()
    result={}
    endpoint=list(CENTER)
    with log.open('x',encoding='utf8') as out:
        for name,(points,speeds) in routes.items():
            if (probe or stop_on_repeat) and repeated_axes(result):break
            result[name]={}
            for i,v in enumerate(speeds):
                if (probe or stop_on_repeat) and repeated_axes(result):break
                for attempt in range(2):
                    rows=[]
                    guards={a:LoadClassifier() for a in 'XY'}
                    for j in range(4):
                        report(name,(4*i+j)/12,j+1,v,attempt)
                        if tuple(endpoint)!=points[0]:
                            go(point(points[0],500),endpoint)
                        d.at(check(),points[0])
                        verify()
                        try:
                            # Keep both diagonal directions at the end of a short queue.
                            chunks=(points[:3],points[2:]) if name=='대각선' else (points,)
                            batch=[]
                            for segment,chunk in enumerate(chunks):
                                cancel()
                                verify()
                                part=acquire(d,chunk,v,j,check,cancel)
                                for r in part:r['segment']=segment
                                batch.extend(part)
                        except ValueError as exc:
                            if isinstance(exc,LoadStop):
                                from engine import save
                                save(log.with_suffix('.incident.json'),dict(
                                    axis=exc.axis,path=name,feed=v,attempt=attempt,
                                    pass_index=j,segment=segment,sgt=selected,
                                    raw=exc.raw,columns=['axis','print_time','drv_status','read_s'],
                                    state='held',confirmed=False,recovered=exc.recovered))
                                if exc.recovered and on_clear:
                                    on_clear(exc.axis,chunk[-1])
                                    raise RejectedGroup({exc.axis}) from exc
                            if isinstance(exc,Slip):raise
                            raise ValueError(f'{name} {v} mm/s {j+1}회차 · {exc}') from exc
                        for row in batch:
                            row.update(attempt=attempt,path=name,feed=v,sgt=selected[row['axis']])
                        try:
                            review_batch(batch,guards,notes)
                        finally:
                            for row in batch:print(json.dumps(row,ensure_ascii=False),file=out)
                            out.flush()
                        rows.extend(batch)
                        endpoint=points[-1]
                    try:
                        result[name][str(v)]=summarize(rows)
                        for axis,group in result[name][str(v)].items():
                            flagged=[r for r in rows if r['valid'] and r['axis']==axis and (r['flag'] or not r['sg'])]
                            group['raw_flag_passes']=group['flag_passes']
                            group['flag_passes']=sorted({r['pass'] for r in flagged if not r.get('load_recovered')})
                            group['recovered']=sum(bool(r.get('load_recovered')) for r in flagged)
                        if notes is not None:
                            for axis,group in result[name][str(v)].items():
                                if group['flags']:
                                    notes.append(f"관찰 · {name} {v} mm/s {axis}축 · 부하 신호 {group['flags']}건 · 순간 회복 {group['recovered']}건")
                        break
                    except InsufficientSamples as exc:
                        d.at(check(),endpoint)
                        # Saturated samples on reversal are not evidence of a collision.
                        if not retry_safe(rows) and any(r['flag'] or r['sg']<=0 or r.get('decision')=='suspect' for r in rows):
                            raise ValueError(f'{name} {v} mm/s 이상 신호 동반 · 재측정 차단') from exc
                        if notes is not None:
                            action='구간 제외' if attempt else '재측정'
                            notes.append(f'{action} · {name} {v} mm/s · {exc}')
                            if attempt:break
                        if attempt:raise InsufficientSamples(f'{name} {v} mm/s {exc}') from exc
                        cancel()
                        verify()
    if stop_on_repeat:
        cancel()
        verify()
    if tuple(endpoint)!=CENTER:
        go(point(CENTER,500),endpoint)
    d.at(check(),list(CENTER))
    if stop_on_repeat and repeated_axes(result):
        cancel()
        verify()
        raise RejectedGroup(repeated_axes(result))
    return result
