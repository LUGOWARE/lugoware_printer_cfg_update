"""Read-only XY evidence recorder. No motor, heater or G-code writes."""
import json
import logging
import math
import queue
import threading
import time

class Recorder:
    def __init__(self,root):
        self.folder=root/'slip_events'
        self.pending=[]
        self.q=queue.Queue(16)
        self.worker=None
        self.saved=self.errors=self.dropped=0
        self.latest=None
        self.last_id=0
        self.low={}

    def low_pair(self,axis,segment,t,sg,floor):
        prev=self.low.pop(axis,None)
        if floor is None or not 0<sg<=floor:return False
        same=bool(prev and prev[0]==segment and .008<=t-prev[1]<=.035)
        self.low[axis]=(segment,t,1+prev[2] if same else 1)
        return self.low[axis][2]==2

    def start(self):
        if self.worker is None:
            self.worker=threading.Thread(target=self._write,name='XY151-audit',daemon=True)
            self.worker.start()

    def _write(self):
        while True:
            item=self.q.get()
            try:
                if item is None:return
                self.folder.mkdir(exist_ok=True)
                target=self.folder/('event-%d.json'%item['id'])
                tmp=target.with_suffix('.tmp')
                tmp.write_text(json.dumps(item,allow_nan=False),encoding='utf8')
                tmp.replace(target)
                self.saved+=1
                for old in sorted(self.folder.glob('event-*.json'))[:-256]:
                    old.unlink()
            except Exception:
                self.errors+=1
                logging.exception('XY151 evidence write failed')
            finally:self.q.task_done()

    def submit(self,event):
        try:self.q.put_nowait(event)
        except queue.Full:self.dropped+=1

    def flush(self,now):
        while self.pending and now-self.pending[0]['time']>=.5:
            self.submit(self.pending.pop(0))

    def observe(self,rows,kind,sgt,profile,context,segment,accel):
        row=rows[-1]
        now=row[1]
        self.flush(now)
        for event in self.pending:
            if len(event['after'])<32:event['after'].append(row)
        if kind:
            before=[]
            for r in reversed(rows):
                if now-r[1]>1 or len(before)>=64:break
                before.append(r)
            self.last_id=max(time.time_ns(),self.last_id+1)
            event=dict(id=self.last_id,kind=kind,axis=row[3],time=now,
                       sgt=dict(sgt),profile=profile,context=dict(context),
                       segment=segment,acceleration=accel,position_loss=None,
                       columns='id time tool axis velocity sg flag reason floor raw',
                       before=before[::-1],after=[])
            self.latest=dict(id=event['id'],axis=row[3],kind=kind,sg=row[5])
            if len(self.pending)>=8:self.submit(self.pending.pop(0))
            self.pending.append(event)
            if kind=='trip':self.flush(float('inf'))

    def status(self):
        return dict(saved=self.saved,errors=self.errors,dropped=self.dropped,
                    pending=len(self.pending)+self.q.qsize(),latest=self.latest)

    def close(self,*args):
        self.flush(float('inf'))
        if self.worker is None:self.start()
        try:self.q.put(None,timeout=.25)
        except queue.Full:return
        self.worker.join(timeout=2.)

def position_loss(reference,measured,tolerance):
    """Use independently measured trigger positions before coordinate reset."""
    if reference is None or measured is None:return None
    if not all(type(x) in (int,float) and math.isfinite(x)
               for x in (reference,measured,tolerance)) or tolerance<=0:
        raise ValueError('invalid position or tolerance')
    return abs(measured-reference)>tolerance

def metrics(windows):
    """One record per independently checked interval, including uneventful runs."""
    results={a:dict(tp=0,fp=0,tn=0,fn=0,unknown=0) for a in 'XY'}
    for w in windows:
        d=w['detected']
        p=w['position_loss'] if 'position_loss' in w else position_loss(
            w.get('reference_mm'),w.get('measured_mm'),w.get('tolerance_mm'))
        if type(d) is not bool or (p is not None and type(p) is not bool):
            raise ValueError('expected boolean detection and boolean/null position_loss')
        s=results[w['axis']]
        key='unknown' if p is None else ('tp' if p else 'fp') if d else ('fn' if p else 'tn')
        s[key]+=1
    for s in results.values():
        positives=s['tp']+s['fn']
        negatives=s['fp']+s['tn']
        s.update(recall=s['tp']/positives if positives else None,
                 false_positive_rate=s['fp']/negatives if negatives else None)
    return results

if __name__=='__main__':
    import sys
    with open(sys.argv[1],encoding='utf8') as f:
        print(json.dumps(metrics(map(json.loads,f)),indent=2))
