"""FLEX4 local calibration panel"""
from gi.repository import Gtk, GLib, Pango
from ks_includes.screen_panel import ScreenPanel
from panels.xy_model import Flow, TITLE, ACTIVE, TOOLS, DONE
from panels.xy_model import local, read_guard
from threading import Thread
from copy import copy
from panels.xy_model import settings, STOPPING

MOTOR_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="280" height="174" viewBox="0 0 280 174">
<defs>
<linearGradient id="steel" x2="0" y2="1"><stop stop-color="#e3e6e8"/><stop offset="1" stop-color="#797f87"/></linearGradient>
<g id="motor">
<path fill="#111416" d="M-37 -26L-26 -37H26L37 -26V26L26 37H-26L-37 26Z"/>
<path fill="url(#steel)" d="M-37 -32L-26 -43H26L37 -32V20L26 31H-26L-37 20Z"/>
<g fill="#34383e"><circle cx="-26" cy="-32" r="4"/><circle cx="26" cy="-32" r="4"/><circle cx="-26" cy="20" r="4"/><circle cx="26" cy="20" r="4"/></g>
<circle cy="-6" r="26" fill="#454a4e"/><circle cy="-6" r="22" fill="#191d21" stroke="#9198a0" stroke-width="2"/>
<circle cy="-6" r="14" fill="url(#steel)"/><circle cy="-6" r="8" fill="#464b50"/><path d="M0 -11V-19" stroke="white" stroke-width="3"/>
</g></defs>
<g stroke="#62686c" stroke-width="2" fill="none"><path d="M20 66H260M20 79H260"/><path d="M110 73h12l6 -9 8 18 10 -25 7 16h17" stroke="#f4c559" stroke-linejoin="round"/></g>
<use x="64" y="79" href="#motor" xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#motor"/><use x="216" y="79" href="#motor" xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#motor"/>
<g fill="#dadada" font-family="sans-serif" font-size="18" text-anchor="middle"><text x="64" y="149">X</text><text x="216" y="149">Y</text></g></svg>"""

PURPOSE = {
    '홈 확인': '측정 경로에 맞춰 원점과 베드 간격을 확인합니다.',
    '툴 장착': '출력할 때와 같은 무게로 측정하려고 툴을 장착합니다.',
    '직선': '속도와 방향에 따라 모터에 걸리는 부하를 측정합니다.',
    '대각선': '두 축이 함께 움직일 때의 부하를 측정합니다.',
    '지그재그': '방향을 연달아 바꿀 때의 부하 변화를 확인합니다.',
    '짧은 대각선': '짧은 거리에서 가속과 감속에 따른 부하를 확인합니다.',
    '사각형': '모서리에서 이동 축이 바뀔 때의 부하를 확인합니다.',
    '큰 원': '완만한 곡선을 따라 움직일 때 두 축의 부하를 측정합니다.',
    '중간 원': '회전 반경이 줄었을 때 두 축의 부하를 측정합니다.',
    '작은 원': '좁은 곡선을 빠르게 돌 때의 부하 변화를 확인합니다.',
    '8자': '회전 방향이 바뀔 때 두 축의 부하 변화를 확인합니다.',
    '결과 검증': '감시 기준을 정하기 위해 측정값이 일정한지 확인합니다.',
    '파킹': '보정용으로 가져온 툴을 원래 거치대에 돌려놓습니다.',
    '저장': '출력 중 부하 이상을 감지할 기준값을 저장합니다.',
}

def progress_caption(data):
    if data.get('focus') and data.get('condition'):
        return f"{data['condition']}/{data['conditions']} · "+data['message'].replace(' mm/s · ',' mm/s\n가속도 ')
    stage=data.get('stage')
    if data.get('state')=='selecting_sgt':return '측정값이 가장 안정적인 감도를 축별로 고릅니다.'
    if data.get('retry_index'):
        return '정확한 기준을 잡기 위해 같은 구간을 다시 측정합니다.'
    if stage=='직선' and data.get('sweep') in (1,2,3,4,5,6,7,8) and data.get('axis') in ('X','Y'):
        if data['sweep']=={1260:8,1380:8,1500:5,1800:8,2100:8,2400:8}.get(data.get('estimated_seconds'),6):
            return '선정한 감도로 다시 측정해 결과가 일정한지 확인합니다.'
        return 'SGT +%d · %s축의 속도별 부하를 비교합니다.'%(data['sweep'],data['axis'])
    if stage=='직선':
        parts=data.get('message','').split()
        if len(parts)>1 and parts[1] in ('X','Y'):
            return parts[1]+'축을 왕복하며 속도별 정상 부하를 측정합니다.'
    return PURPOSE.get(stage, '모터 부하를 측정할 수 있도록 장치 상태를 확인합니다.')

START_STYLE=b"""
button.xy-start {
    background-image:none; background-color:#f4f5f6; color:#101215;
    border:2px solid #ffffff; border-radius:9px;
    box-shadow:none; padding:0; transition:none; opacity:1;
}
button.xy-start label {
    color:#101215; font-size:20px; font-weight:700; text-shadow:none; opacity:1;
}
button.xy-start:active {
    background-color:#515962; border-color:#ffffff;
    box-shadow:inset 0 3px 5px rgba(0,0,0,0.45);
}
button.xy-start:active label { color:#ffffff; }
button.xy-start:disabled {
    background-color:#252629; border-color:#404247; box-shadow:none; opacity:1;
}
button.xy-start:disabled label { color:#a3a7ac; font-weight:400; }
"""

class Panel(ScreenPanel):
    def __init__(self, screen, title=None):
        super().__init__(screen,title or TITLE)
        self.flow=Flow(local, read_guard)
        self.busy=False
        self.report_tab=self.report_page=0
        self.waiting=False
        self.timer=None
        self.generation=0
        self.live=False
        self.last_view=None
        self.poll_ticks=0
        self.pending=None
        self.root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,hexpand=True,vexpand=True)
        self.content.add(self.root)

    def activate(self):
        self.live=True
        self.report_tab=0
        self.report_page=0
        self.poll_ticks=0
        self.last_view=None
        self.pending=None
        self.waiting=False
        self.flow=Flow(local,read_guard)
        self.flow.state='loading'
        self.redraw()
        self.dispatch('status')
        if not self.timer:
            self.timer=GLib.timeout_add(1000,self.tick)

    def deactivate(self):
        self.live=False
        self.generation+=1
        self.pending=None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer=None

    def tick(self):
        self.poll_ticks+=1
        if not self.live or self.busy or self.flow.details in ('confirm_unlock','unlock_result'):return True
        if self.flow.state not in ACTIVE|STOPPING and self.flow.guard.get('state') in ('monitoring','observe_only'):
            if self.poll_ticks>=3:self.dispatch('guard_refresh')
            return True
        if self.flow.state=='locked' or self.flow.guard.get('state')=='locked':
            if self.poll_ticks>=2 or self.flow.state in ACTIVE:self.dispatch('status')
            return True
        if self.busy or not self.live:return True
        if self.flow.details in ('confirm_unlock','unlock_result'):return True
        if self.flow.state in ACTIVE|STOPPING:
            self.dispatch('status')
        elif self.flow.details or self.flow.state in DONE:
            if self.poll_ticks>=2:self.dispatch('guard_refresh')
        elif self.flow.state in ('ready','blocked','idle','disabled','unknown','park_required','locked') and self.poll_ticks>=5:
            self.dispatch('status')
        return True

    def _feedback(self,action,button):
        if button is None:return
        text={'start':'시작 조건 확인 중…','stop':'중지 요청 중…','confirm_unlock':'잠금 상태 확인 중…',
              'status':'상태 확인 중…'}.get(action,'검사 준비 중…')
        button.set_label(text)
        self.root.set_sensitive(False)
        self.last_view=None

    def dispatch(self,action,button=None):
        if not self.live or getattr(self,'waiting',False):return
        f=self.flow
        if action in TOOLS or action in ('focus','ask','continue','ask_unlock'):
            f.act(action)
            self.last_view=None
            self.redraw()
            return
        if action in ('guard','report','metrics','summary','back'):
            if f.state in ACTIVE|STOPPING:return
            if action=='report':
                self.report_tab=self.report_page=0
            f.details={'guard':True,'report':'report','metrics':'metrics'}.get(action,False)
            self.redraw()
            button=None
            if f.details in (True,'metrics','report'):
                action='guard_refresh'
            elif not f.details and f.state not in DONE:
                if self.busy:return
                action='status'
            else:return
        interactive=button is not None
        if interactive:
            self._feedback(action,button)
            self.waiting=True
        if self.busy:
            if interactive:
                self.pending=action
            return
        self._run(action,interactive)

    def _run(self,action,interactive):
        self.busy=True
        self.poll_ticks=0
        generation=self.generation
        work_flow=copy(self.flow)
        def visible():
            return self.live and generation==self.generation
        def work():
            try:
                if visible():work_flow.act(action,visible)
            except Exception:
                work_flow.state='unknown'
                work_flow.details=False
                work_flow.intent=None
                work_flow.data={'message':'통신 상태와 실제 동작 여부를 확인하세요.'}
            GLib.idle_add(self._finish,work_flow,action,generation,interactive)
        Thread(target=work,daemon=True).start()

    def _finish(self,result,action,generation,interactive):
        self.busy=False
        if not self.live:return False
        pending,self.pending=self.pending,None
        if generation!=self.generation:
            self.waiting=False
            self._run('status',False)
            return False
        if pending and self.waiting and not interactive:
            # The action itself revalidates against a fresh status. Never retarget a tap.
            if action=='status' and (result.state!=self.flow.state or result.tool!=self.flow.tool or
                    result.mounted!=self.flow.mounted or result.data.get('_lock_id')!=self.flow.data.get('_lock_id')):
                self.waiting=False
                result.details=False
                self.flow=result
                return self.redraw()
            self._run(pending,True)
            return False
        if action=='guard_refresh':
            self.flow.guard=result.guard
        else:
            if not interactive:
                current=self.flow
                if result.state in ACTIVE and current.state in ACTIVE:
                    result.intent=current.intent
                if result.state not in ACTIVE|STOPPING and result.state==current.state:
                    result.details=current.details
                    if result.details=='confirm_unlock' and result.data.get('_lock_id')!=current.data.get('_lock_id'):
                        result.details=False
                    if result.choose_tool and result.tool==current.tool and result.mounted==current.mounted:
                        result.selected=current.selected if current.selected in result.available else None
            self.flow=result
        self.waiting=False
        self.redraw()
        if pending:self._run(pending,False)
        return False

    def show_records(self,tab,page=0):
        if not self.live or self.flow.details!='report':return
        self.report_tab,self.report_page=tab,page
        self.last_view=None
        self.scroll_page=None
        self.redraw()

    def redraw(self):
        if not self.live:return False
        self.root.set_sensitive(True)
        view=self.flow.screen_view()
        data=self.flow.data
        percent=data.get('progress',0)
        active=self.flow.state in ACTIVE and not self.flow.intent and not data.get('recovery_token')
        hint=self.flow.start_hint() if any(action=='start' for action,_ in view[3]) else ''
        signature=(view,active,self.flow.can_start,self.flow.available,self.flow.selected,hint)
        if signature==self.last_view:
            if active:self.update_summary(percent)
            return False
        self.last_view=signature
        saved_y=0
        if self.flow.details and self.flow.details==getattr(self,'scroll_page',None) and getattr(self,'metrics_scroll',None) is not None:
            saved_y=self.metrics_scroll.get_vadjustment().get_value()
        self.metrics_scroll=None
        for child in self.root.get_children():child.destroy()
        title,note,lines,buttons=view
        def label(text,size=16):
            import builtins
            translate = getattr(builtins, '_', lambda value: value)
            text = '\n'.join(translate(line) for line in text.split('\n'))
            w=Gtk.Label(xalign=0,hexpand=True)
            w.set_line_wrap(True)
            w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            w.set_width_chars(1)
            w.set_markup('<span size="%d">%s</span>'%(size*768,GLib.markup_escape_text(text)))
            w.set_margin_start(12);w.set_margin_end(12)
            w.set_margin_top(8);w.set_margin_bottom(8)
            return w
        def card(text,size,caption=None):
            box=Gtk.EventBox()
            box.get_style_context().add_class('d3-group')
            stack=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
            if caption:
                heading=label(caption,14)
                heading.set_opacity(.78)
                heading.set_margin_bottom(0)
                stack.pack_start(heading,False,False,0)
            stack.pack_start(label(text,size),False,False,0)
            box.add(stack)
            self.root.pack_start(box,False,False,0)
        def panel_box(parent):
            frame=Gtk.EventBox()
            frame.get_style_context().add_class('d3-group')
            content=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
            frame.add(content)
            parent.pack_start(frame,False,True,0)
            return content

        def row(parent,left,right,size=17):
            h=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=0)
            key=label(left,15)
            key.set_opacity(.76)
            key.set_hexpand(False)
            key.set_size_request(106,-1)
            value=label(right,size)
            value.set_xalign(1)
            value.set_justify(Gtk.Justification.RIGHT)
            if ready or done or self.flow.details is True:
                h.set_size_request(-1,40 if ready and self.flow.choose_tool else 46 if self.flow.details is True else 52)
            h.pack_start(key,False,True,0)
            h.pack_start(value,True,True,0)
            parent.pack_start(h,False,True,0)

        def axis_pair(parent,values):
            pair=Gtk.Box(homogeneous=True,spacing=8)
            for axis,value in zip('XY',values):
                stack=panel_box(pair)
                key=label(axis+'축 감도  ·  SGT',15)
                key.set_margin_top(16)
                key.set_xalign(.5)
                key.set_opacity(.78)
                key.set_margin_bottom(0)
                number=label(value,30)
                number.set_xalign(.5)
                number.set_margin_top(4)
                number.set_margin_bottom(14)
                stack.pack_start(key,False,True,0)
                stack.pack_start(number,False,True,0)
            parent.pack_start(pair,False,True,0)

        done=not self.flow.details and self.flow.state in DONE and title=='보정 완료'
        ready=self.flow.ready and not self.flow.details
        if self.flow.state=='loading':
            group=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14,valign=Gtk.Align.CENTER)
            spin=Gtk.Spinner()
            spin.set_size_request(32,32)
            spin.start()
            group.pack_start(spin,False,False,0)
            msg=label('보정 상태를 확인하고 있습니다',18)
            msg.set_xalign(.5)
            group.pack_start(msg,False,False,0)
            self.root.pack_start(group,True,True,0)
            self.root.show_all()
            return False
        if active:
            summary=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,valign=Gtk.Align.CENTER)
            if not lines:
                try:
                    from gi.repository import GdkPixbuf
                    loader=GdkPixbuf.PixbufLoader.new_with_type('svg')
                    loader.write(MOTOR_SVG.encode())
                    loader.close()
                    summary.pack_start(Gtk.Image.new_from_pixbuf(loader.get_pixbuf()),False,False,0)
                except ImportError:
                    pass
                except GLib.Error:
                    pass
            heading=label('구동 집중 검사 중' if data.get('focus') else 'XY 모터 보정 중',22)
            heading.set_xalign(.5)
            summary.pack_start(heading,False,False,0)
            self.percentage=label('',48)
            self.percentage.set_xalign(.5)
            summary.pack_start(self.percentage,False,False,0)
            self.gauge=Gtk.ProgressBar(show_text=False)
            self.gauge.set_margin_start(26)
            self.gauge.set_margin_end(26)
            self.gauge.set_margin_bottom(0)
            summary.pack_start(self.gauge,False,False,0)
            self.caption=label('',17)
            self.caption.set_xalign(.5)
            self.caption.set_justify(Gtk.Justification.CENTER)
            self.caption.set_margin_bottom(12)
            self.caption.set_opacity(.90)
            self.caption_text=None
            summary.pack_start(self.caption,False,False,0)
            self.update_summary(percent)
            box=Gtk.EventBox()
            box.get_style_context().add_class('d3-group')
            box.add(summary)
            self.root.pack_start(box,True,True,0)
        else:
            caption=('이동 잠금' if self.flow.details in ('confirm_unlock','unlock_result') else '집중 검사' if self.flow.details=='focus' or self.flow.state=='focus_done' else '보정 기록' if self.flow.details=='report' else '실시간 출력 감시' if self.flow.details else
                     '현재 보정 상태' if self.flow.ready else '측정 결과' if self.flow.state in DONE else '모터 부하 측정')
            if self.flow.details=='metrics':caption='실시간 출력 감시'
            if self.flow.intent:caption='중지 확인'
            if ready or done:
                top=panel_box(self.root)
                row(top,caption,title,21)
            else:
                card(title,21,caption)
        if ready and self.flow.choose_tool:
            strip=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,homogeneous=True,spacing=6)
            for tool in TOOLS:
                item=Gtk.ToggleButton(label=tool)
                item.set_size_request(-1,54)
                item.set_sensitive(tool in self.flow.available)
                item.set_active(self.flow.selected==tool)
                item.connect('clicked',lambda _,t=tool:self.dispatch(t))
                strip.pack_start(item,True,True,0)
            self.root.pack_start(strip,False,False,0)
        if self.flow.details=='report' and title=='보정 상세':
            focus=data.get('_focus') or []
            if focus and lines[-len(focus):]==focus:lines=lines[:-len(focus)]
            groups=[[],[],[],list(focus)]
            for entry in lines:
                idx=(1 if entry.startswith(('X축 감도 비교','Y축 감도 비교','저장된 후보')) else
                     2 if entry.startswith('보정 이력') else 0)
                groups[idx].append(entry)
            tabs=Gtk.Box(homogeneous=True,spacing=6)
            for i,name in enumerate(('검사 결과','축별 점수','보정 이력','집중 검사')):
                tab=Gtk.ToggleButton(label=name)
                tab.set_active(i==self.report_tab)
                tab.set_size_request(-1,48)
                tab.connect('clicked',lambda w,t=i:self.show_records(t))
                tabs.pack_start(tab,True,True,0)
            self.root.pack_start(tabs,False,False,0)
            entries=groups[self.report_tab]
            note=['검증에서 제외된 구간과 관찰 기록을 확인하세요.',
                  ('이전 저장 기준의 점수입니다.' if data.get('_report',{}).get('outcome') in ('held','stopped','error') and self.flow.state not in DONE else '점수가 높을수록 측정값이 안정적입니다.'),
                  '최근 보정 기록을 표시합니다.','경로별 측정값과 반복 편차를 확인하세요.'][self.report_tab]
            limit=1 if self.report_tab==1 else 6
            pages=max(1,(len(entries)+limit-1)//limit)
            self.report_page=min(self.report_page,pages-1)
            start=self.report_page*limit
            lines=entries[start:start+limit] or ['저장된 기록이 없습니다.']
            if pages>1:
                pager=Gtk.Box(homogeneous=True,spacing=6)
                for direction in (-1,0,1):
                    if not direction:
                        item=Gtk.Label(label=f'{self.report_page+1} / {pages}')
                    else:
                        item=Gtk.Button(label='이전' if direction<0 else '다음')
                        item.set_size_request(-1,44)
                        item.set_sensitive(0<=self.report_page+direction<pages)
                        item.connect('clicked',lambda w,d=direction:self.show_records(self.report_tab,self.report_page+d))
                    pager.pack_start(item,True,True,0)
                self.root.pack_start(pager,False,False,0)
        scroll=Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(80)
        details=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,hexpand=True)
        details.set_valign(Gtk.Align.START)
        if done:
            d=self.flow.data
            g=d['groups']
            values=settings(g['SGT']).split('/')
            axis_pair(details,['+'+v.split()[-1] for v in values])
            results=panel_box(details)
            row(results,'저장 상태',lines[1].partition('\n')[2])
            row(results,'적용 상태',lines[2].partition('\n')[2])
            counts=panel_box(details)
            row(counts,'직선 검증',f"{g['검증 구간']} / {d.get('expected_groups',24)} 구간")
            if d.get('complex_paths') is not None:
                row(counts,'복합 경로',f"{d['complex_paths']} / 8 종류")
            row(counts,'재측정',str(d.get('retry_count','—'))+' 구간')
            lines=[v for v in lines[3:] if not v.startswith('재측정 ·')]
        elif ready:
            estimate=next((v.partition('\n')[2] for v in lines if v.startswith('예상 시간\n')),'—')
            g=self.flow.guard
            saved=settings(g.get('sgt'))
            if self.flow.application() in ('보정 적용됨','T1만 적용됨'):
                if self.flow.choose_tool:
                    row(panel_box(details),'적용 감도',saved)
                else:
                    axis_pair(details,['+'+v.split()[-1] for v in saved.split('/')])
            row(panel_box(details),'예상 시간',estimate,19)
            lines=[v for v in lines if not v.startswith('예상 시간\n')]
            lines.sort(key=lambda v:0 if v.startswith('다음 단계') else 1)
        if self.flow.details is True and not self.flow.locked and len(lines)>1:
            overview=panel_box(details)
            for field in lines[1].split('\n'):
                name,sep,value=field.partition(' · ')
                if sep:row(overview,name,value)
                else:overview.pack_start(label(field,17),False,True,0)
            recent=panel_box(details)
            for key,name in [('dock_events','교체 중 접촉 의심'),('trend_events','부하 증가'),('suspicions','이상 의심')]:
                if key in self.flow.guard:
                    row(recent,name,str(self.flow.guard[key])+'건')
            lines=[lines[0]]+[v for v in lines[2:] if not v.startswith(('재시작 이후','이전 기록 포함'))]
            if 'dock_events' in self.flow.guard:lines.append('누적 기록은 재시작 이후의 값입니다.')
        for text in lines:
            stack=panel_box(details)
            head,sep,body=text.partition('\n')
            if sep and (ready or self.flow.details or done):
                heading=label(head,16)
                heading.set_opacity(.78)
                heading.set_margin_bottom(0)
                stack.pack_start(heading,False,False,0)
                if self.flow.details=='report' and head in ('X축 감도 비교','Y축 감도 비교'):
                    for score in body.splitlines():
                        left,_,right=score.partition('    ')
                        row(stack,left,right,16)
                else:
                    stack.pack_start(label(body,17),False,False,0)
            else:
                stack.pack_start(label(text,17),False,False,0)
        scroll.add(details)
        if self.flow.intent=='stop' and not lines:
            scroll.destroy()
            message=label(note.replace('취소합니다. ', '취소합니다.\n').replace('있으며 ', '있으며\n'),18)
            message.set_xalign(.5)
            message.set_justify(Gtk.Justification.CENTER)
            message.set_valign(Gtk.Align.CENTER)
            self.root.pack_start(message,True,True,0)
            note=''
        elif lines or not active:
            self.root.pack_start(scroll,True,True,0)
        if note:card(note,16,'시작 전 확인' if self.flow.ready and not self.flow.details else '안내')
        auxiliary=None
        if len(buttons)>1 and not active and not self.flow.intent:
            auxiliary=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,homogeneous=True,spacing=8)
            self.root.pack_start(auxiliary,False,False,0)
        action_css=Gtk.CssProvider()
        action_css.load_from_data(b"button.xy-action {padding:2px;margin:0;border-radius:8px;transition:none;} button.xy-action label {font-size:16px;} button.xy-action:active {background-image:none;background-color:#555;}")
        for action,text in buttons:
            button=Gtk.Button(label=text)
            button.set_size_request(-1,60)
            button.get_style_context().add_class('xy-action')
            for w in (button,button.get_child()):
                w.get_style_context().add_provider(action_css,Gtk.STYLE_PROVIDER_PRIORITY_USER+90)
            button.set_sensitive(action!='start' or self.flow.can_start)
            if action=='start':
                if hint:
                    reason=label('',16)
                    reason.set_xalign(.5)
                    reason.set_justify(Gtk.Justification.CENTER)
                    reason.set_margin_top(0)
                    reason.set_margin_bottom(0)
                    reason.set_markup('<span foreground="#ffca76" size="12288">%s</span>' %
                                      GLib.markup_escape_text(hint))
                    self.root.pack_start(reason,False,False,0)
                style=Gtk.CssProvider()
                style.load_from_data(START_STYLE)
                button.get_style_context().add_class('xy-start')
                for widget in (button,button.get_child()):
                    widget.get_style_context().add_provider(style,Gtk.STYLE_PROVIDER_PRIORITY_USER+100)
            button.connect('clicked',lambda w,a=action:self.dispatch(a,w))
            if auxiliary is not None and (action,text)!=buttons[-1]:
                auxiliary.pack_start(button,True,True,0)
            else:
                self.root.pack_start(button,False,False,0)
        self.scroll_page=self.flow.details
        if self.flow.details:
            self.metrics_scroll=scroll
            if saved_y:
                def restore_position(widget,allocation):
                    if self.metrics_scroll is widget:
                        widget.get_vadjustment().set_value(saved_y)
                    widget.disconnect(handler)
                handler=scroll.connect('size-allocate',restore_position)
        self.root.show_all()
        return False

    def update_summary(self,percent):
        self.percentage.set_markup('<span size="%d" weight="bold">%d%%</span>'%(48*768,int(percent)))
        self.gauge.set_fraction(percent/100)
        text=progress_caption(self.flow.data)
        if text!=self.caption_text:
            self.caption.set_markup('<span size="%d">%s</span>'%(17*768,GLib.markup_escape_text(text)))
            self.caption_text=text
