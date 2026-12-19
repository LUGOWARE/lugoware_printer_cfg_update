"""Causal check for a single straight sweep. No dependency on saved calibration."""
from statistics import median
from collections import deque
from math import isfinite

class LoadClassifier:
    """Causal advisory evidence. One instance per job and axis, no motion authority.

    reference is a matched calibration median. Otherwise use completed clean
    passes, or the beginning of a constant-speed straight leg. Elapsed times
    describe sampled evidence, never the physical time of loss of position.
    """
    def __init__(self):
        self.history={}
        self.identity=None
        self.window=deque(maxlen=8)
        self.pending=None
        self.last=None
        self.flag_run=0
        self.base=None
        self.clean=[]
        self.tainted=False
        self.bins={}
        self.bin_key=None
        self.rebound=None

    def finish(self):
        self.rebound=None
        pending=self.pending
        self.pending=None
        return dict(pending,label='unresolved') if pending else None

    def feed(self,row,reference=None):
        phase=row.get('phase','cruise')
        t,sg=row['t'],row['sg']
        straight='key' in row
        speed=row.get('velocity',0)
        motion=row['key'] if straight else (row['axis'],row['path'],row['feed'],row.get('segment'),speed>0)
        leg=(motion,row['sgt'],row.get('attempt',0),row['pass'])
        valid=(row['valid'] and isfinite(t) and type(sg) is int and 0<=sg<1023
               and phase in ('accel','cruise','decel') and isfinite(speed))
        gap=self.last is not None and not 0<t-self.last<=.065
        orphan=None
        if not valid or gap or leg!=self.identity:
            orphan=self.finish()
            self.window.clear()
            self.flag_run=0
            self.last=None
            if not valid:return orphan
        if leg!=self.identity:
            if self.identity and len(self.clean)>=8 and not self.tainted:
                self.history.setdefault(self.identity[:-1],{})[self.identity[-1]]=median(self.clean)
            self.identity=leg
            self.clean=[]
            self.tainted=False
            self.base=None
            if straight:
                refs=[v for j,v in self.history.get(leg[:-1],{}).items() if j<leg[-1]]
                if refs:self.base=median(refs)
        self.last=t
        if self.tainted:return None
        if self.window and self.window[-1][2]!=phase:
            self.window.clear()
        if self.base is None and straight and len(self.clean)>=8:
            self.base=median(self.clean)
        ref=reference if reference is not None else self.base
        if not straight:
            # Never train a speed bin from the pass currently being judged.
            bucket=(leg[:-1],phase,int(abs(speed)//50))
            by_pass=self.bins.setdefault(bucket,{})
            if bucket!=self.bin_key:self.window.clear()
            self.bin_key=bucket
            if reference is None:
                earlier=[x for j,values in by_pass.items() if j<leg[-1] for x in values]
                if len(earlier)>=8:ref=median(earlier)
            if sg and not row.get('flag'):
                by_pass.setdefault(leg[-1],deque(maxlen=128)).append(sg)
        if ref is not None and (not isfinite(ref) or not 20<=ref<1023):ref=None
        flag=bool(row.get('flag')) or sg==0
        self.flag_run=self.flag_run+1 if flag else 0
        if straight and not flag:self.clean.append(sg)
        while self.window and t-self.window[0][0]>.180:self.window.popleft()
        self.window.append((t,sg,phase))
        xs=[item[1] for item in self.window]
        lows=sum(x<=.30*ref for x in xs) if ref else sum(x==0 for x in xs)
        event=dict(reference=ref,phase=phase,swing=max(xs)-min(xs),low_count=lows,
                   drop=1-min(xs)/ref if ref else None,elapsed_ms=(t-self.window[0][0])*1000,
                   recovery_ms=None,start=t,flag=flag)
        reason=None
        if self.flag_run>=3:reason='consecutive_flags'
        elif phase=='cruise' and ref:
            if lows>=2 and event['swing']>=.8*ref and event['elapsed_ms']>=40:
                reason='repeated_drop_and_swing'
            elif len(xs)>=3 and max(xs[-3:])<=.45*ref and t-self.window[-3][0]>=.03:
                reason='sustained_drop'
            elif len(xs)==8 and median(xs)<=.60*ref and event['elapsed_ms']>=80:
                reason='median_collapse'
        if reason:
            self.tainted=True
            event['start']=self.window[0][0]
            if reason=='repeated_drop_and_swing':
                event['start']=next(stamp for stamp,v,_ in self.window if v<=.30*ref)
            self.pending=None
            return dict(event,label='suspected_slip',reason=reason)
        rebound=self.rebound
        self.rebound=None
        if self.pending:
            old=self.pending
            dt=(t-old['start'])*1000
            if dt>40:
                orphan=self.finish()
            elif not flag and sg>=max(20,.8*(old['reference'] or 0)):
                self.pending=None
                matched=(old['reference'] and sg<=1.3*old['reference']
                         and phase==old['phase'] and not old.get('repeated')
                         and (straight or old['bucket']==self.bin_key))
                result=dict(old,label='transient' if matched else 'rebound',
                            recovery_ms=dt,next_sg=sg,next_phase=phase)
                if not matched and old['phase'] in ('accel','decel') and not old.get('repeated'):
                    self.rebound=result
                return result
            else:
                if flag:self.pending['repeated']=True
                return dict(old,label='pending')
        if not self.pending and (flag or (ref and sg<=.30*ref)):
            event['bucket']=self.bin_key
            self.pending=event
            return orphan or dict(event,label='pending')
        if (rebound and t-rebound['start']<=.065 and not flag
                and sg>=max(20,.65*rebound['next_sg'],.8*(ref or 0))):
            return dict(rebound,label='likely_transient',confirmed_ms=(t-rebound['start'])*1000)
        return orphan

class StraightReview:
    """Do not release a reversal merely because one reading bounced back."""
    def __init__(self,classifier=None):
        self.classifier=classifier or LoadClassifier()
        self.danger=False
        self.since=None
        self.clean=0
        self.first=True
        self.last=None
        self.floor=20

    def feed(self,row,reference=None):
        hit=self.classifier.feed(row,reference)
        if hit:
            row['classification']=hit
            if hit['label']=='suspected_slip':self.danger=True
        if row.get('decision')=='suspect':self.danger=True
        if not row['valid']:
            if self.since is not None and self.clean<8:self.danger=True
            return 'stop' if self.danger else 'ignored'
        self.first=False
        t=row['t']
        if self.since is not None:
            if (row['flag'] or row['sg']==0 or row.get('decision')=='watch'
                    or not self.floor<=row['sg']<1023 or not 0<t-self.last<=.065
                    or self.clean<3 and t-self.since>.12):
                self.danger=True
            self.clean+=1
        elif row['flag'] or row['sg']==0:
            self.since=t
            self.floor=max(20,.8*((hit or {}).get('reference') or 0))
        self.last=t
        if self.danger:return 'stop'
        if self.since is None:return 'normal'
        return 'pending' if not self.clean else 'observing'

    def recovered(self):
        return self.since is not None and self.clean>=8 and not self.danger

    def exclude(self):
        if self.since is None:return False
        if not self.recovered():raise ValueError('부하 이상 후 정상 표본 부족 · 위치 점검 필요')
        return True

class LegGuard:
    def __init__(self):
        self.history={}
        self.leg=None
        self.values=[]
        self.recent=deque(maxlen=8)
        self.last=None

    def feed(self,row,reference=None):
        key=(row['key'],row['sgt'],row.get('attempt',0))
        leg=(key,row['pass'])
        if self.leg!=leg:
            if self.leg and len(self.values)>=8:
                self.history.setdefault(self.leg[0],{})[self.leg[1]]=median(self.values)
            prior=self.history.get(key,{})
            refs=[v for j,v in prior.items() if j<row['pass']]
            self.base=median(refs) if refs else reference
            self.leg=leg
            self.values=[]
            self.recent.clear()
            self.last=None
        t=row['t']
        sg=row['sg']
        if not row['valid'] or not isfinite(t) or sg is None or not 0<sg<1023:
            self.recent.clear()
            self.last=None
            return
        if self.last is not None and not 0<t-self.last<=.065:
            self.recent.clear()
        self.last=t
        if self.base is None and len(self.values)>=8:
            self.base=median(self.values)
        self.values.append(sg)
        self.recent.append(sg)
        xs=list(self.recent)
        ref=self.base
        reason=None
        if len(xs)>=3 and max(xs[-3:])<=10 and abs(int(key[0].split('/')[-1]))>=350:
            reason='sustained_near_zero'
        elif ref is not None and ref>=20:
            if sum(x<=.30*ref for x in xs)>=2 and max(xs)-min(xs)>=.80*ref:
                reason='repeated_drop_and_swing'
            elif len(xs)>=3 and sum(x<=.45*ref for x in xs[-5:])>=3:
                reason='sustained_drop'
            elif len(xs)==8 and median(xs)<=.60*ref:
                reason='median_collapse'
        if reason:
            return dict(reason=reason,reference=ref,window=xs)


class PrintGuard:
    # Only calibrated straight cruise intervals. Never compare across planner moves.
    def __init__(self):
        self.segment=None
        self.guard=None
        self.hit=False

    def observe(self,segment,key,sgt,stamp,sg,reference):
        if key is None or reference is None:
            self.segment=None
            return
        identity=(segment,key,sgt)
        if self.segment!=identity:
            self.segment=identity
            self.guard=LegGuard()
            self.classifier=LoadClassifier()
            self.hit=False
        if not self.hit:
            row={'key':key,'sgt':sgt,'t':stamp,'sg':sg,'valid':True,'pass':0}
            evidence=self.classifier.feed(row,reference)
            hit=self.guard.feed(row,reference)
            if evidence and evidence['label']=='suspected_slip':
                if not hit:
                    hit=dict(reason=evidence['reason'],reference=reference,
                             window=[x[1] for x in self.classifier.window])
                hit['classification']=evidence
            self.hit=bool(hit)
            return hit
