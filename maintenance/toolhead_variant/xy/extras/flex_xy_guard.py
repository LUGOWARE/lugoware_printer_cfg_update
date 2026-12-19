"""FLEX4 .151 shared XY load monitor. No movement or automatic resume from a trip."""
import json,hashlib,os,logging,math
from pathlib import Path
if __package__:
    from .flex_pause17 import schedule
    from .flex_slip_verify import Recorder
    from .flex_load_protection import PrintGuard
else:
    from flex_pause17 import schedule
    from flex_slip_verify import Recorder
    from load_protection import PrintGuard

ROOT=Path.home()/'flex_xy151'
PROFILE=ROOT/'xy_motor_calibration.json'
TOOLS=('T1','T2','T3','T4')
NAMES=['printer','stepper_x','stepper_y','tmc5160 stepper_x','tmc5160 stepper_y']
SPEEDS=(50,100,200,350,500,700)
DENSE=(50,65,78,90,100,110,135,160,200,350,500,700)

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()

def validate(obj,settings):
    data=dict(obj)
    if data.pop('checksum')!=digest(data) or data['schema']!=1 or type(data.get('policy')) is not int or data['policy'] not in (1,2):
        raise ValueError('unverified profile')
    shared=data['policy']==2
    prefix='XY' if shared else 'T1'
    if shared and (data.get('scope')!='T1-T4' or data.get('source_tool') not in TOOLS
                   or len(data['complex_observations'])!=8):
        raise ValueError('shared profile metadata')
    grid=tuple(data.get('speed_grid',SPEEDS))
    if grid!=SPEEDS and not (shared and grid==DENSE):
        raise ValueError('unexpected speed grid')
    if len(data['limits'])!=4*len(grid) or data['fingerprint']!=digest(
            ['XY_SHARED' if shared else 'T1',2,{n:settings[n] for n in NAMES}]):
        raise ValueError('XY configuration mismatch')
    for a in 'XY':
        if type(data['sgt'][a]) is not int or data['sgt'][a] not in (1,2,3,4,5,6,7): raise ValueError('sgt')
        for v in grid:
            for sign in (-1,1):
                d=data['limits']['%s/%s/%+d'%(prefix,a,v*sign)]
                if not (0<d['floor']<d['median']<1023 and d['validation']>=8 and d['train']>=24):
                    raise ValueError('invalid threshold')
    return data

def tool_name(s):
    slot=s['slot']
    if (s['attached'] is True and type(slot) is int and 0<=slot<len(TOOLS)
            and s['changing'] in (0,False)):
        return TOOLS[slot]

def eligible(s,shared=False):
    active=tool_name(s)
    return (active is not None and (shared or active=='T1')
            and s['homed']=='xyz' and s['printing'] and not s['paused'])

def envelopes(profile):
    # The live monitor does not know the path name. Use the lowest matching
    # validated envelope across patterns, never an emergency-stop threshold.
    out={}
    for feeds in profile.get('complex_observations',{}).values():
        if not isinstance(feeds,dict):continue
        for axes in feeds.values():
            if not isinstance(axes,dict):continue
            for a,stats in axes.items():
                for k,b in stats.get('bins',{}).items():
                    f=b.get('advisory_floor')
                    if (type(f) is int and 0<f<1023 and b['train']>=9 and b['validation']>=3
                            and f<min(b['median'],b['holdout_median'])):
                        out[a,k]=min(out.get((a,k),1023),f)
    return out

def estimate(profile,a,v):
    grid=profile.get('speed_grid',SPEEDS)
    prefix='XY' if profile['policy']==2 else 'T1'
    for lo,hi in zip(grid,grid[1:]):
        if lo<=abs(v)<=hi:
            def threshold(x):
                return profile['limits']['%s/%s/%+d'%(prefix,a,x if v>0 else -x)]['floor']
            return math.floor(threshold(lo)+(threshold(hi)-threshold(lo))*(abs(v)-lo)/(hi-lo))

def complex_key(a,v,accel):
    phase='cruise' if not accel else ('accel' if accel>0 else 'decel')
    upper=next(x for x in (50,100,200,350,500,701) if abs(v)<=x)
    return a,'%s/%+d'%(phase,upper if v>0 else -upper)

def z_advice(profile,envelope,m,a,v,elapsed,dt,raw,mixed):
    # FLEX4: reuse the existing XY read. Never provide a shutdown floor.
    if (raw & 0x9e004000 or not raw & 0x1f0000 or raw&1023==1023
            or elapsed<0 or elapsed+dt>=m.move_t or abs(m.z_r)>.02):
        return None
    start=m.start_v+m.accel*elapsed
    end=start+m.accel*dt
    if max(abs(start),abs(end))*abs(m.z_r)>2.:return None
    if mixed or m.accel:
        end_v=end*(m.x_r if a=='X' else m.y_r)
        if not 20<=abs(end_v)<=700.01:return None
        k=complex_key(a,v,m.accel)
        if complex_key(a,end_v,m.accel)!=k:return None
        return envelope.get(k)
    if elapsed<=.018 or elapsed+dt>=m.move_t-.015:return None
    return estimate(profile,a,v)


class Suspicion:
    # An event signals a load anomaly, never proof of lost position.
    def __init__(self):
        self.history={}
        self.reported={}

    def reset(self):
        self.history.clear()
        self.reported.clear()

    def feed(self,a,t,v,raw,limit,kind):
        if (kind not in ('exact','speed','mixed','ramp','edge') or
                raw & 0x9e004000 or not raw & 0x1f0000 or not 20<=abs(v)<=700.01):
            self.history.pop(a,None)
            return
        sg=raw&1023
        hard=bool(raw & (1<<24)) and sg==0
        low=limit is not None and sg<=limit
        if not (low or hard):
            self.history.pop(a,None)
            return
        seq=self.history.get(a,[])
        if seq and (not .008<=t-seq[-1][0]<=.065 or (v>0)!=(seq[-1][1]>0)
                    or kind!=seq[-1][2] or abs(v-seq[-1][1])>max(12,.2*abs(v))):
            seq=[]
        seq=(seq+[(t,v,kind,hard,sg)])[-3:]
        self.history[a]=seq
        if t-self.reported.get(a,-10)<.5:return
        reason=None
        if len(seq)>=2 and all(x[3] for x in seq[-2:]):
            reason='repeated_flag'
        elif len(seq)==3 and limit is not None and min(x[4] for x in seq)<=.6*limit:
            reason='persistent_low'
        if reason:
            self.reported[a]=t
            return dict(axis=a,reason=reason,kind=kind,velocity=round(v,2),
                        sg_history=[x[4] for x in seq],floor=limit,time=round(t,4))

class Evidence:
    def __init__(self):
        self.prev={}
    def feed(self,a,segment,t,raw,floor):
        old=self.prev.pop(a,None)
        if floor is None or raw & 0x9e004000 or not raw & 0x1f0000:
            return 'excluded'
        sg=raw&1023
        if sg>floor: return 'normal'
        if not (sg==0 and raw&(1<<24)):return 'warning'
        count=1
        if old and old[0]==segment and .008<=t-old[1]<=.065:
            count=old[2]+1
        self.prev[a]=(segment,t,count)
        return 'trip' if count>=3 else 'warning'

"""Advisory evidence only. No motion, trip, or position authority."""
import math
class Margin:
    def __init__(self):
        self.key=None
        self.rows=[]
        self.reported=False

    def observe(self,key,t,sg,flag,ref):
        rows=self.rows
        if (key is None or key!=self.key or (rows and not .008<=t-rows[-1][0]<=.065)):
            rows.clear()
            self.reported=False
        self.key=key
        if key is None or not math.isfinite(t) or type(sg)!=int or not 0<=sg<1023:
            rows.clear()
            return
        if self.reported:return
        rows.append((t,sg,flag))
        while t-rows[0][0]>.18 or len(rows)>8:rows.pop(0)
        if len(rows)<2:return
        kind=None
        if len(rows)>=3 and all(v==0 and f for _,v,f in rows[-3:]):
            kind='contact'
        elif ref is not None and 20<=ref<1023:
            vs=[r[1] for r in rows]
            if len(rows)>=3 and t-rows[-3][0]>=.03 and max(vs[-3:])<=.45*ref:
                kind='persistent'
            elif (sg<=.30*ref and t-rows[0][0]>=.04 and min(vs[:-1])<=.30*ref
                  and max(vs)-min(vs)>=.80*ref):
                kind='swing'
            elif (vs[-2]<=.30*ref and .80*ref<=sg<=1.30*ref and not flag
                  and t-rows[-2][0]<=.04 and (len(vs)==2 or vs[-3]>.30*ref)):
                kind='recovered'
        if not kind:return
        self.reported=kind!='recovered'
        return dict(kind=kind,reference=ref,sg=sg,flag=flag,window=[v for _,v,_ in rows],
                    duration_ms=round(1000*(t-rows[0][0]),1))

class Guard:
    def __init__(self,config):
        self.p=config.get_printer()
        self.r=self.p.get_reactor()
        self.p.load_object(config,'motion_report')
        self.p.register_event_handler('klippy:ready',self.ready)
        self.p.lookup_object('gcode').register_command('XY_GUARD_STATUS',self.report)
        self.profile=None
        self.version=None
        self.last_check=0.
        self.evidence=Evidence()
        self.suspect=Suspicion()
        self.print_guard=PrintGuard()
        self.margin=Margin()
        self.dock_prev=None
        self.dock_reported=-10.
        self.trends={}
        self.trend_dirty=False
        self.trend_id=None
        self.secondary=False
        self.envelope={}
        from collections import deque
        self.recent=deque(maxlen=4096)
        self.audit=Recorder(ROOT)
        self.p.register_event_handler('klippy:disconnect',self.audit.close)
        self.p.lookup_object('gcode').register_command('XY_SLIP_REPORT',self.slip_report)
        self.info=dict(state='starting',suspicions=0,last_suspicion=None,samples=0,compared=0,warnings=0,excluded=0,trips=0,
                       dock_events=0,last_dock=None,trend_events=0,last_trend=None,trend_groups=0,
                       z_samples=0,z_compared=0,z_low=0,z_flags=0,z_zeros=0,advisory=0,advisory_low=0,reasons={},toolchange_samples=0,profile='none',last='none')
        self.p.lookup_object('gcode').register_command('XY_GUARD_RECENT',self.recent_report)
    def slip_report(self,gcmd):
        gcmd.respond_info(json.dumps(self.audit.status(),sort_keys=True))
    def recent_report(self,gcmd):
        # On-demand bounded export only. No file I/O or extra SPI in poll().
        n=gcmd.get_int('COUNT',10,minval=1,maxval=50)
        before=gcmd.get_int('BEFORE',self.info['samples']+1,minval=1)
        rows=[]
        for row in reversed(self.recent):
            if row[0]<before:
                rows.append(row)
                if len(rows)==n:break
        gcmd.respond_info(json.dumps(dict(columns='id time tool axis velocity sg flag reason floor raw',
                                           rows=rows[::-1])))
    def ready(self):
        self.audit.start()
        if self.p.lookup_object('lugo_motor_monitor', None) is None:
            from .lugo_motor_monitor import MotorMonitor
            self.monitor = MotorMonitor(self.p, Path.home()/'printer_data/logs')
            self.monitor.start()
        self.drivers={a:self.p.lookup_object('tmc5160 stepper_'+a.lower()) for a in 'XY'}
        self.trap=self.p.lookup_object('motion_report')
        self.mcu=self.p.lookup_object('mcu')
        self.r.register_timer(self.tick,self.r.monotonic()+1.)
    def get_status(self,eventtime):
        return dict(self.info,xy_pause_version=17,margin_version=1,reasons=dict(self.info['reasons']),slip_verify=self.audit.status())
    def report(self,gcmd):
        gcmd.respond_info(json.dumps(self.info,sort_keys=True))
    def status(self,name,t):
        return self.p.lookup_object(name).get_status(t)
    def refresh(self,t):
        shared_path=ROOT/'xy_motor_calibration_shared.json'
        path=shared_path if shared_path.exists() else PROFILE
        version=(path,path.stat().st_mtime_ns if path.exists() else 0)
        if self.version==version:return
        self.profile=None
        self.info.update(profile='invalid',source_tool=None,scope=None,active_tool=None,groups=0,sgt={})
        self.clear_history()
        try:
            settings=self.status('configfile',t)['settings']
            data=validate(json.loads(path.read_text()),settings)
            if (path==shared_path)!=(data['policy']==2):raise ValueError('unexpected profile scope')
        except (OSError,ValueError,TypeError,KeyError):
            self.version=version
            return
        if self.status('print_stats',t)['state'] in ('paused','printing'):return
        if self.status('pause_resume',t).get('is_paused'):return
        if self.status('idle_timeout',t)['state']=='Printing':return
        for a,driver in self.drivers.items():
            if driver.fields.get_field('en_pwm_mode'):return
        for a,driver in self.drivers.items():
            if driver.fields.get_field('sgt')!=data['sgt'][a]:
                self.p.lookup_object('gcode').run_script('SET_TMC_FIELD STEPPER=stepper_%s FIELD=sgt VALUE=%d'%(a.lower(),data['sgt'][a]))
            if driver.fields.get_field('sgt')!=data['sgt'][a]: raise RuntimeError('SGT mismatch')
        self.version=version
        self.envelope=envelopes(data) if data['policy']==2 and 'speed_grid' in data else {}
        self.trends.clear()
        self.trend_id=digest(data)
        self.trend_dirty=False
        self.info.update(trend_groups=0,trend_events=0,last_trend=None)
        self.restore_trends()
        self.profile=data
        self.shared=data['policy']==2
        self.info.update(profile='shared' if self.shared else 'T1',
                         scope='T1-T4' if self.shared else 'T1',
                         source_tool=data['source_tool'] if self.shared else 'T1',
                         sgt=data['sgt'],groups=len(data['limits']))
        self.currents={a:self.signature(d) for a,d in self.drivers.items()}
    def signature(self,d):
        return tuple(d.fields.registers.get(r) for r in ('GCONF','CHOPCONF','IHOLD_IRUN','GLOBALSCALER','COOLCONF'))
    def verified_xy_mismatch(self,tool):
        # Input for an independently verified print checkpoint only.
        schedule(self,tool,'xy_mismatch')
    def context(self,t):
        tool=self.status('gcode_macro TOOL_STATE',t)
        return dict(attached=self.status('filament_switch_sensor toolhead_sensor',t)['filament_detected'],
                    slot=tool['active_tool'],changing=tool['changing'],
                    homed=self.status('toolhead',t)['homed_axes'],
                    printing=self.status('print_stats',t)['state']=='printing',
                    paused=self.status('pause_resume',t)['is_paused'])
    def dock_sample(self,c,m,a,t,v,raw):
        # Observe only. Normal docking can also exert force on the carriage.
        identity=(a,m.print_time,c['slot'],c['attached'],v>0)
        last=self.dock_prev
        self.dock_prev=None
        if not raw&(1<<24) or raw&1023:return
        count=last[2]+1 if last and last[0]==identity and .008<=t-last[1]<=.065 else 1
        self.dock_prev=(identity,t,count)
        if count==3 and t-self.dock_reported>=.5:
            self.dock_reported=t
            event=dict(axis=a,velocity=round(v,1),slot=c['slot'],attached=c['attached'],
                       sample=self.info['samples'],count=count)
            self.info.update(dock_events=self.info['dock_events']+1,last_dock=event)
            logging.warning('XY151 toolchange possible contact %s',json.dumps(event))

    def restore_trends(self):
        # Persist only complete reference windows, never an incomplete warning chain.
        try:
            data=json.loads((ROOT/'trend_reference.json').read_text())
            if data['id']!=self.trend_id or len(data['groups'])>2048:return
            for tool,a,v,x,y,base in data['groups']:
                if (tool in TOOLS and a in ('X','Y') and all(type(n) is int for n in (v,x,y))
                        and abs(v) in DENSE and type(base) in (int,float) and 20<=base<1023):
                    self.trends[tool,a,v,x,y]=dict(values=[],last=None,base=base,low=0)
        except (ValueError,TypeError,OSError,KeyError):
            self.trends.clear()
        self.info['trend_groups']=len(self.trends)

    def checkpoint(self):
        self.trend_dirty=False
        try:
            temp=ROOT/'trend_reference.pending'
            groups=[list(k)+[g['base']] for k,g in self.trends.items() if g['base'] is not None]
            temp.write_text(json.dumps(dict(id=self.trend_id,groups=groups)))
            os.replace(temp,ROOT/'trend_reference.json')
        except OSError:
            logging.warning('XY151 could not save trend reference')

    def trend_sample(self,active,a,v,m,elapsed,raw):
        # Equal weight per segment, matched by tool, signed speed and XY cell.
        from statistics import median
        if not hasattr(m,'start_x') or not hasattr(m,'start_y'):return
        x=int((m.start_x+m.x_r*m.start_v*elapsed)//20)*20
        y=int((m.start_y+m.y_r*m.start_v*elapsed)//20)*20
        key=(active,a,round(v),x,y)
        if key not in self.trends:
            if len(self.trends)>=2048:
                old=self.trends.pop(next(iter(self.trends)))
                if old['base'] is not None:
                    self.info['trend_groups']-=1
                    self.trend_dirty=True
            self.trends[key]=dict(values=[],last=None,base=None,low=0)
        group=self.trends[key]
        if group['last']==m.print_time:return
        group['last']=m.print_time
        group['values'].append(raw&1023)
        if len(group['values'])<12:return
        center=median(group['values'])
        group['values'].clear()
        if group['base'] is None:
            if 20<=center<1023:
                group['base']=center
                self.info['trend_groups']+=1
                self.trend_dirty=True
            return
        base=group['base']
        group['low']=group['low']+1 if base-center>=max(10,.2*base) else 0
        if group['low']==3:
            event=dict(tool=active,axis=a,velocity=round(v),x=x,y=y,base=base,sg=center)
            self.info.update(trend_events=self.info['trend_events']+1,last_trend=event)
            logging.warning('XY151 sustained SG shift %s',json.dumps(event))

    def clear_history(self):
        self.print_guard=PrintGuard()
        self.margin=Margin()
        self.audit.low.clear()
        self.dock_prev=None
        self.evidence.prev.clear()
        self.suspect.reset()
        self.secondary=False
    def tick(self,t):
        if self.p.is_shutdown():return self.r.NEVER
        try:
            return self.poll(t)
        except Exception as exc:
            self.info.update(state='error',last=str(exc)[:100])
            self.clear_history()
            logging.exception('XY151 monitor suspended')
            return self.r.monotonic()+5.
    def poll(self,t):
        self.audit.flush(t)
        if t>=self.last_check+1:
            self.last_check=t
            if (ROOT/'restore_required.json').exists() or (ROOT/'fault.json').exists():
                self.info['state']='locked'
                self.clear_history()
                return t+1.1
            self.refresh(t)
        if not self.profile:
            self.info['state']='needs_calibration'
            return t+.55
        c=self.context(t)
        active=tool_name(c)
        if active!=self.info.get('active_tool'):
            self.clear_history()
        self.info['active_tool']=active
        if not (c['printing'] or c['changing']) or c['paused']:
            self.info['state']='armed'
            if self.trend_dirty and not c['paused'] and not c['printing'] and not c['changing']:
                if self.status('idle_timeout',t)['state']=='Idle':self.checkpoint()
            self.clear_history()
            return t+.1
        self.info['state']='monitoring' if eligible(c,self.shared) else 'observe_only'
        pt=self.mcu.estimated_print_time(t)
        q=self.trap.dtrapqs['toolhead']
        moves,keep=q.extract_trapq(pt-.001,pt+.001)
        m=next((m for m in moves if m.print_time<=pt<m.print_time+m.move_t),None)
        if m is None:
            self.clear_history()
            return t+.020
        a='X' if abs(m.x_r)>=abs(m.y_r) else 'Y'
        # Alternate axes on diagonals without adding SPI reads.
        if min(abs(m.x_r),abs(m.y_r))>=1e-6:
            other='Y' if a=='X' else 'X'
            minor=abs((m.start_v+m.accel*(pt-m.print_time))*(m.x_r if other=='X' else m.y_r))
            if 20<=minor<=700.01:
                if self.secondary:a=other
                self.secondary=not self.secondary
        dr=self.drivers[a]
        if self.signature(dr)!=self.currents[a] or dr.mcu_tmc.mutex.test():
            self.info['state']='inhibited'
            self.clear_history()
            return t+.025
        elapsed=pt-m.print_time
        velocity=(m.start_v+m.accel*elapsed)*(m.x_r if a=='X' else m.y_r)
        if abs(velocity)<20 or abs(velocity)>700.01:
            self.clear_history()
            self.info['excluded']+=1
            return t+.020
        raw=dr.mcu_tmc.get_register('DRV_STATUS')
        finish=self.r.monotonic()
        dt=finish-t
        self.info['samples']+=1
        if c['changing']:self.info['toolchange_samples']+=1
        floor=advice=None
        mixed=min(abs(m.x_r),abs(m.y_r))>=1e-6
        stable=c==self.context(finish)
        if (self.shared and c['changing']==1 and stable and c['homed']=='xyz'
                and not m.z_r and not mixed and not m.accel and 0<=dt<.012
                and elapsed+dt<m.move_t and not raw&0x9e004000 and raw&0x1f0000):
            self.dock_sample(c,m,a,finish,velocity,raw)
        else:self.dock_prev=None
        if not eligible(c,self.shared) or not stable:
            reason='context'
        elif not 0<=dt<.012:
            reason='latency'
        elif m.z_r:
            reason='z'
            self.info['z_samples']+=1
            advice=z_advice(self.profile,self.envelope,m,a,velocity,elapsed,dt,raw,mixed)
            if advice is not None:
                self.info['z_compared']+=1
                if (raw&1023)<=advice:self.info['z_low']+=1
                if raw&(1<<24):self.info['z_flags']+=1
                if not raw&1023:self.info['z_zeros']+=1
        elif raw & 0x9e004000 or not raw & 0x1f0000:
            reason='driver'
        elif elapsed+dt>=m.move_t:
            reason='cross_segment'
        elif m.accel or mixed:
            reason='ramp' if m.accel else 'mixed'
            end_v=(m.start_v+m.accel*(elapsed+dt))*(m.x_r if a=='X' else m.y_r)
            key=complex_key(a,velocity,m.accel)
            if 20<=abs(end_v)<=700.01 and complex_key(a,end_v,m.accel)==key:
                advice=self.envelope.get(key)
        elif elapsed<=.018 or elapsed+dt>=m.move_t-.015:
            reason='edge'
        else:
            reason='speed'
            if abs(velocity-round(velocity))<.01:
                k='%s/%s/%+d'%('XY' if self.shared else 'T1',a,round(velocity))
                floor=self.profile['limits'].get(k,{}).get('floor')
            if floor is None:
                advice=estimate(self.profile,a,velocity)
            else:
                reason='exact'
        # Advisory samples must break consecutive shutdown evidence.
        if advice is not None:
            self.info['advisory']+=1
            if (raw&1023)<=advice:self.info['advisory_low']+=1
            reason+='_advisory'
        reasons=self.info['reasons']
        reasons[reason]=reasons.get(reason,0)+1
        self.info.update(reason=reason,advisory_floor=advice)
        self.recent.append((self.info['samples'],round(finish,5),active,a,round(velocity,3),
                            raw&1023,bool(raw&1<<24),reason,floor if floor is not None else advice,raw))
        verdict=self.evidence.feed(a,m.print_time,finish,raw,floor)
        kind=reason.split('_advisory')[0]
        if kind in ('context','z','latency','driver','cross_segment'):
            self.suspect.reset()
        event=self.suspect.feed(a,finish,velocity,raw,floor if floor is not None else advice,kind)
        exact_key=k if reason=='exact' else None
        ref=self.profile['limits'][k]['median'] if exact_key else None
        anomaly=self.print_guard.observe(m.print_time,exact_key,self.profile['sgt'][a],finish,raw&1023,ref)
        if anomaly and verdict!='trip':
            schedule(self,active,'slip')
            if event:
                event=dict(event,load_evidence=anomaly)
            else:
                event=dict(anomaly,axis=a,kind=kind,velocity=round(velocity,2),
                           sg_history=anomaly['window'],floor=floor,time=round(finish,4))
        if event:
            event.update(tool=active,sample=self.info['samples'],sgt=self.profile['sgt'][a])
            self.info.update(suspicions=self.info['suspicions']+1,last_suspicion=event)
            logging.warning('XY151 suspected slip %s',json.dumps(event,sort_keys=True))

        self.info.update(last=verdict,axis=a,velocity=round(velocity,2),sg=raw&1023,flag=bool(raw&1<<24))
        if verdict=='excluded':self.info['excluded']+=1
        else:self.info['compared']+=1
        if verdict=='warning':self.info['warnings']+=1
        if verdict=='trip':
            self.info.update(state='locked',trips=self.info['trips']+1)
            self.p.invoke_shutdown('XY151 repeated stall on '+a+' - check tool, clearance and home before moving')
        try:
            dock=(self.info['last_dock'] or {}).get('sample')==self.info['samples']
            kind='trip' if verdict=='trip' else 'dock' if dock else 'suspect' if event else None
            if self.audit.low_pair(a,m.print_time,finish,raw&1023,floor) and not kind:
                kind='low_pair'
            self.audit.observe(self.recent,kind,self.profile['sgt'],self.trend_id,c,m.print_time,m.accel)
        except Exception:
            self.audit.errors+=1
        if verdict=='trip':
            (ROOT/'fault.json').write_text(json.dumps(dict(state='locked',tool=active,reason=self.info)))
            return self.r.NEVER
        if reason=='exact' and verdict!='trip':
            self.trend_sample(active,a,velocity,m,elapsed+dt/2,raw)
        # Independent evidence only. Existing shutdown and hold paths run first.
        try:
            contact=(self.info.get('last_dock') or {}).get('sample')==self.info['samples']
            identity=(a,active,m.print_time,exact_key,self.profile['sgt'][a]) if exact_key else None
            hit=None
            if identity or self.margin.key is not None:
                hit=self.margin.observe(identity,finish,raw&1023,bool(raw&1<<24),ref)
            if contact:hit=dict(kind='contact',sg=raw&1023,attached=c['attached'])
            if hit:
                if hit['kind']=='recovered':
                    self.info['margin_recovered']=self.info.get('margin_recovered',0)+1
                else:
                    hit.update(axis=a,sample=self.info['samples'],tool=active,velocity=round(velocity,2),
                               sgt=self.profile['sgt'][a],phase='toolchange' if contact else 'print')
                    self.info['last_margin']=hit
                    self.info['margin_events']=self.info.get('margin_events',0)+1
                    # Expose through get_status, without a second hot-path log.
        except Exception:
            self.info['margin_errors']=self.info.get('margin_errors',0)+1
        return finish+.020

def load_config(config):
    return Guard(config)
