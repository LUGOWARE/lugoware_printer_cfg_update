"""FLEX4 .151 non-extruding calibration paths and timing estimates."""
import math
from statistics import median
from engine import InsufficientSamples,boundary,FINAL_SWEEP
from collections import defaultdict

NAMES=('대각선','지그재그','짧은 대각선','사각형','큰 원','중간 원','작은 원','8자')
HOME='홈 확인'
DOCK='툴 장착'
LINE='직선'
VERIFY='결과 검증'
PARK='파킹'
SAVE='저장'
from xy_unit import MODEL
ACCEL=16000
def center_for(model):
    if model in ('M','L'):return (110.,115.)
    if model=='W':return (165.,115.)
    raise ValueError('지원하지 않는 XY 모델')
CENTER=center_for(MODEL)
SCALE_X=330/230
def span_for(axis,v):
    return round(min(180,max(50,v))*(SCALE_X if axis=='X' else 1))


def ring(x,r,side=1):
    n=4*math.ceil(math.pi*r/4)
    return [(x+side*r*math.cos(i*math.tau/n),CENTER[1]+r*math.sin(i*math.tau/n)) for i in range(n)]

def geometry():
    cx,cy=CENTER
    # Two crossing diagonals and a connecting edge, returning to the start.
    yield [(cx+dx*SCALE_X,cy+dy) for dx,dy in [(70,70),(-70,70),(70,-70),(-70,-70),(70,70)]]
    yield [(cx+(-10+20*(i%2))*SCALE_X,cy-50+5*i) for i in range(21)]
    short=[CENTER]
    for side in (1,-1):
        for mm in (5,10,20)*2:
            d=mm/math.sqrt(2)
            short.extend([(cx+d,cy+side*d),CENTER])
    yield [(x-10/math.sqrt(2), y) for x,y in short]
    yield [(cx+x,cy+y) for x,y in ((-50,-50),(50,-50),(50,50),(-50,50),(-50,-50))]
    for r,n in ((80,1),(40,1),(10,4)):
        pts=ring(cx,r)
        yield pts*n+[pts[0]]
    yield ring(cx-35,35)+ring(cx+35,35,-1)+[CENTER]

def plan():
    result={}
    for name,points in zip(NAMES,geometry()):
        points=[(round(x,4),round(y,4)) for x,y in points]
        if not all(35<=x<=295 and 25<=y<=205 for x,y in points):
            raise ValueError('복합 경로 범위 오류')
        if any(math.dist(a,b)<.1 for a,b in zip(points,points[1:])):
            raise ValueError('복합 경로 길이 오류')
        result[name]=(points,(200,350,400 if name=='작은 원' else 700))
    return result

def seconds(points,v):
    # Estimate with stops at sharp corners. Smooth arcs have a junction limit.
    length=sum(math.dist(a,b) for a,b in zip(points,points[1:]))
    if len(points)>30:
        return length/v+v/ACCEL
    def segment(d):
        peak=min(v,math.sqrt(ACCEL*d))
        return d/peak+peak/ACCEL
    return sum(segment(math.dist(a,b)) for a,b in zip(points,points[1:]))

def weights(borrowed):
    w={HOME:22}
    if borrowed:w[DOCK]=17
    w[LINE]=1040
    for name,(points,speeds) in plan().items():
        # Queue lead, M400, register checks, trapq drain and repositioning.
        w[name]=1+4*sum(seconds(points,v)+.85+(.7 if points[0]!=points[-1] else 0) for v in speeds)
    w[VERIFY]=3
    if borrowed:w[PARK]=9
    w[SAVE]=1
    return w

class Workflow:
    def __init__(self,borrowed):
        self.w=weights(borrowed)
        self.total=1800  # Estimate only. Elapsed time never stops a calibration.
        self.weight_total=sum(self.w.values())
        self.progress=0
    def fields(self,name=HOME,part=0,repeat=0):
        names=list(self.w)
        i=names.index(name)
        completed=sum(self.w[n] for n in names[:i])+self.w[name]*part
        self.progress=max(self.progress,min(99,int(100*completed/self.weight_total)))
        return dict(workflow=names,step=i+1,stage=name,pass_index=repeat,
                    progress=self.progress,estimated_seconds=self.total,
                    eta_seconds=max(1,math.ceil(self.total*(1-completed/self.weight_total))))

def classify(moves,t,axis):
    for start,duration,v,acc,pos,unit in moves:
        if start<=t<start+duration:
            speed=(v+acc*(t-start))*unit['XY'.index(axis)]
            if not math.isfinite(speed) or abs(speed)>701 or unit[2]:return None
            if abs(speed)<20:return None
            phase='cruise' if not acc else ('accel' if acc>0 else 'decel')
            return speed,phase
    return None

def summarize(rows):
    # Only observation data. Sparse phase bins never become shutdown criteria.
    groups=defaultdict(list)
    result={}
    for row in rows:
        if row['valid']:groups[row['axis']].append(row)
    for a in 'XY':
        data=groups[a]
        counts=[sum(r['pass']==j for r in data) for j in range(4)]
        if min(counts)<3:raise InsufficientSamples(f'{a}축 유효 표본 부족 (최소 {min(counts)}/3)')
        bins=defaultdict(list)
        for r in data:
            speed=r['velocity']
            bucket=next(k for k in (50,100,200,350,500,701) if abs(speed)<=k)
            bins['%s/%+d'%(r['phase'],bucket if speed>0 else -bucket)].append(r)
        summary={}
        for k,items in bins.items():
            train=[r['sg'] for r in items if r['pass']<3]
            held=[r['sg'] for r in items if r['pass']==3]
            summary[k]=dict(train=len(train),validation=len(held),median=median(train) if train else None,
                            holdout_median=median(held) if held else None)
            # Advisory envelope only. Keep each path/feed independent until validation.
            if (all(sum(r['pass']==j for r in items)>=3 for j in range(4))
                    and all(not r['flag'] and 0<r['sg']<1023 for r in items)):
                center,_,margin,floor=boundary(train)
                if (0<floor<min(train+held) and abs(median(held)-center)<=margin):
                    summary[k]['advisory_floor']=floor
        train=[r['sg'] for r in data if r['pass']<3]
        held=[r['sg'] for r in data if r['pass']==3]
        ref=median(train)
        margin=max(12,.35*ref,6*median(abs(v-ref) for v in train))
        if not 0<ref<1023 or not 0<median(held)<1023 or abs(median(held)-ref)>margin:
            if 0<ref<median(held)<1023:
                raise InsufficientSamples(f'{a}축 검증 중앙값 {median(held):g} > 상한 {ref+margin:g}')
            if 0<ref<1023 and 0<median(held)<1023:
                raise InsufficientSamples(f'{a}축 검증 중앙값 {median(held):g} < 하한 {ref-margin:g}')
            raise ValueError('복합 경로 반복 검증 불일치 '+a)
        result[a]=dict(counts=counts,bins=summary,flags=sum(r['flag'] for r in data),
                       flag_passes=sorted({r['pass'] for r in data if r['flag']}),
                       peak=max(abs(r['velocity']) for r in data))
    return result
