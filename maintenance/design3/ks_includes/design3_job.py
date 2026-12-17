"""Reparent live print widgets without replacing job state/actions."""
from gi.repository import Gtk, Pango
from ks_includes.KlippyGtk import find_widget

def bounded(p,widget,icon=None):
    widget.set_size_request(-1,-1);widget.set_hexpand(True);widget.set_vexpand(False)
    widget.set_halign(Gtk.Align.FILL)
    if isinstance(widget,Gtk.Button):
        if icon:widget.set_image(p._gtk.Image(icon,20,20))
        elif widget.get_image():
            name=widget.get_name()
            if name!='GtkButton':widget.set_image(p._gtk.Image(name,20,20))
        label=find_widget(widget,Gtk.Label)
        if label:
            from ks_includes.lugo_layout import format_button
            format_button(widget,2)
            label.set_width_chars(1);label.set_max_width_chars(14)
            label.set_line_wrap(True);label.set_lines(2);label.set_ellipsize(Pango.EllipsizeMode.END)
    elif isinstance(widget,Gtk.Label):
        from ks_includes.lugo_layout import wrap_label, _connect_fit
        wrap_label(widget,20,2);widget.set_xalign(0);widget.set_justify(Gtk.Justification.LEFT)
        _connect_fit(widget)
        widget.set_width_chars(1);widget.set_max_width_chars(20)
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    label = find_widget(widget,Gtk.Label) if isinstance(widget,Gtk.Button) else widget if isinstance(widget,Gtk.Label) else None
    if label is not None:
        from ks_includes.lugo_layout import single_line
        single_line(label)
    return widget

def detach(widget):
    if widget.get_parent(): widget.get_parent().remove(widget)
    return widget

def install(p):
    info=p.labels['info_grid']
    # Keep old containers alive while moving their connected child controls.
    # GTK destroys child signal/image state if an unparented container is finalized.
    p._d3_retained_layout=list(p.grid.get_children())+list(info.get_children())+list(p.status_grid.get_children())
    info.set_row_spacing(4);info.set_row_homogeneous(False)
    thumb=p.labels['thumbnail']
    thumb.set_hexpand(True);thumb.set_vexpand(False);thumb.set_size_request(-1,250)
    root=p.grid
    root.set_row_spacing(6);root.set_vexpand(True)
    head_row=p._head_status.get_parent()
    bottom=root.get_child_at(0,3)
    for w in root.get_children(): root.remove(w)
    for w in info.get_children(): info.remove(w)
    p.d3_thumb_overlay=Gtk.Overlay()
    p.d3_thumb_overlay.set_vexpand(True)
    p.d3_thumb_overlay.add(thumb)
    info.attach(p.d3_thumb_overlay,0,0,1,1)
    summary=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
    summary.set_margin_start(0);summary.set_margin_end(0)
    row=Gtk.Box(spacing=8)
    row.set_margin_start(0);row.set_margin_end(3)
    p.d3_job_state=Gtk.Label(xalign=0)
    p.d3_job_state.get_style_context().add_class('d3-job-state')
    row.pack_start(p.d3_job_state,False,False,0)
    p.labels['file'].set_width_chars(1);p.labels['file'].set_max_width_chars(26)
    row.pack_start(detach(p.labels['progress_text']),False,False,0)
    summary.pack_start(row,False,False,0)
    p.design3_progress=Gtk.ProgressBar()
    p.design3_progress.set_margin_start(0);p.design3_progress.set_margin_end(3)
    p.design3_progress.get_style_context().add_class('d3-print-progress')
    summary.pack_start(p.design3_progress,False,False,0)
    phase=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
    phase.get_style_context().add_class('d3-print-phase')
    lock=detach(p.buttons['trial_lock']);bounded(p,lock)
    lock.set_size_request(76,46)
    lock.set_valign(Gtk.Align.CENTER)
    lock_box=lock.get_child()
    lock_box.set_spacing(0)
    for child in lock_box.get_children():
        if isinstance(child,Gtk.Image):child.set_from_pixbuf(p._gtk.PixbufFromIcon("lock",20,20));lock.set_hexpand(False);lock.set_no_show_all(False)
    
    times=Gtk.Box(homogeneous=False,spacing=8)
    p.d3_times={}
    for key in ('elapsed','left'):
        card=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,valign=Gtk.Align.CENTER)
        caption=Gtk.Label(label=(_('Elapsed:') if key=='elapsed' else _('Left:')).rstrip(':'),xalign=0)
        bounded(p,caption);caption.get_style_context().add_class('d3-caption')
        caption.set_xalign(.5)
        value=Gtk.Label(xalign=0);bounded(p,value);value.get_style_context().add_class('d3-reading')
        value.set_xalign(.5);value.set_justify(Gtk.Justification.CENTER)
        card.pack_start(caption,False,True,0);card.pack_start(value,False,True,0)
        p.d3_times[key]=value
        if key=='elapsed':card.set_size_request(112,-1)
        times.pack_start(card,key=='left',True,0)
    phase.pack_start(times,True,True,0)
    p.d3_header_lock=lock
    lock.get_style_context().add_class('d3-print-header-lock')
    p.d3_row_sizes=Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
    p.d3_row_sizes.add_widget(phase)
    phase.set_size_request(-1,68)

    info.attach(summary,0,1,1,1)
    status=p.status_grid
    status.set_margin_top(2)
    for child in status.get_children():status.remove(child)
    status.set_row_homogeneous(False)
    status.set_column_spacing(4)
    for b in p.labels['temp_grid'].get_children():bounded(p,b)
    status.attach(detach(p.labels['temp_grid']),0,0,3,1)
    status.attach(bounded(p,detach(p.labels['layer'])),0,1,1,1)
    status.attach(bounded(p,detach(p._toolchange_label)),1,1,2,1)
    p._head_status.set_width_chars(1);p._head_status.set_max_width_chars(30)
    p._head_status.set_ellipsize(Pango.EllipsizeMode.END)
    status.attach(detach(head_row),0,2,3,1)
    for col,key in enumerate(('speed','fan')):
        # Event box consumes input; native label/status updates still work.
        cover=Gtk.EventBox();cover.set_visible_window(False);cover.set_above_child(True)
        b=bounded(p,detach(p.buttons[key]),'speed+' if key=='speed' else 'fan')
        b.get_style_context().add_class('d3-stat')
        cover.add(b);status.attach(cover,col,3,1,1)
    adjust=p._gtk.Button('fine-tune',_('Adjust'),scale=.45)
    adjust.connect('clicked',lambda w:p._screen.show_panel('design3_print_menu',title=_('Fine Tuning')))
    p.buttons['design3_adjust']=adjust
    status.attach(adjust,2,3,1,1)
    bounded(p,adjust,'fine-tune')
    # Fixed three-column information rows; old controls still receive native updates.
    p._d3_old_status=list(status.get_children())
    for child in p._d3_old_status:status.remove(child)
    p.d3_readouts={}
    bands=[]
    for row_number in range(3):
        band=Gtk.Grid(column_homogeneous=True,column_spacing=8)
        band.get_style_context().add_class('d3-print-band')
        p.d3_row_sizes.add_widget(band)
        band.set_valign(Gtk.Align.CENTER)
        band.set_size_request(-1,68)
        status.attach(band,0,row_number if row_number<2 else 3,3,1);bands.append(band)
    status.attach(phase,0,2,3,1)
    def cell(caption,widget,col,row,icon=None):
        box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=3,valign=Gtk.Align.CENTER,vexpand=True)
        caption = 'Bloque boquilla' if row == 0 and caption == 'Bloque de boquilla' else caption
        title=Gtk.Label(label=caption,xalign=0);title.get_style_context().add_class('d3-caption')
        title.set_width_chars(1);title.set_max_width_chars(18)
        title.set_line_wrap(True);title.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        title.set_lines(2);title.set_ellipsize(Pango.EllipsizeMode.END)
        from ks_includes.lugo_layout import single_line
        single_line(title)
        heading=Gtk.Box(spacing=5,halign=Gtk.Align.CENTER)
        if icon:heading.pack_start(p._gtk.Image(icon,14,14),False,False,0)
        title.set_xalign(.5)
        heading.pack_start(title,False,False,0)
        box.pack_start(heading,False,True,0);box.pack_start(detach(widget),False,True,0)
        if row == 0 and isinstance(widget, Gtk.Button):
            from gi.repository import Gdk
            hit = Gtk.EventBox(hexpand=True, vexpand=True)
            hit.set_above_child(True)
            hit.get_style_context().add_class('d3-temperature-hit')
            hit.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            hit.add(box)
            def press(area, event):
                if event.button != 1: return False
                area._d3_pressed = True
                area.get_style_context().add_class('d3-temperature-pressed')
                return True
            def release(area, event):
                pressed = getattr(area, '_d3_pressed', False)
                area._d3_pressed = False
                area.get_style_context().remove_class('d3-temperature-pressed')
                if pressed and event.button == 1 and 0 <= event.x < area.get_allocated_width() and 0 <= event.y < area.get_allocated_height() and widget.get_sensitive():
                    widget.clicked()
                return True
            def leave(area, event):
                area._d3_pressed = False
                area.get_style_context().remove_class('d3-temperature-pressed')
                return False
            hit.connect('button-press-event', press)
            hit.connect('button-release-event', release)
            hit.connect('leave-notify-event', leave)
            bands[row].attach(hit,col,0,1,1)
        else:
            bands[row].attach(box,col,0,1,1)
    extruder=p.buttons['extruder'].get(p.current_extruder)
    if extruder:
        extruder.set_image(None);extruder.get_style_context().add_class('d3-temperature-reading')
        cell(_('Nozzle block') if p._printer.get_config_section('heater_generic Toolhead') else _('Hotend'),bounded(p,extruder),0,0,'d3-extruder')
    bed=p.buttons['heater'].get('heater_bed')
    if bed:
        bed.set_image(None);bed.get_style_context().add_class('d3-temperature-reading')
        cell(_('Bed'),bounded(p,bed),1,0,'d3-bed')
    auxiliary = p._printer.get_config_section('heater_generic Toolhead')
    hotend = p.buttons['heater'].get('heater_generic Toolhead')
    if auxiliary and hotend:
        bands[0].get_style_context().add_class('d3-aux-temperature-band')
        hotend.set_image(None)
        hotend.get_style_context().add_class('d3-temperature-reading')
        cell(_('Hotend'),bounded(p,hotend),2,0,'d3-extruder')
    for key,caption,col,row in [('tool',_('Current tool'),0,1),('layer',_('Layer'),1,1),('changes',_('Tool changes'),2,1),('speed',_('Speed'),0,2),('fan',_('Fan'),1,2)]:
        value=Gtk.Label(label='—',xalign=0);bounded(p,value);p.d3_readouts[key]=value
        value.get_style_context().add_class('d3-reading')
        cell(caption,value,col,row)
    # Two equally sized temperature columns, followed by three-column job rows.
    thermal=bands[0]
    thermal.set_column_homogeneous(True)
    exclude=p._gtk.Button('d3-exclude',_('Exclude Object'),scale=.45,position=Gtk.PositionType.LEFT)
    exclude.connect('clicked',lambda w:p._screen.show_panel('exclude'))
    p.buttons['design3_exclude']=exclude
    bounded(p,exclude,'d3-exclude')
    # Only the thumbnail absorbs spare height. Button margins add 2 px below the last band.
    status.set_vexpand(False)
    status.set_row_spacing(8)
    for band in bands:
        band.set_vexpand(False)
    original=p.process_update
    def update(action,data):
        original(action,data)
        sync(p)
    p.process_update=update
    sync(p)
    info.attach(status,0,3,1,1)
    root.attach(info,0,0,1,1)
    root.attach(bottom,0,1,1,1)
    info.set_vexpand(True);bottom.set_vexpand(False)
    settings=p._gtk.Button('settings',_('Settings'),position=Gtk.PositionType.TOP)
    settings.connect('clicked',lambda w:p._screen.show_panel('design3_print_settings',title=_('Settings')))
    p.buttons['design3_settings']=settings

def sync(p):
    import re
    p.d3_job_state.set_text({'printing':_('Printing')+'…','paused':_('Paused'),'cancelled':_('Cancelled'),'complete':_('Complete'),'cancelling':_('Cancelling')}.get(p.state,_('Job Status')))
    if getattr(p._screen.base_panel,'current_panel',None) is p:
        from ks_includes.design3_print_header import update
        update(p._screen.base_panel,p)
        p._screen.base_panel.update_action_bar()
    p.d3_times['elapsed'].set_text(p.labels['duration'].get_text())
    p.d3_times['left'].set_text(p.labels['time_left'].get_text())
    p.buttons['design3_exclude'].set_sensitive(bool(p._printer.get_stat('exclude_object','objects')))
    # Gtk.Button may rebuild its internal label after live status updates.
    # Reapply text bounds so long elapsed times/three-digit temperatures cannot widen the screen.
    live=list(p.buttons['extruder'].values())+list(p.buttons['heater'].values())+[p.buttons['elapsed'],p.buttons['left']]
    for button in live:
        label=find_widget(button,Gtk.Label)
        if label:
            label.set_width_chars(1);label.set_max_width_chars(16)
            label.set_size_request(-1,-1)
            label.set_line_wrap(True);label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_lines(2);label.set_ellipsize(Pango.EllipsizeMode.END)
    # Temperature and power occupy separate lines; never append power to the
    # current/target line, which must fit one equal-width column.
    for dev,button in [(p.current_extruder,p.buttons['extruder'].get(p.current_extruder)),('heater_bed',p.buttons['heater'].get('heater_bed')),('heater_generic Toolhead',p.buttons['heater'].get('heater_generic Toolhead'))]:
        if button is None:continue
        data=p._printer.get_stat(dev) or {}
        value=f"{float(data.get('temperature') or 0):.0f}°C / {float(data.get('target') or 0):.0f}°C"
        power=data.get('power')

        label=find_widget(button,Gtk.Label)
        label.set_text(value);label.set_xalign(.5);label.set_justify(Gtk.Justification.CENTER)
        label.set_width_chars(1);label.set_max_width_chars(16);label.set_lines(1);label.set_line_wrap(False)
    p.design3_progress.set_fraction(max(0,min(1,p.progress)))
    state = p._printer.get_stat('gcode_macro TOOL_STATE') or {}
    mounted = p._printer.get_stat('filament_switch_sensor toolhead_sensor', 'filament_detected')
    slot = state.get('active_tool', -1)
    fast = p._printer.get_stat('fast_cancel') or {}
    if slot not in range(4) and fast.get('phase') in ('docking', 'priming', 'docked'):
        slot = fast.get('tool')
    if mounted is False:
        tool = _('Not mounted')
    elif mounted is True and isinstance(slot, int) and slot in range(4):
        tool = f'T{slot + 1}'
    else:
        tool = '—'
    p.d3_readouts['tool'].set_text(tool)
    layer_info=p._printer.get_stat('print_stats','info') or {}
    current=layer_info.get('current_layer')
    total=layer_info.get('total_layer') or p.file_metadata.get('layer_count')
    layer=f'{current if current is not None else "—"} / {total}' if total else p.labels['layer'].get_text()
    p.d3_readouts['layer'].set_text(layer)
    caption=find_widget(p._toolchange_label,Gtk.Label)
    match=re.search(r'\d+\s*/\s*[\d…]+',caption.get_text() if caption else '')
    p.d3_readouts['changes'].set_text(match.group(0) if match else '—')
    for value in p.d3_readouts.values():
        value.set_xalign(.5);value.set_justify(Gtk.Justification.CENTER)
    p.d3_readouts['speed'].set_text(f'{p.speed:.0f}%')
    speed=p._printer.get_fan_speed('fan')
    p.d3_readouts['fan'].set_text(f'{speed*100:.0f}%' if isinstance(speed,(int,float)) else '—')

def footer(p):
    grid=p.buttons['button_grid']
    if p.state not in ('printing','paused'):
        lang=p._config.get_main_config().get('language','en')[:2]
        labels={
            'ko':('Z 저장','엔드스톱','프로브','Z 내리기','재시작','메인 메뉴'),
            'en':('Save Z','Endstop','Probe','Lower Z','Restart','Main menu'),
            'jp':('Z保存','リミット','プローブ','Zを下げる','再印刷','ホーム'),
            'zh':('保存 Z','限位开关','探针','降低 Z','重新打印','主菜单'),
            'es':('Guardar Z','Fin Z','Sonda','Bajar Z','Reimprimir','Inicio'),
        }
        captions=labels.get('jp' if lang=='ja' else lang,labels['en'])
        both=all(p.buttons['save_offset_'+t].get_parent()==grid for t in ('endstop','probe'))
        for key,index,icon in (('save_offset_endstop',1 if both else 0,'home-z'),
                               ('save_offset_probe',2 if both else 0,'home-z'),
                               ('lower_bed',3,'arrow-down'),('restart',4,'refresh'),('menu',5,'complete')):
            button=p.buttons[key]
            if button.get_parent()==grid:
                button.set_label(captions[index])
                button.set_image(p._gtk.Image(icon,20,20))
        for b in grid.get_children():
            if isinstance(b,Gtk.Button):
                b.set_image_position(Gtk.PositionType.TOP)
                bounded(p,b)
                b.set_size_request(-1,64)
        return
    for child in grid.get_children():grid.remove(child)
    hold = p._dock_hold()
    keys=('pause' if p.state=='printing' else 'resume','cancel','design3_adjust','design3_exclude')
    for col,key in enumerate(keys):
        b=p.buttons[key];detach(b)
        b.set_image_position(Gtk.PositionType.TOP)
        bounded(p,b)
        b.set_size_request(-1,64)
        grid.attach(b,col,0,1,1)
        b.show()
        if b.get_child(): b.get_child().show_all()
    if hold:
        lang=p._config.get_main_config().get('language','en')[:2]
        p.buttons['cancel'].set_label({'ko':'출력 취소','jp':'印刷中止','ja':'印刷中止','zh':'取消打印','es':'Detener'}.get(lang,'Cancel print'))
    else:
        p.buttons['cancel'].set_label(_('Stop'))
    bounded(p,p.buttons['cancel'])
    p.buttons['design3_exclude'].set_sensitive(bool(p._printer.get_stat('exclude_object','objects')))
    grid.show_all()


