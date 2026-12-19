"""Normal-load observer for per-tool SGT. No motor commands."""
import hashlib
import json
import math
import os
import statistics as stats
import tempfile
from collections import defaultdict
from pathlib import Path

def calibration_temperatures_ok(status, heaters):
    from xy_unit import AUXILIARY
    if not AUXILIARY:
        if not {'extruder', 'heater_bed'}.issubset(heaters):
            return False
        for name in heaters:
            heater = status.get(name) or {}
            temp = heater.get('temperature')
            limit = 80 if name == 'extruder' else 50
            if (heater.get('target') != 0 or type(temp) not in (int, float)
                    or not 0 <= temp < limit):
                return False
        return True
    # W detachable link is open only while the carriage is empty.
    aux='heater_generic Toolhead'
    if aux not in heaters:return False
    sensor=(status.get('filament_switch_sensor toolhead_sensor') or {}).get('filament_detected')
    link=status.get(aux) or {}
    if (type(sensor)!=bool or link.get('target')!=0 or link.get('power')!=0
            or link.get('reconnect_pending') is not False):return False
    if sensor:
        if link.get('sensor_state')!='connected':return False
    elif link.get('sensor_state')!='disconnected' or link.get('temperature','missing') is not None:
        return False
    if not {'extruder', 'heater_bed'}.issubset(heaters):
        return False
    for name in heaters:
        if name==aux and not sensor:continue
        heater = status.get(name) or {}
        temp = heater.get('temperature')
        limit = 80 if name in ('extruder',aux) else 50
        if (heater.get('target') != 0 or type(temp) not in (int, float)
                or not 0 <= temp < limit):
            return False
    return True

BASE_SPEEDS = (50, 100, 200, 350, 500, 700)
SPEEDS = (50, 65, 78, 90, 100, 110, 135, 160, 200, 350, 500, 700)
def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()

def save(path,obj):
    path=Path(path)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump(obj,f,allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def quarantine(pending,run,reason):
    """Forensic copy only. Never accepted as an active calibration."""
    pending=Path(pending)
    data=json.loads(pending.read_bytes())
    checksum=data.pop('checksum',None)
    if (not run.startswith('run-') or not run[4:].isdigit()
            or checksum!=digest(data) or len(data.get('limits',{}))!=48):
        raise ValueError('미적용 결과 검증 실패')
    out=pending.parent/(run+'.unapplied.json')
    save(out,dict(active=False,reason=str(reason)[:240],candidate=dict(data,checksum=checksum)))
    return out

def thermal_reason(status):
    for key,label,limit in [('heater_generic Toolhead','툴헤드 센서',80),
                            ('extruder','노즐',80),('heater_bed','베드',50)]:
        temp=(status.get(key) or {}).get('temperature')
        if type(temp) in (int,float) and not 0<=temp<limit:
            return f'{label} {temp:.1f}°C · 보정 허용 범위 0 이상 {limit}°C 미만 · 이동 차단'

def load(path,fp):
    obj=json.loads(Path(path).read_text())
    checksum=obj.pop('checksum')
    if digest(obj)!=checksum or obj['schema']!=1 or obj['fingerprint']!=fp:
        raise ValueError('보정 데이터 손상 또는 설정 변경')
    return obj['limits']

def key(tool,axis,v,phase):
    if tool not in ('XY','T1','T2','T3','T4','empty') or axis not in ('X','Y') or phase!='cruise':
        return None
    if not math.isfinite(v) or abs(v) not in SPEEDS:
        return None
    return '%s/%s/%+d'%(tool,axis,v)

class Observer:
    def __init__(self,limits):
        self.limits=limits
        self.prev={}
        self.alerts=0

    def feed(self,k,t,sg,flag=False,valid=True):
        if not k or k not in self.limits or not valid or not math.isfinite(t) or not 0<=sg<=1023:
            self.prev.clear()
            return 'unavailable'
        axis=k.split('/')[1]
        last=self.prev.pop(axis,None)
        if last and t<=last[1]:
            return 'unavailable'
        if sg>self.limits[k]['floor'] and not flag:
            return 'normal'
        self.prev[axis]=(k,t)
        if last and last[0]==k and 0<t-last[1]<=.035:
            self.alerts+=1
            return 'suspect'
        return 'watch'

class InsufficientSamples(ValueError):
    # No new motion or publication. Safe to repeat after position verification.
    pass

def retry_safe(rows):
    # Never turn an electrical warning, discontinuity or sustained load into a retry.
    return all(not r['flag'] and 0<r['sg']<1023 and r.get('decision')!='suspect'
               for r in rows)

def matches_reference(data,reference):
    # Never lower a stored limit. Only downgrade a quality rejection to exclusion.
    if not reference or not retry_safe(data):return False
    base=reference.get(data[0]['key'],{})
    floor=base.get('floor',0)
    center=base.get('median',0)
    if not (0<floor<center<1023 and base.get('train',0)>=24 and base.get('validation',0)>=8):return False
    if any(r.get('decision')!='normal' or not math.isfinite(r['t']) for r in data):return False
    if len({(r['sgt'],r['key'],r['attempt']) for r in data})!=1:return False
    for j in range(4):
        run=[r for r in data if r['pass']==j]
        if len(run)<8 or any(not 0<b['t']-a['t']<=.05 for a,b in zip(run,run[1:])):return False
        values=[r['sg'] for r in run]
        if min(values)<max(20,floor+max(3,.1*center),.75*center,.65*max(values)):return False
        if not .85*center<=stats.median(values)<=1.4*center:return False
    return True

def recurring_bands(data,reference_ok=False):
    # Learn on the first three passes only. This never authorizes a new floor.
    if not retry_safe(data) or any(r.get('decision')=='watch' for r in data):return
    if len({(r['key'],r.get('sgt'),r.get('attempt')) for r in data})!=1:return
    runs=[[r for r in data if r['pass']==i] for i in range(4)]
    if any(len(run)<10 for run in runs):return
    values=sorted({r['sg'] for run in runs[:3] for r in run})
    if len(values)<2:return
    gap,split=max((y-x,x) for x,y in zip(values,values[1:]))
    lo,hi=values[0],values[-1]
    high=split+gap
    if lo<20 or lo<.60*hi or gap<max(6,split-lo+2,hi-high+2):return
    for run in runs:
        modes=[]
        since=None
        for i,r in enumerate(run):
            t,v=r['t'],r['sg']
            if not math.isfinite(t) or (i and not 0<t-run[i-1]['t']<=.05):return
            if lo<=v<=split+1:
                since=t if since is None else since
                if t-since>.075:return
                modes.append(0)
            elif high-1<=v<=hi+1:
                since=None
                modes.append(1)
            else:return
        if min(modes.count(0),modes.count(1))<max(3,.2*len(run)):return
        if sum(a!=b for a,b in zip(modes,modes[1:]))<4:return
        if modes[-3:]==[0,0,0] and (not reference_ok or run is runs[-1]):return
    return f'반복 이중 분포 SG {lo}~{split}, {high}~{hi} · 4회 확인'

def scattered_edge(data,floor):
    # Quality exclusion only. Never accept a failed group into fit().
    if not data or floor<=0 or not retry_safe(data):return False
    if any(r.get('decision') not in ('normal','unavailable')
           or r.get('load_check','normal') not in ('normal','ignored')
           or r['sg']<max(20,floor-2) for r in data):return False
    for j in range(4):
        low=[r['sg']<=floor for r in data if r['pass']==j]
        if sum(low)*4>len(low) or any(a and b for a,b in zip(low,low[1:])):
            return False
    return True

def check_pair(rows,axis,speed,*,screen=False,repeated=False,notes=None,reference=None,defer_quality=False):
    errors={}
    accepted=fit(rows,errors)
    quality=[]
    unsuitable=False
    for sign in (1,-1):
        k=key('XY',axis,sign*speed,'cruise')
        if k in accepted:continue
        label=f'{axis}축 {sign*speed:+d} mm/s '
        reason=errors.get(k,'표본 부족')
        if reason=='표본 부족':
            counts=[sum(r['valid'] and r['key']==k and r['pass']==j for r in rows) for j in range(4)]
            quality.append(label+reason+f' (최소 {min(counts)}/8)')
            continue
        data=[r for r in rows if r['valid'] and r['key']==k]
        if not reason.startswith(('학습 최저','검증 최저','부하 편차로')):
            raise ValueError(label+reason)
        train=[r['sg'] for r in data if r['pass']<3]
        med,_,margin,floor=boundary(train)
        held=[r['sg'] for r in data if r['pass']==3]
        clean=retry_safe(rows)
        if defer_quality and clean:
            # Record the whole failed group; never drop individual low samples
            # and re-fit a more favourable floor. Check both directions.
            hits=sum(r['sg']<=floor for r in data)
            detail=(f'{label}하한 {floor}, 최저 {min(train+held)}, 하한 이하 {hits}/{len(data)}회, '
                    f'중앙값 {med:g} → {stats.median(held):g}')
            if notes is not None:notes.append(detail)
            unsuitable=True
            continue
        matched=clean and matches_reference(data,reference)
        bands=recurring_bands(data,matched) if clean and min(train+held)<=floor else None
        if matched and (bands or (floor-2<=min(train+held)<=floor and min(held)>floor
                                  and abs(stats.median(held)-med)<=margin)):
            previous=reference[k]
            bands=(bands or '학습 하한 근접')+f" · 기존 하한 {previous['floor']}, 최저 {min(train+held)}, {len(data)}개 교차 확인"
        if bands:
            if screen:
                if notes is not None:notes.append(label+bands)
                unsuitable=True
            else:
                quality.append(label+bands)
            continue
        if (floor<=0 and retry_safe(rows) and min(train+held)>=20
                and abs(stats.median(held)-med)<=max(8,.2*med)):
            # No usable positive threshold. Finish checking the other direction
            # so an actual anomaly cannot be masked by rejecting this candidate.
            if screen:unsuitable=True
            else:quality.append(label+reason)
            continue
        if (floor>0 and min(train+held)>floor and retry_safe(rows)
                and stats.median(held)>med+margin):
            if screen and repeated:unsuitable=True
            else:quality.append(label+f'검증 중앙값 {stats.median(held):g} > 상한 {med+margin:g}')
            continue
        near=[r for r in data if r['sg']<=floor]
        if (len(near)>1 and clean and abs(stats.median(held)-med)<=margin
                and scattered_edge(data,floor)):
            detail=f'{label}하한 {floor} 이하 {len(near)}/{len(data)}회 · 최저 {min(train+held)} · 분산 발생'
            if screen:
                unsuitable=True
                if notes is not None:notes.append(detail)
            else:quality.append(detail)
            continue
        # Allow a new independent trial for one isolated near-boundary dip.
        if (floor<=0 or len(near)!=1 or near[0]['sg']<floor-2
                or abs(stats.median(held)-med)>margin):
            raise ValueError(label+reason)
        quality.append(label+reason)
    if defer_quality and unsuitable and retry_safe(rows):
        if notes is not None:notes.extend(quality)
        return False
    if quality:
        if not retry_safe(rows):raise ValueError('이상 신호 동반 · 재측정 차단')
        raise InsufficientSamples(' / '.join(quality))
    return not unsuitable

def boundary(train):
    med=stats.median(train)
    mad=stats.median(abs(x-med) for x in train)
    margin=max(8,6*mad,.2*med)
    return med,mad,margin,int(med-margin)

def fit(rows,issues=None):
    if issues is None:issues={}

    groups=defaultdict(lambda:defaultdict(list))
    for r in rows:
        if r['key'] and r['valid']:
            groups[r['key']][r['pass']].append(r)
    result={}
    for k,g in groups.items():
        if any(r['flag'] or not 0<r['sg']<1023 for run in g.values() for r in run):
            issues[k]='SG 이상 또는 포화'
            continue
        if not all(len(g[i])>=8 for i in range(4)):
            issues[k]='표본 부족'
            continue
        if any(any(a['t']>=b['t'] for a,b in zip(run,run[1:])) for run in g.values()):
            issues[k]='표본 시간 순서 오류'
            continue
        train=[r['sg'] for i in range(3) for r in g[i]]
        med,mad,margin,floor=boundary(train)
        # Integer SG can hit the computed boundary. Allow at most one
        # isolated touch per training pass, never a value below the floor.
        if floor<=0:
            issues[k]=f'부하 편차로 유효 하한 산출 불가 (하한 {floor}, 최저 {min(train)})'
            continue
        if min(train)<floor or any(
                sum(r['sg']==floor for r in g[i])>1 for i in range(3)):
            issues[k]=f'학습 최저 {min(train)}, 하한 {floor} 미달 또는 반복 도달'
            continue
        hold=[r['sg'] for r in g[3]]
        if min(hold)<=floor or abs(stats.median(hold)-med)>margin:
            issues[k]=f'검증 최저 {min(hold)}, 하한 {floor} 또는 중앙값 편차 확인'
            continue
        result[k]=dict(floor=floor,median=med,mad=mad,train=len(train),validation=len(hold))
    return result

def commit(path,fp,rows,required,selected=None,complex_data=None,source_tool=None,precision=None):
    limits=fit(rows)
    if not limits or not set(required)<=limits.keys():
        raise ValueError('검증 표본 부족 또는 이상 신호. 기존 보정 유지')
    obj=dict(schema=1,fingerprint=fp,limits=limits)
    if precision is not None:obj['precision']=precision
    if complex_data is not None:
        obj.update(complex_observations=complex_data)
    if selected is not None: obj.update(sgt=selected,policy=1)
    if source_tool is not None:
        expected={'XY/%s/%+d'%(a,s*v) for a in 'XY' for v in SPEEDS for s in (-1,1)}
        if (source_tool not in ('T1','T2','T3','T4') or set(limits)!=expected
            or not selected or any(type(selected.get(a)) is not int or selected[a] not in CANDIDATES for a in 'XY')
            or not complex_data or len(complex_data)!=8):
            raise ValueError('공통 보정 데이터 불완전')
        obj.update(speed_grid=SPEEDS,policy=2,scope='T1-T4',source_tool=source_tool)
    save(path,dict(obj,checksum=digest(obj)))
    return load(path,fp)

# Scores compare normal-load repeatability, not measured detection sensitivity.
CANDIDATES=(2,3,4,5,6,7)
FINAL_SWEEP=max(CANDIDATES)+1
# Heuristic tolerances in score points and normalized component units.
NEAR_SCORE=2.0
COMPONENT_GAP=.03
def screening_grid(model):
    # The device adapter owns the geometry, sensor and travel checks.
    if model in ('M','L'):return (50,100,350,700)
    if model=='W':return (50,100,500,700)
    raise ValueError('지원하지 않는 보정 모델')

# TMC5160 SpreadCycle: smaller signed SGT means higher sensitivity.
# Test the normal-load margin, not collision labels. Two raw counts are
# a conservative buffer against rounding near the integer floor.
MIN_CLEARANCE=2

def sensitive_rank(rows,axis,sgt,speeds=SPEEDS):
    item=rank_axis(rows,axis,sgt,speeds)
    if item['score'] is None:return item
    groups=defaultdict(list)
    for r in rows:
        if r['key'] in item['limits'] and r['valid']:
            groups[r['key']].append(r)
    gap=1024
    for k in item['limits']:
        group=groups[k]
        if any(r.get('decision') in ('watch','suspect') or r.get('load_check','normal')!='normal'
               or not math.isfinite(r['t']) or r['pass'] not in range(4) for r in group):
            return dict(score=None,reason=k+' 경고 또는 표본 이상')
        for j in range(4):
            train=[r['sg'] for r in group if r['pass']!=j]
            held=[r['sg'] for r in group if r['pass']==j]
            median,_,margin,floor=boundary(train)
            if floor<=0 or stats.median(held)<median-margin:
                return dict(score=None,reason=k+' 교차 검증 기준 불안정')
            gap=min(gap,min(held)-floor)
            if gap<MIN_CLEARANCE:
                return dict(score=None,reason=f'{k} 교차 검증 하한 여유 {gap}')
    item.update(min_clearance=gap,folds=len(groups)*4)
    return item

def choose_sensitive(scores):
    selected={}
    for a in 'XY':
        required={key('XY',a,sign*v,'cruise') for v in SPEEDS for sign in (-1,1)}
        group=scores[a]
        eligible=[i for i in CANDIDATES if group[i]['score'] is not None
                  and group[i].get('min_clearance',0)>=MIN_CLEARANCE
                  and group[i].get('folds')==4*len(required)
                  and set(group[i].get('limits',{}))==required]
        if not eligible:raise InsufficientSamples(a+'축 정상 부하 검증 통과 후보 없음')
        selected[a]=min(eligible)
        for i in eligible:
            group[i]['selected']=i==selected[a]
            if i==selected[a]:group[i]['selection']='lowest_verified_sgt'
    return selected

def repeated_axes(complex_data):
    return {a for feeds in complex_data.values() for axes in feeds.values()
            for a,item in axes.items() if len(set(item.get('flag_passes',())))>=2}

def independent_clearance(scores,selected,rows,*,axes='XY'):
    for a in axes:
        item=sensitive_rank(rows,a,selected[a])
        if item['score'] is None:
            raise InsufficientSamples(a+'축 독립 검증 미달 · '+item['reason'])
        limits=scores[a][selected[a]]['limits']
        for r in rows:
            if r['valid'] and r['key'] in limits and r['sg']<=limits[r['key']]['floor']:
                raise InsufficientSamples(r['key']+' 독립 측정에서 후보 하한 도달')
        scores[a][selected[a]]['independent_clearance']=item['min_clearance']

def shortlist(pre):
    # Never eliminate a passing lower SGT by comparing aggregate scores.
    return {a:[i for i in CANDIDATES if pre[a][i]['score'] is not None] for a in 'XY'}

def complete_candidates(pre,cache,grid,collect,notes):
    full={a:{} for a in 'XY'}
    for a in 'XY':
        for i,s in pre[a].items():
            full[a][i]=dict(score=None,reason=s.get('reason','낮은 SGT 우선 검증'),screen_score=s['score'],
                            pending=s['score'] is not None)
    _supplement(full,cache,grid,collect,notes,'XY',1)
    return full

def _supplement(full,cache,grid,collect,notes,axes,count):
    missing=tuple(v for v in SPEEDS if v not in grid)
    attempt=0
    while True:
        picks={}
        for a in axes:
            if sum(r['score'] is not None for r in full[a].values())>=count:continue
            for i in CANDIDATES:
                if full[a][i].get('pending'):
                    picks[a]=i
                    break
        if not picks:break
        attempt+=1
        extra,excluded=collect(picks,missing,attempt)
        for a,i in picks.items():
            full[a][i].pop('pending')
            if a in excluded:
                full[a][i]['reason']='추가 측정 미달'
                continue
            combined=[r for r in cache[i]+extra if r['key'].split('/')[1]==a]
            item=sensitive_rank(combined,a,i)
            item['screen_score']=full[a][i]['screen_score']
            full[a][i]=item
            if item['score'] is None:notes.append(f'후보 제외 · {a}축 +{i} · '+item['reason'])

def next_sensitive(scores,cache,grid,collect,notes,failed):
    for a in failed:
        current,=[item for item in scores[a].values() if item.get('selected')]
        current.pop('selection',None)
        current.update(score=None,selected=False,reason='후속 검증 미달')
    _supplement(scores,cache,grid,collect,notes,sorted(failed),1)
    return choose_sensitive(scores)

def rank_axis(rows,axis,sgt,speeds=SPEEDS):
    samples=defaultdict(list)
    for r in rows:
        if r['key'].split('/')[1]!=axis:continue
        if r['sgt']!=sgt:raise ValueError('혼합 SGT 기록')
        if r['valid']:samples[r['key']].append(r)
    limits=fit([r for group in samples.values() for r in group])
    stability,headroom,high,symmetry,repeat=[],[],[],[],[]
    for v in speeds:
        medians=[]
        for sign in (-1,1):
            k=key('XY',axis,v*sign,'cruise')
            if k not in limits:return dict(score=None,reason=k+' 검증 불가')
            d=limits[k]
            m=d['median']
            medians.append(m)
            values=[r['sg'] for r in samples[k]]
            if v==50 and min(values)<20:return dict(score=None,reason=k+' 저속 여유 부족')
            stable=max(0,1-6*d['mad']/m)
            # Penalize proximity to the floor without rewarding arbitrarily large SG.
            room=min(1,(min(values)-d['floor'])/max(4,.15*m))
            passes=[stats.median(r['sg'] for r in samples[k] if r['pass']==j) for j in range(4)]
            stability.append(stable)
            headroom.append(room)
            repeat.append(max(0,1-(max(passes)-min(passes))/max(8,.2*m)))
            if v>=350:high.append((stable+room)/2)
        symmetry.append(min(medians)/max(medians))
    parts=[stats.mean(x) for x in (stability,headroom,high,symmetry,repeat)]
    score=sum(w*q for w,q in zip((30,25,20,15,10),parts))
    return dict(score=round(score,3),parts=parts,limits=limits)

def choose(scores):
    selected={}
    for a in 'XY':
        valid=[i for i in CANDIDATES if scores[a][i]['score'] is not None]
        if not valid:raise InsufficientSamples(a+'축 감도 후보 부족')
        axis=scores[a]
        leader=max(valid,key=lambda i:axis[i]['score'])
        best=axis[leader]
        # Compare to the leader directly, never chain a series of small losses.
        eligible=[i for i in valid if best['score']-axis[i]['score']<=NEAR_SCORE
                  and all(axis[i]['parts'][j]+COMPONENT_GAP>=best['parts'][j]
                          for j in (1,2,4))]
        selected[a]=min(eligible)
        for i in valid:
            axis[i]['selected']=i==selected[a]
            axis[i]['score_gap']=round(best['score']-axis[i]['score'],3)
            if i==selected[a]:
                axis[i]['selection']='top' if i==leader else 'near_lower_sgt'
    return selected

def cross_validate(scores,selected,rows,*,defer_quality=False,axes='XY'):
    defer=defer_quality and retry_safe(rows)
    final=fit(rows)
    quality=[]
    for a in axes:
        for k,base in scores[a][selected[a]]['limits'].items():
            m=base['median']
            if k not in final:
                quality.append(k+' 독립 검증 표본 미달')
            else:
                observed=final[k]['median']
                margin=max(8,.2*m,6*base['mad'])
                if observed<m-margin:
                    if not defer:raise ValueError(k+' 독립 측정 중앙값 하락 확인 필요')
                    quality.append(f'{k} 독립 측정 중앙값 {observed:g} < 하한 {m-margin:g}')
                if observed>m+margin:
                    quality.append(f'{k} 독립 측정 중앙값 편차 초과 ({observed:g} > {m+margin:g})')
            held=[r for r in rows if r['key']==k and r['valid'] and r['pass']==3]
            dips=[r['sg'] for r in held if r['sg']<=base['floor']]
            if dips:
                reason=f"{k} 독립 검증 최저 {min(dips)}, 하한 {base['floor']} 도달 {len(dips)}회"
                if not defer and (not retry_safe(held) or min(dips)<base['floor']-2
                        or (len(dips)>1 and not scattered_edge(held,base['floor']))):
                    raise ValueError(reason)
                quality.append(reason)
    if quality:raise InsufficientSamples(' / '.join(quality))
    return {a:{str(i):{k:v for k,v in d.items() if k!='limits'} for i,d in group.items()}
            for a,group in scores.items()}
