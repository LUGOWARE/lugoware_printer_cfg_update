"""Optional Moonraker component for the M5P LCD calibration worker."""
import asyncio
import os
import json
import re
import secrets
import time
from pathlib import Path

TOOL = 'gcode_macro TOOL_STATE'
SENSOR = 'filament_switch_sensor toolhead_sensor'
AUX = 'heater_generic Toolhead'
TOOLS = ('T1','T2','T3','T4')
motors = ('tmc5160 stepper_x','tmc5160 stepper_y')
TERMINAL = ('done','focus_done','stopped','error')



def w_profile(home, model='W', auxiliary=False):
    marker = home / '.local/share/lugoware/variant.json'
    base = home / 'printer_data/config/printer_base.cfg'
    try:
        data = json.loads(marker.read_bytes()) if marker.exists() else {}
        tagged = False
        if base.exists():
            with base.open(encoding='utf-8-sig') as f:
                tagged = '# LUGOWARE_W_LEGACY' in f.read(2048).splitlines()
        if not isinstance(data, dict):
            return 'invalid'
        if 'profile' not in data and not tagged:
            return 'default'
        if tagged and model == 'W' and not auxiliary and data == {
                'model':'W', 'variant':'standard', 'profile':'w_legacy'}:
            return 'w_legacy'
    except (OSError, ValueError):
        pass
    return 'invalid'


def read(path):
    try:
        data = json.loads(path.read_text(encoding='utf8'))
        if isinstance(data, dict) and data:
            return data
        raise ValueError()
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        return dict(state='unknown',message='기록 파일 확인 필요')


def cool(data, auxiliary, attached):
    if auxiliary:
        link = data.get(AUX, {})
        if link.get('power') != 0 or link.get('reconnect_pending') is not False:
            return False
        if link.get('sensor_state') != ('connected' if attached else 'disconnected'):
            return False
        if not attached and link.get('temperature','missing') is not None:
            return False
    for name in ['extruder','heater_bed'] + ([AUX] if auxiliary else []):
        heater = data.get(name,{})
        if heater.get('target') != 0:
            return False
        if name == AUX and not attached:
            continue
        t = heater.get('temperature')
        if type(t) not in (float,int) or not 0 <= t < (50 if name=='heater_bed' else 80):
            return False
    return True


class XY:
    def __init__(self, server, root):
        self.server, self.root = server, root
        self.ticket = None
        self.gate = asyncio.Lock()
        self.generation = 0
        self.pending_start = None
        for name in ('status','report','prepare','start','stop'):
            method = 'GET' if name in ('status','report') else 'POST'
            server.register_endpoint('/server/lugoware_xy/'+name,[method],
                                     getattr(self,name),transports=['http'],auth_required=True)

    def busy(self):
        try:
            with (self.root/'run.lock').open('rb') as handle:
                import fcntl
                fcntl.flock(handle,fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except FileNotFoundError:
            pass
        return False

    def stop_epoch(self):
        try:
            return (self.root/'stop.epoch').read_text(encoding='ascii')
        except FileNotFoundError:
            return ''

    async def cli(self, *args):
        marker = self.pending_start if args[0]=='start' else None
        p = await asyncio.create_subprocess_exec(
            '/usr/bin/python3',str(self.root/'xy151.py'),*args,
            env=dict(os.environ, LUGO_WEB_START=marker or '', FLEX_XY_EPOCH=self.launch_epoch if marker else '',
                     LUGO_XY_LAUNCH_BEFORE=str(time.monotonic()+14) if marker else ''),
            cwd=str(self.root), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            output,_ = await asyncio.wait_for(p.communicate(),15)
            result = json.loads(output)
            if p.returncode or not isinstance(result,dict):
                raise ValueError()
            if marker and result.get('state') not in ('stopped','blocked','park_required','error'):
                if (result.get('state')!='starting' or result.get('start_id')!=marker
                        or result.get('target_tool')!=args[2]):
                    raise ValueError()
            return result
        except (ValueError,asyncio.TimeoutError):
            # Status has no worker. Do not leave a hung query holding run.lock.
            # Never retry or kill start/stop: the worker may already own motion.
            if p.returncode is None:
                if args[0]=='status':
                    try:
                        p.kill()
                    except ProcessLookupError:
                        pass
                asyncio.create_task(p.communicate())
            raise self.server.error('응답 미확인 · 재시도 전에 본체 상태를 확인하세요.',503)

    async def report(self, request):
        return read(self.root/'last_calibration_report.json')

    async def status(self, request):
        spec = (self.root/'xy_unit.py').read_text().strip()
        match = re.fullmatch(r"MODEL='([MLW])'\s+AUXILIARY=(True|False)",spec)
        if not match:
            raise self.server.error('M5P 모델 정보 확인 필요',409)
        model, auxiliary = match[1], match[2]=='True'
        query = {'webhooks':['state'],'print_stats':['state'],'virtual_sdcard':['is_active','file_path'],
                 'idle_timeout':['state'],'motion_report':['live_velocity','live_extruder_velocity'],
                 'pause_resume':['is_paused'],TOOL:['changing','active_tool'],SENSOR:['filament_detected'],
                 'extruder':['target','temperature'],'heater_bed':['target','temperature'],
                 'flex_xy_guard':['state'],**{m:['run_current','hold_current'] for m in motors}}
        if auxiliary:
            query[SENSOR] += ['state','sensor_connected']
            query[AUX] = ['target','temperature','power','sensor_state','reconnect_pending']
        d = await self.server.lookup_component('klippy_apis').query_objects(query)
        guard = d.get('flex_xy_guard',{}).get('state')
        idle = (d.get('webhooks',{}).get('state')=='ready'
                and (d.get('print_stats',{}).get('state')=='standby'
                     or (d.get('print_stats',{}).get('state') in ('complete','cancelled')
                         and d.get('virtual_sdcard',{}).get('file_path',True) is None
                         and d.get('idle_timeout',{}).get('state') in ('Ready','Idle')
                         and d.get('motion_report',{}).get('live_velocity')==0
                         and d.get('motion_report',{}).get('live_extruder_velocity')==0))
                and d.get('virtual_sdcard',{}).get('is_active') is False
                and d.get('pause_resume',{}).get('is_paused') is False
                and d.get(TOOL,{}).get('changing')==0)
        slot = d.get(TOOL,{}).get('active_tool')
        attached = d.get(SENSOR,{}).get('filament_detected')
        valid = type(slot)==int and -1<=slot<=3 and attached is (slot>=0)
        if auxiliary:
            link = d.get(SENSOR,{})
            valid = (valid and link.get('sensor_connected') is attached
                     and link.get('state') == ('connected' if attached else 'disconnected'))
        mounted = TOOLS[slot] if valid and attached else None
        cold = cool(d,auxiliary,attached)
        busy = self.busy()
        job = read(self.root/'status.json')
        blocked = ''
        if busy:
            if not job or job.get('state') in TERMINAL:
                job = dict(state='starting',message='본체에서 작업 확인 중')
            if (self.root/'stop').exists():
                job.update(state='stopping',message='중지 요청됨 · 복원 대기')
            blocked = '보정 작업 중'
        elif job and job.get('state') not in TERMINAL:
            blocked = '작업 종료 미확인 · 본체 점검 필요'
        elif guard not in ('needs_calibration','armed') or any(
                (self.root/name).exists() for name in ('fault.json','restore_required.json',
                                                       'recovery-pending.json','xy_motor_calibration_shared.pending')):
            blocked = '모터 보호 상태 확인 필요'
        elif not idle:
            blocked = '출력·일시정지·툴 교체 종료 후 가능합니다.'
        elif not valid:
            blocked = '툴 번호와 센서를 본체에서 확인하세요.'
        elif not cold:
            blocked = '히터와 센서를 확인하고 충분히 식혀 주세요.'
        elif job and time.time()-(self.root/'status.json').stat().st_mtime < 30:
            blocked = (str(job.get('message') or '작업 종료')+' · 종료 후 30초 동안 재시작 대기')
        profile = w_profile(self.root.parent, model, auxiliary)
        if profile == 'invalid':
            blocked = '프로필 확인 필요'
        return dict(model=model,aux=auxiliary,profile=profile,guard=guard,idle=idle,cold=cold,
                    mounted=mounted,currents=[d.get(m,{}) for m in motors],
                    blocked=blocked,busy=busy,job=job)

    async def validate(self, request):
        args = request.get_args()
        tool = args.get('tool')
        if tool not in TOOLS or args.get('confirmed') is not True:
            raise self.server.error('툴과 이동 경로 확인 필요',400)
        s = await self.status(request)
        if s['blocked'] or s['mounted'] not in (None,tool):
            raise self.server.error(s['blocked'] or '장착 툴이 다릅니다.',409)
        user = request.get_current_user()
        return (request.get_ip_address(),getattr(user,'username',None),tool,s['mounted'],s['model'],s['aux'],s.get('profile'))

    async def prepare(self, request):
        if self.gate.locked():
            raise self.server.error('이미 확인 중입니다.',409)
        async with self.gate:
            self.ticket = None
            generation = self.generation
            key = await self.validate(request)
            epoch = self.stop_epoch()
            result = await self.cli('status')
            if result.get('state')!='ready' or result.get('enabled') is not True:
                raise self.server.error(result.get('message') or '본체 상태 확인 필요',409)
            if (result.get('confirm_slot') or bool(result.get('mounted'))!=bool(key[3])
                    or (key[3] and result.get('groups',{}).get('장착 툴')!=key[3])
                    or (not key[3] and key[2] not in result.get('available_tools',[]))):
                raise self.server.error('툴 번호 또는 복귀 경로 확인 필요',409)
            if generation != self.generation:
                raise self.server.error('중지 요청으로 확인 취소',409)
            token = secrets.token_urlsafe(24)
            self.ticket = (key,token,time.monotonic()+30,epoch)
            return dict(token=token,mounted=key[3])

    async def start(self, request):
        if self.gate.locked():
            raise self.server.error('이미 처리 중입니다.',409)
        async with self.gate:
            generation = self.generation
            ticket, self.ticket = self.ticket, None
            key = await self.validate(request)
            if (generation != self.generation or not ticket or ticket[0]!=key or request.get_args().get('token')!=ticket[1]
                    or time.monotonic()>=ticket[2] or self.stop_epoch()!=ticket[3]):
                raise self.server.error('확인 만료 · 처음부터 다시 확인하세요.',409)
            # A stop may arrive before the CLI acquires run.lock or during preflight.
            name = '.web-start-' + secrets.token_hex(16)
            marker = self.root/name
            marker.touch(mode=0o600, exist_ok=False)
            self.launch_epoch = ticket[3]
            self.pending_start = name
            try:
                args = ('--mounted',key[2]) if key[3] else ('--tool',key[2],'--return-to-origin')
                result = await self.cli('start',*args)
                if generation != self.generation or self.stop_epoch()!=ticket[3]:
                    return dict(state='stopping',message='중지 요청됨 · 복원 대기')
                return result
            finally:
                self.pending_start = None
                marker.unlink(missing_ok=True)

    async def stop(self, request):
        if request.get_args().get('confirmed') is not True:
            raise self.server.error('중지 확인 필요',400)
        self.ticket = None
        self.generation += 1
        if self.pending_start:
            try:
                (self.root/self.pending_start).unlink(missing_ok=True)
                if self.busy():
                    (self.root/'stop').touch()
            except OSError:
                pass  # Still dispatch the independent CLI stop.
        return await self.cli('stop')


def load_component(config):
    return XY(config.get_server(),Path.home()/'flex_xy151')
