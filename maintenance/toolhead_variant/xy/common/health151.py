"""Read-only comparisons. Scores describe SG repeatability, not torque or sound."""
import json
from collections import defaultdict
from statistics import median
from engine import digest,save,SPEEDS

def describe(rows,limits,complex_data):
    alerts=[]
    bins=defaultdict(lambda:defaultdict(list))
    for r in rows:
        if r['valid'] and r.get('mm') is not None:
            bins[r['key'],int(r['mm']//20)*20][r['pass']].append(r['sg'])
    positions={}
    for (k,x),passes in bins.items():
        if len(passes)!=4:continue
        m=limits[k]['median']
        values=[median(passes[j]) for j in range(4)]
        low=sum(m-y>=max(6,.12*m,3*limits[k]['mad']) for y in values)
        positions[f'{k}/{x}']=dict(sg=median(values),low=low)
        if low>=3:alerts.append(f'{k[3:]} mm/s · 추정 {x}~{x+20} mm 부하 증가 {low}/4회')
    metrics={}
    for a in 'XY':
        for v in SPEEDS:
            pair=[limits[f'XY/{a}/{sign}{v}'] for sign in '+-']
            hi,lo=sorted([q['median'] for q in pair],reverse=True)
            spread=max(q['mad']/q['median'] for q in pair)
            gap=(hi-lo)/hi
            metrics[f'{a}/{v}']=[round(spread,5),round(gap,5)]
            if gap>=.2 and hi-lo>=10:alerts.append(f'{a}축 {v} mm/s · 양방향 SG 차이 {gap:.0%}')
            if spread>=.10:alerts.append(f'{a}축 {v} mm/s · 상대 중앙절대편차 {spread:.0%}')
    paths={}
    for name,feeds in complex_data.items():
        for speed,axes in feeds.items():
            for axis,g in axes.items():
                drift=[abs(b['holdout_median']-b['median'])/b['median'] for b in g['bins'].values()
                       if b['train']>=9 and b['validation']>=3 and b['median']>0]
                if drift:
                    paths[f'{name}/{speed}/{axis}']=round(max(drift),4)
                    if max(drift)>=.25:
                        alerts.append(f'{name} {speed} mm/s {axis}축 · 구간 SG 변화 {max(drift):.0%}')
    return dict(positions=positions,metrics=metrics,paths=paths,alerts=alerts)

def variant(config,axis):
    cfg={k:dict(v) for k,v in config.items()}
    driver=cfg['tmc5160 stepper_'+axis.lower()]
    amps=float(driver.pop('run_current'))
    config_chop=driver.pop('_chop')
    for k in list(driver):
        if k.lower() in ('driver_tbl','driver_toff','driver_hend','driver_hstrt','driver_tpfd'):
            del driver[k]
    return dict(group=digest(cfg),amps=amps,chop=config_chop)

def compare(entries,axis):
    # Require two complete clean runs per setting and matching machine, load and SGT.
    now=entries[-1]
    base=now['settings'][axis]
    scores=defaultdict(list)
    for e in entries:
        s=e['settings'][axis]
        if (e['tool'],e['sgt'],s['group'])!=(now['tool'],now['sgt'],base['group']):continue
        key=(s['amps'],s['chop'])
        vals=[e['metrics'][f'{axis}/{v}'] for v in SPEEDS]
        scores[key].append(max(m+.5*g for m,g in vals) if e['clean'] else None)
    valid={k:[min(v[-2:]),max(v[-2:])] for k,v in scores.items() if len(v)>=2 and None not in v[-2:]}
    a,c=base['amps'],base['chop']
    approved=(0x14608153,0x14410153)
    if c not in approved:return {}
    out={}
    if (a,c) not in valid:return out
    best,_=valid[a,c]
    for (amps,chop),(_,score) in sorted(valid.items()):
        if 0<amps<a and chop==c and score<=best+.005:
            out.setdefault('current',amps)
        if amps==a and chop in approved and chop!=c and score+.01<best:
            if 'chop' not in out or score<valid[a,out['chop']][1]:out['chop']=chop
    return out

def report(root,config,tool,sgt,rows,limits,complex_data,clean):
    data=describe(rows,limits,complex_data)
    lines=[f"부하 진단 · 추정 위치 {len(data['positions'])}구간 · 속도·방향 {len(data['metrics'])}쌍 · 복합 경로 {len(data['paths'])}개 축별 비교"]
    lines+=data['alerts'] or ['비교 가능한 구간에서 추가 이상 징후 없음']
    data.update(tool=tool,sgt=sgt)
    save(root/'health_latest.json',data)
    if not config:return lines+['설정 비교 자료 없음']
    path=root/'health_trials.json'
    history=json.loads(path.read_text()) if path.exists() else []
    history.append(dict(tool=tool,sgt=sgt,metrics=data['metrics'],settings={a:variant(config,a) for a in 'XY'},
                        clean=clean and not data['alerts'] and bool(data['positions']) and bool(data['paths'])))
    history=history[-64:]
    for a in 'XY':
        candidate=compare(history,a)
        parts=[]
        if 'current' in candidate:parts.append(f"전류 {candidate['current']:g} A")
        if 'chop' in candidate:
            c=candidate['chop']
            parts.append(f"초퍼 TBL {(c>>15)&3}, TOFF {c&15}, HEND {(c>>7)&15}, HSTRT {(c>>4)&7}, TPFD {(c>>20)&15}")
        lines.append(a+'축 · '+('별도 시험 후보 (미적용) · '+' / '.join(parts) if parts else '전류·초퍼 변경 근거 부족 · 유지'))
    save(path,history)
    return lines
