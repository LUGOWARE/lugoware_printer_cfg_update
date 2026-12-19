"""Housekeeping for verified calibration runs only. No Klipper imports or writes."""
import os, json, re, time, stat
from pathlib import Path
INDEX='xy-completed.json'
DUE='xy-clean.pending-flag'
PAT=re.compile(r'(?:(?:candidate|supplement|retry)-\d+-)?run-(\d{19})(?:\.(?:probe|complex))?\.jsonl')
def stamp(p):
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:raise ValueError('not an ordinary calibration file')
    return [s.st_size,s.st_mtime_ns,s.st_ino]
def group(root,n):
    items={}
    for p in root.glob('*run-'+n+'*.jsonl'):
        m=PAT.fullmatch(p.name)
        if m and n==m[1]:items[p.name]=stamp(p)
    return items
def read(root):
    p=root/INDEX
    if p.is_symlink():raise ValueError('invalid index')
    data=json.loads(p.read_bytes()) if p.exists() else {}
    if not isinstance(data,dict):raise ValueError('invalid index')
    for n,items in data.items():
        if not re.fullmatch('[0-9]{19}',n) or not isinstance(items,dict) or not items:raise ValueError('invalid run')
        for name,info in items.items():
            m=PAT.fullmatch(name)
            if not m or m[1]!=n or not isinstance(info,list) or len(info)!=3 or any(type(v)!=int for v in info):
                raise ValueError('invalid member')
    return data
def write(root,db):
    from engine import save
    save(root/INDEX,db)
    if len(db)>3:save(root/DUE,True)
    else:(root/DUE).unlink(missing_ok=True)
def blocked(root):
    return any((root/n).exists() for n in ('stop','fault.json','restore_required.json','recovery-pending.json','xy_motor_calibration_shared.pending'))
def record(root,result):
    n=result.get('completed_run','')
    if (result.get('state')!='done' or result.get('progress')!=100 or result.get('alerts')!=[]
        or result.get('complex_paths')!=8 or result.get('expected_groups')!=48 or blocked(root)
        or not re.fullmatch('[0-9]{19}',n)):return
    db=read(root)
    items=group(root,n)
    if n in db or not any(k.endswith('.complex.jsonl') and v[0]>0 for k,v in items.items()):return
    db[n]=items
    write(root,db)
def safe(s):
    return (s['webhooks']['state']=='ready' and s['print_stats']['state'] in ('standby','complete')
        and s['idle_timeout']['state']=='Idle' and s['virtual_sdcard']['is_active'] is False
        and s['pause_resume']['is_paused'] is False and s['motion_report']['live_velocity']==0
        and s['gcode_macro TOOL_STATE']['changing']==0 and s['flex_xy_guard']['state']=='armed')
def idle():
    from urllib.request import urlopen
    q='webhooks=state&print_stats=state&idle_timeout=state&virtual_sdcard=is_active&pause_resume=is_paused&motion_report=live_velocity&gcode_macro%20TOOL_STATE=changing&flex_xy_guard=state'
    with urlopen('http://127.0.0.1:7125/printer/objects/query?'+q,timeout=2) as response:
        return safe(json.load(response)['result']['status'])
def protected(root,n):
    if n=='1797315349262336213' or any(root.glob('*'+n+'*.json')):return True
    return any(p.exists() and n.encode() in p.read_bytes() for p in (root/'grid91.json',root/'recovery-pending.json'))
def clean(root,ok=idle):
    if blocked(root) or not ok():return
    db=read(root)
    for n in sorted(db)[:-3]:
        if not ok() or blocked(root):return
        files=group(root,n)
        if protected(root,n) or any(db[n].get(k)!=v for k,v in files.items()):
            # Leave changed or protected evidence intact. Never re-admit it.
            del db[n]
            write(root,db)
            continue
        for name,info in files.items():
            p=root/name
            if blocked(root) or not ok() or stamp(p)!=info:return
            p.unlink()
        del db[n]
        write(root,db)
    if len(db)<=3:(root/DUE).unlink(missing_ok=True)
def run():
    import fcntl
    root=Path(__file__).resolve().parent
    if not (root/DUE).exists() or not idle():return
    time.sleep(1)
    with (root/'run.lock').open('r') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        clean(root)
if __name__=='__main__':run()
