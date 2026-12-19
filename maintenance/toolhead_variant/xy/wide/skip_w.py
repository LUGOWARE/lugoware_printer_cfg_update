"""W calibration. No print, toolchange or parking recovery."""
import math
from engine import digest
LAYOUT={'homing_override':'7125a5db6f4e2f7c723ace5c9efc6a8b0ed1d73518fe53d4db88f34980b06485',
        'stepper_x':'595ff410ff1331008bad9fa1b6171b323a92e4b8e48e25fef3e39f7c6f53af94',
        'stepper_y':'eb838747feff98e30580ce705e946a953b016b6ffd9b71813964f299870ce9f8'}
def layout(d):
    cfg=d.rpc('objects/query',objects={'configfile':['config']})[0]['status']['configfile']['config']
    if any(digest(cfg[k])!=v for k,v in LAYOUT.items()):raise ValueError('홈 경로 변경')
def cleared(axis,raw):
    seq=[(t,v,dt) for a,t,v,dt in raw if a==axis][-6:]
    return (len(seq)==6 and all(0<=dt<.025 and not v>>31 for t,v,dt in seq)
        and all(.005<=b[0]-a[0]<=.05 for a,b in zip(seq,seq[1:]))
        and seq[-1][0]-seq[2][0]<=.12
        and all(v&(1<<24) and not v&1023 for _,v,_ in seq[:3])
        and all(not v&(1<<24) and 20<=v&1023<1023 for _,v,_ in seq[3:]))
def home(d,slot,endpoint,check,cancel,verify):
    def guard():
        cancel()
        if d.sensor_changed:raise ValueError('센서 변경')
    guard()
    d.gc('M400')
    current=check()
    d.at(current,endpoint)
    z=current['position'][2]
    if not math.isfinite(z) or z<20 or slot not in range(4):raise ValueError('Z 또는 툴 확인 필요')
    layout(d)
    verify()
    guard()
    d.s.settimeout(60)
    try:d.gc('G28 X Y\nM400')
    finally:d.s.settimeout(10)
    guard()
    verify()
    d.at(d.state(True,slot,xy_recovery=True),(0,255,z))
    guard()
    from xy_paths import CENTER
    d.gc('G90\nG1 X%g Y%g F3000\nM400'%CENTER)
    d.at(check(),(*CENTER,z))
    verify()
    guard()
