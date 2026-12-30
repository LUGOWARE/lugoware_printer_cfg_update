from engine import calibration_temperatures_ok
import socket,os,time,json,sys,re
from time import monotonic as now
s=socket.socket(socket.AF_UNIX)
s.settimeout(2)
s.connect(os.path.expanduser('~/printer_data/comms/klippy.sock'))
buf=b''
sensor_changed=False
motion=[]
motion_subscribed=False
def start_motion():
 global motion_subscribed
 motion.clear()
 if motion_subscribed:return
 rpc('motion_report/dump_trapq',name='toolhead',response_template={'key':'path'})
 motion_subscribed=True
def monitor(attached):
 global expected
 expected=attached
 st=rpc('objects/subscribe',objects={sensor:['filament_detected']},response_template={'key':'sensor'})[0]
 if st['status'][sensor]['filament_detected'] is not expected:raise RuntimeError('sensor')
def rpc(method,**params):
 global buf,sensor_changed
 s.sendall(json.dumps(dict(id=1,method=method,params=params)).encode()+b'\x03')
 msgs=[]
 while True:
  while b'\x03' not in buf:
   chunk=s.recv(65536)
   if not chunk: raise IOError('closed')
   buf+=chunk
  raw,buf=buf.split(b'\x03',1)
  m=json.loads(raw)
  if m.get('key')=='path':
   motion.extend(m['params']['data'])
   continue
  if m.get('key')=='sensor':
   value=m['params']['status'].get(sensor,{}).get('filament_detected',expected)
   sensor_changed |= value is not expected
   continue
  if 'error' in m: raise RuntimeError(m)
  if 'id' in m: return m['result'],msgs
  msgs.append(m.get('params',{}).get('response',''))
rpc('gcode/subscribe_output',response_template={'key':'sg'})
def gc(script):
 return rpc('gcode/script',script=script)[1]
query_pump=None
query_deadline=None
def _retry_guard(st, previous):
 from pathlib import Path
 root=Path(__file__).parent
 if (root/'stop').exists():raise InterruptedError('후속 이동 취소')
 if (root/'fault.json').exists():raise ValueError('이상 기록 잠금')
 if sensor_changed:raise ValueError('툴 센서 변경')
 if query_deadline is not None and now()>=query_deadline:
  raise ValueError('다음 구간 예약 지연')
 if sensor in st:
  link=st[sensor]
  if (link.get('state','connected') not in ('connected','disconnected')
      or type(link.get('filament_detected')) is not bool
      or ('expected' in globals() and link['filament_detected'] is not expected)):
   raise ValueError('측정 중 툴 센서 불안정')
 if 'webhooks' in st and st['webhooks']['state']!='ready':
  raise IOError('Klipper 상태 시간 동기화 실패')
 if (st.get('pause_resume',{}).get('is_paused') or st.get('virtual_sdcard',{}).get('is_active')
     or st.get(tool,{}).get('changing') or ('print_stats' in st and not calibration_job(st))):
  raise IOError('Klipper 상태 시간 동기화 실패')
 if any(h in st for h in heaters) and not calibration_temperatures_ok(st,heaters):
  raise ValueError('센서 대기 중 프린터 상태 또는 온도 확인 필요')
 if previous is not None:
  for name,fields in (('toolhead',('position','homed_axes','max_accel','max_velocity','extruder')),
                      ('gcode_move',('gcode_position','speed_factor')),
                      (sensor,('state','filament_detected','sensor_connected')),
                      (tool,('active_tool','changing')),('pause_resume',('is_paused',)),
                      ('virtual_sdcard',('is_active','file_path')),('print_stats',('state',))):
   if any(st.get(name,{}).get(k)!=previous.get(name,{}).get(k) for k in fields):
    raise IOError('Klipper 상태 시간 동기화 실패')

def query(*names):
 objects={n:None for n in names}
 if query_pump is None and 'toolhead' not in objects:
  return rpc('objects/query',objects=objects)[0]['status']
 from xy_query import checked_status,read_status
 def fetch(attempt):
  if query_pump is None:
   return rpc('objects/query',objects=objects)[0]
  return read_status(s.getpeername(),objects,query_pump,.45 if attempt else 1.)
 result,stamp=checked_status(fetch,_retry_guard)
 status=result['status']
 if 'toolhead' in status:
  status['toolhead']['_eventtime']=stamp
 return status
sensor='filament_switch_sensor toolhead_sensor'
heaters=query('heaters')['heaters']['available_heaters']
def read(a):
 start=now()
 msgs=gc('DUMP_TMC STEPPER=stepper_'+a.lower()+' REGISTER=DRV_STATUS')
 val=int(re.search(r'DRV_STATUS:\s*([\da-fA-F]{8})',' '.join(msgs))[1],16)
 if val & 0x1e000000 or val & (1<<14): raise RuntimeError(hex(val))
 return val,now()-start
def cool(a):
 return int(re.search(r'COOLCONF:\s*([0-9a-fA-F]{8})',' '.join(gc('DUMP_TMC STEPPER=stepper_'+a.lower()+' REGISTER=COOLCONF')))[1],16)
def setsg(a,v):
 gc('SET_TMC_FIELD STEPPER=stepper_%s FIELD=sgt VALUE=%d'%(a.lower(),v))
 if cool(a)!=v<<16: raise RuntimeError('cache mismatch')
tool='gcode_macro TOOL_STATE'
def calibration_job(st):
 job=st['print_stats']['state']
 return (job=='standby' or (job in ('complete','cancelled')
         and st['virtual_sdcard'].get('file_path',True) is None
         and st['virtual_sdcard']['is_active'] is False and st['pause_resume']['is_paused'] is False))

def tool_snapshot(*names, expected_link=None, wait=True):
 from xy_unit import AUXILIARY
 if not AUXILIARY:
  return query(*names)
 # Only poll at an idle boundary. Never send G-code or infer absence from
 # filament_detected=False while the PA2 thermistor is being debounced.
 from pathlib import Path
 root=Path(__file__).parent
 deadline=now()+2.
 waiting=False
 while True:
  st=query(*names)
  link=st[sensor]
  aux=st['heater_generic Toolhead']
  state=link.get('state')
  mirror=aux.get('sensor_state')
  if waiting:
   if (root/'stop').exists():raise InterruptedError('후속 이동 취소')
   if (root/'fault.json').exists():raise ValueError('이상 기록 잠금')
   if now()>=deadline:raise ValueError('툴 센서 확인 시간 초과 · 이동 보류')
  if state in ('connected','disconnected') and mirror==state:
   present=state=='connected'
   if link.get('sensor_connected') is not present or link.get('filament_detected') is not present:
    raise ValueError('툴 감지 정보 불일치')
   if expected_link is not None and present is not expected_link:
    raise ValueError('도킹 후 툴 미감지' if expected_link else '빈 캐리지 확인 실패 · 툴 감지됨')
   return st
  if state!='checking' or mirror!='checking':
   raise ValueError('툴 센서 오류 또는 상태 불일치 · '+str(state)+' / '+str(mirror))
  if not wait or query_pump is not None:raise ValueError('측정 중 툴 센서 불안정')
  if (st['webhooks']['state']!='ready' or not calibration_job(st)
      or st['pause_resume']['is_paused'] or st['virtual_sdcard']['is_active']
      or st[tool]['changing'] or aux.get('power')!=0 or aux.get('reconnect_pending') is not False
      or any(st[h].get('target')!=0 for h in heaters)
      or not 0<=st['extruder']['temperature']<80 or not 0<=st['heater_bed']['temperature']<50):
   raise ValueError('센서 대기 중 프린터 상태 또는 온도 확인 필요')
  waiting=True
  time.sleep(.10)

def state(attached,slot,service=False,expected_accel=16000,xy_recovery=False):
 st=tool_snapshot('webhooks','toolhead','gcode_move','print_stats','pause_resume','virtual_sdcard',sensor,tool,*heaters,
                  expected_link=attached,wait=service or not attached)
 t=st['toolhead']; g=st['gcode_move']; x,y,z,_=t['position']
 if not (st['webhooks']['state']=='ready' and calibration_job(st)
   and not st['pause_resume']['is_paused'] and not st['virtual_sdcard']['is_active']
   and st[sensor]['filament_detected'] is attached and t['homed_axes']=='xyz'
   and st[tool]['active_tool']==slot and not st[tool]['changing']
   and ((10<=x<=(275 if service else 210) and 10<=y<=(255 if service else 210))
        or (xy_recovery and attached and abs(x)<.04 and abs(y-255)<.04))
   and 19.99<=z<t['axis_maximum'][2]-1 and t['extruder']=='extruder'
   and expected_accel in (4000,6000,8000,10000,12000,14000,16000) and t['max_accel']==expected_accel and t['max_velocity']==1100 and g['speed_factor']==1
   and all(abs(a-b)<.001 for a,b in zip(g['gcode_position'][:2],[x,y]))
   and calibration_temperatures_ok(st,heaters)):
  from engine import thermal_reason
  raise RuntimeError(thermal_reason(st) or (x,y,z,st[sensor],st[tool]['active_tool']))
 return t
def at(t,p):
 from xy_rehome import check_endpoint
 check_endpoint(t,p)

operator_panel=True
