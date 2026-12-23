"""Offline print recovery integration. Motion requires a separate clearance provider."""
import time, logging

def handle(reason,job,tool,read,act):
    if reason not in ('slip','xy_mismatch'):return 'observe'
    act('pause')
    if not job or tool not in ('T1','T2','T3','T4'):return 'held'
    previous=None
    def stable(phase,epoch=None):
        nonlocal previous
        for _ in range(3):
            s=read()
            if not isinstance(s,dict) or s.get('job')!=job:return None
            stamp=s.get('stamp')
            if type(stamp) not in (float,int) or not 0<=time.monotonic()-stamp<=.5:return None
            if previous is not None and stamp<=previous:return None
            previous=stamp
            positive='paused queue_empty z_safe thermal_safe sensor_valid firmware_ready drivers_ok standstill heater_interlock'
            if phase!='parked':positive+=' clear tool_verified route_clear slot_verified dock_empty bed_clear'
            if not all(s.get(k) is True for k in positive.split()):return None
            if not all(s.get(k) is False for k in 'cancelled changing shutdown collision restore_required'.split()):return None
            if type(s.get('homing_id')) is not int:return None
            if epoch is None:epoch=s['homing_id']
            if s['homing_id']!=epoch:return None
            if phase=='parked':
                if s.get('attached') is not False or 'tool' not in s or s['tool'] is not None or s.get('park_verified') is not True:return None
            elif s.get('attached') is not True or s.get('tool')!=tool:return None
            if phase=='homed' and s.get('xy_home') is not True:return None
        return epoch
    epoch=stable('stopped')
    if epoch is None:return 'held'
    act('home_xy')
    if stable('homed',epoch+1) is None:return 'held'
    act('park_'+tool)
    if stable('parked',epoch+1) is None:return 'held'
    return 'parked_paused'

def schedule(guard,tool,reason):
    """Klipper callback, never home or park on the sampling stack."""
    if getattr(guard,'pause_pending',False):return
    if reason not in ('slip','xy_mismatch'):return
    def status(obj):
        return guard.status(obj,guard.r.monotonic())
    stats=status('print_stats')
    if stats.get('state')!='printing' or guard.p.is_shutdown():return
    job=stats['filename']
    sd=guard.p.lookup_object('virtual_sdcard',None)
    stream=getattr(sd,'current_file',None)
    guard.pause_pending=True
    guard.info['recovery']='pause_pending'
    def callback(now):
        try:
            live=status('print_stats')
            if (guard.p.is_shutdown() or live.get('state')!='printing' or live.get('filename')!=job
                    or guard.p.lookup_object('virtual_sdcard',None) is not sd
                    or getattr(sd,'current_file',None) is not stream
                    or status('pause_resume')['is_paused']):
                guard.info['recovery']='cancelled'
                return
            adapter=getattr(guard,'verified_route',None)
            def read():
                if adapter is None or guard.p.is_shutdown():return None
                if not status('pause_resume')['is_paused'] or status('virtual_sdcard')['is_active']:return None
                stats=status('print_stats')
                if stats['state']!='paused' or stats['filename']!=job:return None
                return adapter.snapshot()
            def act(cmd):
                if cmd=='pause':
                    guard.p.lookup_object('gcode').run_script('BASE_PAUSE\nM400')
                    if not status('pause_resume')['is_paused']:raise RuntimeError('pause not acknowledged')
                else:
                    if guard.p.is_shutdown() or not status('pause_resume')['is_paused']:raise RuntimeError('pause lost')
                    adapter.step(cmd)
            guard.info['recovery']=handle(reason,job,tool,read,act)
        except Exception:
            guard.info['recovery']='recovery_error'
            logging.exception('XY pause or park failed')
        finally:
            guard.pause_pending=False
    guard.r.register_callback(callback)
