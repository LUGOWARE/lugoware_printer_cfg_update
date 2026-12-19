"""Separate Klipper status connection; the command channel remains free for TMC reads."""
import json,select,socket,time
from contextlib import contextmanager

class StaleStatus(IOError):
    pass

def fresh_status(path,objects,pump):
    # Discard stale telemetry. Never replay a G-code request or a motor move.
    try:
        return read_status(path,objects,pump)
    except StaleStatus:
        return read_status(path,objects,pump,timeout=.45)

def read_status(path,objects,pump,timeout=1.0):
    deadline=time.monotonic()+timeout
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(timeout)
        channel.connect(path)
        packet=dict(id=1,method='objects/query',params={'objects':objects})
        channel.sendall(json.dumps(packet).encode()+b'\x03')
        data=bytearray()
        while b'\x03' not in data:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('Klipper 상태 조회 시간 초과')
            if not select.select([channel],[],[],0)[0]:
                pause=pump()
                if not select.select([channel],[],[],min(remaining,max(0.,pause)))[0]:
                    continue
            chunk=channel.recv(65536)
            if not chunk:raise IOError('Klipper 상태 연결 종료')
            data.extend(chunk)
        reply=json.loads(data.split(b'\x03',1)[0])
        if reply.get('id')!=1 or 'error' in reply:raise IOError('Klipper 상태 응답 오류')
        result=reply['result']
        # This .151 Klipper build timestamps Webhooks with CLOCK_MONOTONIC_RAW.
        age=time.clock_gettime(time.CLOCK_MONOTONIC_RAW)-result['eventtime']
        if age>=.050:raise StaleStatus('Klipper 상태 응답 지연')
        if not 0<=age<.050:raise IOError('Klipper 시간 확인 필요')
        return result

@contextmanager
def while_querying(d,pump):
    old=getattr(d,'query_pump',None)
    d.query_pump=pump
    try:yield
    finally:d.query_pump=old
