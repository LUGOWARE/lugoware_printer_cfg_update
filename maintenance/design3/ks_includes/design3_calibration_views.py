"""Compact read-only measurement displays; keep the original full-scan actions."""
from html import escape
from gi.repository import Gtk,GLib,Pango
from ks_includes.design3_geometry import dimensions
from ks_includes.design3_drawings import BedDiagram

def label(text='',expand=True):
    w=Gtk.Label(label=text,xalign=0,hexpand=expand)
    w.set_width_chars(1);w.set_max_width_chars(26)
    w.set_line_wrap(True);w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    w.set_lines(3);w.set_ellipsize(Pango.EllipsizeMode.END)
    return w

def level(p):
    import math
    import gi
    gi.require_version('PangoCairo','1.0')
    from gi.repository import Gdk, PangoCairo
    from ks_includes.design3_details import compact,detach,replace
    from ks_includes.design3_geometry import draw_plate
    lang=p._screen._config.get_main_config().get('language','en')
    words={
     'ko':'좌측 앞|우측 앞|우측 뒤|좌측 뒤|뒤쪽|앞쪽 · 사용자|기준|정상|오른쪽으로|왼쪽으로|나사 {}곳 조정 필요|수평 조정 완료|베드 수평 확인|Z값 보기|조정 안내|6분 미만 정상|나사 머리를 정면에서 보고 돌리세요.|다음 위치|측정 대기|베드 위의 출력물을 치워 주세요.|측정 실패|측정 중|측정값 확인 필요|시간|분|조정 불필요|기준 나사는 돌리지 마세요.',
     'en':'Front left|Front right|Rear right|Rear left|Rear|Front · operator|Base|OK|Clockwise|Counterclockwise|Adjust: {}|Bed level|Check bed level|Z values|Guide|OK below 6 min|Face the screw head when turning.|Next point|Waiting|Clear the bed before measuring.|Scan failed|Measuring|Check readings| h| min|No adjustment needed|Do not turn the reference screw.',
     'jp':'左前|右前|右奥|左奥|奥|手前|基準|正常|時計回り|反時計回り|{}か所の調整が必要|調整完了|水平を確認|Z値表示|調整手順|6分未満は正常|ねじの頭を正面から見て回してください。|次の位置|測定待ち|ベッドの上を空にしてください。|測定失敗|測定中|測定値を確認|時間|分|調整不要|基準ねじは回さないでください。',
     'zh_CN':'左前|右前|右后|左后|后方|前方 · 操作侧|基准|正常|顺时针|逆时针|需要调整 {} 处|调平完成|检查热床水平|查看 Z 值|调整说明|小于6分为正常|请正对螺丝头旋转。|下一处|等待测量|请清空热床。|测量失败|测量中|检查测量值|小时|分|无需调整|请勿转动基准螺丝。',
     'es':'Delante izq.|Delante der.|Detrás der.|Detrás izq.|Detrás|Frente · usuario|Base|Bien|Sentido horario|Sentido antihorario|Ajustar: {}|Cama nivelada|Nivel de cama|Valores Z|Guía|Bien si < 6 min|Gira mirando de frente la cabeza del tornillo.|Siguiente|En espera|Despeja la cama antes de medir.|Medición fallida|Midiendo|Revisa los datos| h| min|Sin ajuste|No gires el tornillo de referencia.'}
    t=words.get(lang,words['en']).split('|')
    keys=('fl','fr','br','bl')
    white='eeeeee';gray='c0c0c0';gold='ffca77';green='86dfb0'
    root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=7)
    view=Gtk.DrawingArea(hexpand=True,vexpand=True)
    view.set_size_request(-1,420)
    root.pack_start(view,True,True,0)
    actions=Gtk.Box(homogeneous=True,spacing=8)
    for key in ('dm','screws'):
        if key in p.buttons:
            btn=detach(p.buttons[key])
            if key=='dm':btn.set_label(_('Disable Motors'))
            compact(p,btn,height=60)
            from ks_includes.KlippyGtk import find_widget
            title=find_widget(btn,Gtk.Label).get_text()
            icon=btn.get_name()
            btn.remove(btn.get_child())
            pair=Gtk.Box(spacing=9,halign=Gtk.Align.CENTER,valign=Gtk.Align.CENTER)
            pair.pack_start(p._gtk.Image(icon,19,19),False,False,0)
            caption=Gtk.Label(label=title)
            css=Gtk.CssProvider()
            css.load_from_data(b"label {font-size:16px;font-weight:400;}")
            caption.get_style_context().add_provider(css,900)
            pair.pack_start(caption,False,False,0)
            btn.add(pair)
            actions.pack_start(btn,True,True,0)
    root.pack_end(actions,False,True,0)
    replace(p,root)
    size=dimensions(p._printer)
    rows={};active=[];hits=[]
    selected=None;detail=False;message=12
    import re,statistics
    probe=p._printer.get_config_section('probe') or {}
    count=max(1,int(probe.get('samples',1)))
    median=probe.get('samples_result','average')=='median'
    samples={};finished={};current=None
    pattern=re.compile(r'probe:? at\s+([-+.\d]+),\s*([-+.\d]+).*?\bz=([-+.\d]+)',re.I)
    def sample(line):
        nonlocal current
        if 'Probe samples exceed tolerance' in line:
            if current is not None:
                samples.pop(current,None);finished.pop(current,None)
                view.queue_draw()
            return
        match=pattern.search(line)
        if not match:return
        try:x,y,z=map(float,match.groups())
        except ValueError:return
        if not math.isfinite(z):return
        i=next((n for n,k in enumerate(keys) if p.screw_positions.get(k)
                and math.dist((x,y),p.screw_positions[k][:2])<.05),None)
        if i is None:return
        current=i
        if i in finished:
            samples.pop(i,None);finished.pop(i,None)
        values=samples.setdefault(i,[])
        values.append(z)
        if len(values)==count:
            finished[i]=statistics.median(values) if median else statistics.mean(values)
        view.queue_draw()
    def amount(m):
        h,r=divmod(m,60)
        return ' '.join(filter(None,[str(h)+t[23] if h else '',str(r)+t[24] if r or not h else '']))
    def read(state):
        nonlocal selected,detail,message
        if not state or ('results' not in state and not state.get('error')):return
        config=p._printer.get_config_section('screws_tilt_adjust')
        fresh={}
        for screw,r in (state.get('results') or {}).items():
            if screw not in config:continue
            try:
                x,y=map(float,config[screw].split(','))
                i=next(i for i,k in enumerate(keys) if p.screw_positions.get(k) and
                       math.dist((x+p.x_offset,y+p.y_offset),p.screw_positions[k][:2])<.01)
                h,m=map(int,r['adjust'].split(':'))
                base=r['is_base'];sign=r['sign'];z=float(r['z'])
                if h<0 or m<0 or not math.isfinite(z) or (not base and sign not in ('CW','CCW')):continue
                fresh[i]=(h*60+m,sign,base,z)
            except (StopIteration,ValueError,TypeError,KeyError,AttributeError):continue
        if fresh:message=12
        if state.get('error'):fresh={};message=20
        elif not state['results']:message=21 if message==21 else 12
        elif len(fresh)!=4 or sum(bool(v[2]) for v in fresh.values())!=1:fresh={};message=22
        if rows==fresh and fresh:return
        rows.clear();rows.update(fresh)
        active[:]=[i for i in sorted(rows) if not rows[i][2] and rows[i][0]>=6]
        selected=active[0] if active else None
        detail=False;view.queue_draw()
    def paint(widget,c):
        hits.clear()
        w=widget.get_allocated_width();h=widget.get_allocated_height()
        if min(w,h)<2:return
        c.scale(w/400,h/600)
        def color(s):c.set_source_rgb(*(v/255 for v in bytes.fromhex(s)))
        def rect(x,y,a,b,col,r=9,border=None):
            c.new_sub_path()
            for j,(u,v) in enumerate(((x+a-r,y+r),(x+a-r,y+b-r),(x+r,y+b-r),(x+r,y+r))):
                c.arc(u,v,r,(j-1)*math.pi/2,j*math.pi/2)
            c.close_path();color(col);c.fill_preserve()
            if border:color(border);c.set_line_width(2);c.stroke()
            else:c.new_path()
        def text(s,x,y,sz=17,col=white,limit=390,bold=False):
            layout=widget.create_pango_layout(str(s))
            font=Pango.FontDescription('Sans Bold' if bold else 'Sans')
            font.set_absolute_size(sz*Pango.SCALE);layout.set_font_description(font)
            a,b=layout.get_pixel_size()
            c.save();c.translate(x,y);c.scale(min(1,limit/max(a,1)),1)
            c.move_to(-a/2,-b/2);color(col);PangoCairo.show_layout(c,layout);c.restore()
        def hit(x,y,a,b,key):hits.append((x,y,x+a,y+b,key))
        def status(i):
            if not rows and message==21:
                if i in finished:return '✓  Z %.3f mm'%finished[i],green
                if i==current:return f'{t[21]}  {len(samples.get(i,()))}/{count}',gold
                return t[18],gray
            if i not in rows:return t[18 if message==12 else message],gray
            m,sign,base,z=rows[i]
            if base:return t[6],white
            if m<6:return '✓ '+t[7],green
            return ('↻ ' if sign=='CW' else '↺ ')+amount(m),gold
        if not rows:
            rect(1,2,398,44,'252525')
            title=f'{t[21]}   {len(finished)} / 4' if message==21 else t[message]
            text(title,200,24,20,white,370,True)
        else:
            text(t[10].format(len(active)) if active else t[11],128,24,20,gold if active else green,245,True)
        if rows:
            rect(268,2,130,44,'323232');text(t[14 if detail else 13],333,24,16,white,117);hit(268,2,130,44,'toggle')
        rect(1,54,398,233,'1e1e1e')
        text(t[4],200,70,14,gray);text(t[5],200,271,14,gray)
        width=min(371,304*size[0]/size[1])
        def point(x,y):return 200+(x-.5)*width*(.76+.24*y),88+160*y
        draw_plate(c,point)
        for i,(x,y) in enumerate(((103,218),(297,218),(290,120),(110,120))):
            val,col=status(i) if rows else (t[i],white)
            if not rows and message==21:
                if i in finished:val,col='✓ '+t[i],green
                elif current==i:col=gold
            chosen=selected==i and not detail
            if message==21 and i==current and i not in finished:chosen=True
            rect(x-78,y-24,156,48,'493821' if chosen and i in active else '262626',9,col if chosen or i in active else '767676')
            rect(x-68,y-14,28,28,col if i in active else '444444',14)
            text(i+1,x-54,y,16,'181818' if i in active else white,28,True)
            text(val,x+16,y,16,col,98,True)
            if rows:hit(x-78,y-24,156,48,i)
        if selected is None or detail:
            for i in range(4):
                y=298+i*66
                rect(1,y,398,59,'242424')
                text(str(i+1)+' · '+t[i],94,y+30,18,white,169)
                val,col=status(i)
                text(('Z   %.3f mm'%rows[i][3]) if detail else val,290,y+30,18,col,192)
                if rows:hit(1,y,398,59,i)
        else:
            i=selected;m,sign,base,z=rows[i]
            rect(1,298,398,258,'232323')
            text(str(i+1)+' · '+t[i],98,324,20,white,184,True)
            text('Z   %.3f mm'%z,302,324,16,gray,180)
            if i in active:
                cw=sign=='CW';start=-math.pi/2;end=start+(1 if cw else -1)*(m%60)*math.tau/60
                c.save();c.translate(96,417)
                def ring(r,width,col):
                    c.new_path();color(col);c.set_line_width(width);c.arc(0,0,r,0,math.tau);c.stroke()
                ring(66,9,'494949')
                if m>=60:ring(75,3,gold)
                color(gold);c.set_line_width(9)
                direction=1 if cw else -1
                sweep=abs(end-start)
                # End the center tip at the measured angle, including whole turns.
                if sweep:
                    (c.arc if cw else c.arc_negative)(0,0,66,start,end-direction*min(.14,sweep));c.stroke()
                c.save()
                c.rotate(end-direction*0.1136)
                c.scale(1,direction)
                c.move_to(65.575,7.48)
                c.line_to(55.575,-7.48)
                c.line_to(65.85,-4.5)
                c.line_to(75.575,-7.48)
                c.close_path()
                color(gold);c.fill()
                c.restore()
                for k in range(12):
                    a=start+k*math.tau/12
                    text(k or 12,49*math.cos(a),49*math.sin(a),14,white)
                color(gray);c.set_dash([3,3]);c.set_line_width(1);c.move_to(0,0);c.line_to(0,-38);c.stroke();c.set_dash([])
                color(gold);c.set_line_width(4);c.move_to(0,0);c.line_to(38*math.cos(end),38*math.sin(end));c.stroke()
                c.arc(0,0,5,0,math.tau);c.fill();c.restore()
                text(('↻ ' if cw else '↺ ')+t[8 if cw else 9],281,395,19,white,182,True)
                text(amount(m),281,440,28,gold,182,True)
            else:text(t[26 if base else 25],200,412,19,white if base else green,365)
            if active and (len(active)>1 or i not in active):
                nxt=active[(active.index(i)+1)%len(active)] if i in active else active[0]
                rect(15,502,370,44,'393939');text(t[17]+'   ·   '+str(nxt+1)+' '+t[nxt]+'   ›',200,524,16,white,330);hit(15,502,370,44,nxt)
            else:text(t[15],200,524,15,gray)
        if rows or message==12:
            text(t[16] if active and not detail else t[15] if rows else t[19],200,579,15,gray,366)
        elif message==21:
            rect(16,576,368,6,'393939',3)
            if finished:rect(16,576,92*len(finished),6,'86dfb0',3)
    def choose(widget,event):
        nonlocal selected,detail
        x=event.x*400/widget.get_allocated_width();y=event.y*600/widget.get_allocated_height()
        for a,b,d,e,key in hits:
            if a<=x<=d and b<=y<=e:
                if key=='toggle':detail=not detail
                else:selected=key;detail=False
                widget.queue_draw();return True
        return False
    view.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    view.connect('button-press-event',choose);view.connect('draw',paint)
    def measuring(*args):
        nonlocal selected,detail,message,current
        samples.clear();finished.clear();current=None
        rows.clear();active.clear();selected=None;detail=False;message=21
        view.queue_draw()
    if 'screws' in p.buttons:
        p.buttons['screws'].connect_after('clicked',measuring)
    original=p.process_update
    def update(action,data):
        nonlocal message
        original(action,data)
        if action=='notify_gcode_response' and message==21:
            for line in str(data).splitlines():
                if line.startswith('!!'):
                    message=20;view.queue_draw();break
                sample(line)
        if action=='notify_status_update' and 'screws_tilt_adjust' in data:read(data['screws_tilt_adjust'])
    p.process_update=update
    read(p._printer.get_stat('screws_tilt_adjust') or {})

def mesh(p):
    from ks_includes.design3_details import compact,detach,group,replace
    grid=p.labels['main_grid'];top=grid.get_child_at(0,0);profiles=grid.get_child_at(0,3)
    graph=p.labels['map'];graph.plate_dimensions=dimensions(p._printer)
    try:graph.probe_counts=tuple(int(v) for v in p._printer.get_config_section('bed_mesh')['probe_count'].split(','))
    except (ValueError,KeyError):graph.probe_counts=(5,5)
    graph.set_size_request(-1,270);graph.set_vexpand(False)
    root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
    for button in top.get_children():compact(p,button,height=48)
    root.pack_start(detach(top),False,True,0)
    root.pack_start(group(graph),False,True,0)
    info=label();root.pack_start(group(info),False,True,0)
    p.labels['profiles'].set_valign(Gtk.Align.START)
    if profiles:root.pack_start(detach(profiles),True,True,0)
    replace(p,root)
    p.labels['main_grid']=root
    original=p.update_graph
    def update(*args,**kwargs):
        original(*args,**kwargs)
        refresh()
    def refresh():
        values=[float(v) for row in (graph.bm or []) for v in row]
        x,y=graph.plate_dimensions
        text=f"{_('Bed Mesh')} · {x:g} × {y:g} mm"
        lang=p._screen._config.get_main_config().get('language','en').split('_')[0]
        names={'ko':'최저|최고|높이 차이','en':'Min|Max|Range','es':'Mín.|Máx.|Diferencia','jp':'最低|最高|高低差','zh':'最低|最高|高度差'}
        low,high,diff=names.get(lang,names['en']).split('|')
        if values:
            a,b=min(values),max(values)
            text+=f"\n{low} {a:.3f} mm    {high} {b:.3f} mm\n{diff}  {b-a:.3f} mm"
        info.set_max_width_chars(42)
        info.set_markup(f'<span size="12288">{escape(text)}</span>')
    p.update_graph=update;refresh()
