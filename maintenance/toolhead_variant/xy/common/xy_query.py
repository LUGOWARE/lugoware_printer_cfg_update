"""Separate Klipper status connection; the command channel remains free for TMC reads."""
import math
import json,select,socket,time
from contextlib import contextmanager

class StaleStatus(IOError):
    pass

def checked_status(fetch, guard=None):
    """Only retry old telemetry. Never replay a command or a failed transport."""
    previous = None
    for attempt in range(2):
        result = fetch(attempt)
        stamp = result['eventtime']
        if type(stamp) not in (int, float) or not math.isfinite(stamp):
            raise IOError('Klipper 시간 확인 필요')
        if previous is not None:
            guard(result['status'], previous['status'])
            if stamp <= previous['eventtime']:
                raise StaleStatus('Klipper 상태 응답 지연')
        clock = time.monotonic()
        age = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) - stamp
        if not math.isfinite(age) or age < 0:
            raise IOError('Klipper 시간 확인 필요')
        if age < .050:
            return result, clock - age
        if attempt:
            raise StaleStatus('Klipper 상태 응답 지연')
        if guard:
            guard(result['status'], None)
            previous = result

def fresh_status(path,objects,pump):
    return checked_status(lambda n: read_status(path,objects,pump,.45 if n else 1.))[0]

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
        return result

@contextmanager
def while_querying(d,pump,deadline=None):
    old=getattr(d,'query_pump',None)
    prior=getattr(d,'query_deadline',None)
    d.query_pump=pump
    d.query_deadline=deadline
    try:yield
    finally:
        d.query_pump=old
        d.query_deadline=prior
