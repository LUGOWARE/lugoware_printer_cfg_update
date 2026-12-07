"""Presentation adapters. Reuse installed widgets and their action callbacks."""
from gi.repository import Gtk, Pango
from ks_includes.KlippyGtk import find_widget

def detach(w):
    if w.get_parent():w.get_parent().remove(w)
    return w

def children(w):
    yield w
    if isinstance(w,Gtk.Container):
        for c in w.get_children():yield from children(c)

def icon_above(button):
    button.set_image_position(Gtk.PositionType.TOP)
    label=find_widget(button,Gtk.Label)
    if label:
        label.set_width_chars(1);label.set_max_width_chars(80)
        label.set_xalign(.5);label.set_justify(Gtk.Justification.CENTER)
        label.set_line_wrap(True);label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        from ks_includes.lugo_layout import single_line
        single_line(label)

def compact(p,w,icon=None,height=44):
    w.set_size_request(-1,height);w.set_vexpand(False)
    if isinstance(w,Gtk.Button):
        w.set_image_position(Gtk.PositionType.LEFT)
        if icon:w.set_image(p._gtk.Image(icon,20,20))
        elif w.get_image():
            name=w.get_name()
            if name and name!='GtkButton':w.set_image(p._gtk.Image(name,20,20))
        label=find_widget(w,Gtk.Label)
        if label:
            label.set_width_chars(1);label.set_max_width_chars(80)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_line_wrap(True);label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_lines(2)
            from ks_includes.lugo_layout import single_line
            single_line(label)
    return w

def group(*widgets):
    box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
    box.get_style_context().add_class('d3-group')
    for w in widgets:box.pack_start(detach(w),False,True,0)
    return box

def replace(p,root):
    p._d3_retained=list(p.content.get_children())
    for w in p._d3_retained:p.content.remove(w)
    p.content.add(root)

def install(p):
    if getattr(p,'_d3_details_installed',False):return
    p._d3_details_installed=True
    name=p.__class__.__module__.split('.')[-1]
    if name=='main_menu':
        from ks_includes.lugo_layout import single_line
        for value in p.heat_labels.values():single_line(value)
        if len(p.heaters)==2:p.content.get_style_context().add_class('d3-standard-home')
        p._tool_popup.get_child().set_size_request(380,-1)
        for w in children(p._tool_popup):
            if isinstance(w,Gtk.Button):
                label=w.get_label()
                names={_('Dock'):_('Mount tool'),_('Park'):_('Park tool'),_('Prime'):_('Prime')}
                if label in names:w.set_label(names[label])
        return
    if name=='base_panel':return
    if name in ('design3_calibration','design3_hub','design3_print_menu','design3_advanced'):
        root=p.content.get_children()[0]
        if isinstance(root,Gtk.Button):root=p.content
        if isinstance(root,Gtk.Box):
            root.set_spacing(8)
            if name in ('design3_calibration','design3_hub'):root.set_valign(Gtk.Align.START)
            for b in root.get_children():
                if not isinstance(b,Gtk.Button):continue
                compact(p,b,height=94 if name in ('design3_calibration','design3_hub') else 76)
                root.set_child_packing(b,False,True,0,Gtk.PackType.START)
                label=find_widget(b,Gtk.Label)
                text=label.get_text() if label else ''
                icon=b.get_name()
                old=b.get_child()
                if old:b.remove(old)
                row=Gtk.Box(spacing=12,valign=Gtk.Align.CENTER)
                row.set_margin_start(18);row.set_margin_end(12)
                row.pack_start(p._gtk.Image(icon,20,20),False,False,0)
                caption=Gtk.Label(label=text,xalign=0,hexpand=True)
                caption.set_width_chars(1);caption.set_max_width_chars(24)
                caption.set_line_wrap(True);caption.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                caption.set_lines(2);caption.set_ellipsize(Pango.EllipsizeMode.END)
                from ks_includes.lugo_layout import single_line
                single_line(caption)
                row.pack_start(caption,True,True,0);b.add(row)
    elif name=='move':move(p)
    elif name=='extrude':extrude(p)
    elif name=='zcalibrate':zcalibrate(p)
    elif name=='tool_temperature':tool_temperature(p)
    elif name in ('settings','design3_screen_advanced'):
        for item in p.settings.values():
            row=item.get('row')
            if row is None:continue
            row.set_size_request(-1,58)
            for child in row.get_children():
                if isinstance(child,Gtk.Box):
                    labels=[w for w in child.get_children() if isinstance(w,Gtk.Label)]
                    for i,label in enumerate(labels):
                        if i==0:label.set_text(label.get_text())
                        else:
                            row.set_tooltip_text(None)
                            row.set_has_tooltip(False)
                            label.set_no_show_all(True);label.hide()
                elif isinstance(child,Gtk.Button):
                    compact(p,child,'arrow-right',42);child.set_size_request(44,42)
    elif name in ('fine_tune','design3_z_offset','design3_print_speed','design3_flow'):
        for w in children(p.content):
            if isinstance(w,Gtk.Button):compact(p,w,height=46)
            elif isinstance(w,Gtk.Label):
                w.set_width_chars(1);w.set_max_width_chars(20)
                w.set_line_wrap(True);w.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                w.set_lines(4 if w.get_style_context().has_class('fine-z-status') else 2)
                w.set_ellipsize(Pango.EllipsizeMode.END)
    elif name=='fan':
        for w in children(p.content):
            if w.get_style_context().has_class('fan_controls'):
                w.set_size_request(-1,190);w.set_vexpand(False)
                parent=w.get_parent()
                if isinstance(parent,Gtk.Box):
                    parent.set_homogeneous(False);parent.set_valign(Gtk.Align.START)
                    parent.set_child_packing(w,False,True,0,Gtk.PackType.START)
    elif name=='bed_level':
        from ks_includes.design3_calibration_views import level
        level(p)
    elif name=='bed_mesh':
        from ks_includes.design3_calibration_views import mesh
        mesh(p)
    elif name=='shutdown':
        for w in children(p.content):
            if isinstance(w,Gtk.Button):
                compact(p,w,height=60)
                w.set_image_position(Gtk.PositionType.LEFT)
                from ks_includes.lugo_layout import single_line
                label=find_widget(w,Gtk.Label)
                if label:single_line(label)
    elif name=='gcodes':
        p.main.set_spacing(8)
        p.scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        for w in children(p.design3_files.source):
            if isinstance(w,Gtk.Button):compact(p,w,height=44)
        for w in p.headerbox.get_children():
            if isinstance(w,Gtk.Button):compact(p,w,height=38)

def move(p):
    menu=p.labels['move_menu'];axes=menu.get_child_at(0,0)
    distance=menu.get_child_at(0,4)
    # Keep detached containers alive until their connected buttons are reparented.
    # Destroying the old position row disconnects the buttons' clicked handlers.
    p._d3_move_retained=list(menu.get_children())
    for w in p._d3_move_retained:menu.remove(w)
    menu.set_row_homogeneous(False);menu.set_row_spacing(10)
    axes.set_size_request(-1,246);axes.set_vexpand(False)
    for b in axes.get_children():compact(p,b,height=72)
    from panels.menu import Panel as MenuPanel
    items=p._config.get_menu_items('move','homing')
    p._d3_homing_menu=MenuPanel(p._screen,_('Homing'),items=items)
    homes={key.split()[-1]:b for key,b in p._d3_homing_menu.labels.items()}
    lang=p._config.get_main_config().get('language','en')
    short={'ko':('전체 원점','XY 원점','모터 끄기','원점'),
           'en':('Home all','Home XY','Motors off','Home'),
           'jp':('全軸原点','XY原点','モーター停止','原点'),
           'zh_CN':('全部归零','XY归零','关闭电机','归零'),
           'es':('Origen todo','Origen XY','Apagar motores','Origen')}.get(lang)
    if short:
        p.buttons['motors_off'].set_label(short[2]);icon_above(p.buttons['motors_off'])

    if 'homeall' in homes:
        detach(p.buttons['home'])
        b=homes['homeall'];b.set_label(short[0] if short else _('Home All'));compact(p,b,'home',72)
        icon_above(b)
        axes.attach(b,0,0,1,1)
    if 'homexy' in homes:
        b=homes['homexy'];b.set_label(short[1] if short else _('Home XY').replace('X, Y','XY'));compact(p,b,'home',72)
        b.get_style_context().add_class('d3-home-xy')
        icon_above(b)
        label=find_widget(b,Gtk.Label)
        from ks_includes.lugo_layout import single_line
        single_line(label)
        axes.attach(b,1,2,1,1)
    single=Gtk.Box(homogeneous=True)
    for axis in 'xyz':
        if 'home'+axis in homes:
            b=homes['home'+axis];b.set_label(axis.upper()+' '+(short[3] if short else _('Home')));compact(p,b,height=60)
            icon_above(b)
            single.pack_start(b,True,True,0)
    distance.set_vexpand(False);distance.set_size_request(-1,88)
    for b in distance.get_children():compact(p,b,height=38)
    pos=Gtk.Box(homogeneous=True)
    for axis in 'xyz':pos.pack_start(compact(p,detach(p.labels['pos_'+axis]),height=44),True,True,0)
    menu.attach(group(Gtk.Label(label=_('Move'),xalign=0),axes),0,0,1,1)
    menu.attach(group(single),0,1,1,1)
    menu.attach(group(p.labels['move_dist'],distance),0,2,1,1)
    menu.attach(group(Gtk.Label(label=_('Position (mm)'),xalign=0),pos),0,3,1,1)
    menu.set_valign(Gtk.Align.START)
    original=p.process_update
    def update(action,data):
        original(action,data)
        for axis in 'xyz':compact(p,p.labels['pos_'+axis],height=44)
    p.process_update=update

def extrude(p):
    p.nozzle.get_style_context().add_class('d3-temperature-readout')
    old=p.content.get_children()[0].get_child()
    if isinstance(old,Gtk.Viewport):old=old.get_child()
    top=old.get_child_at(0,0);choices=old.get_child_at(0,1);adjust=old.get_child_at(0,2);actions=old.get_child_at(0,3)
    for w in (top,choices,actions):p._row_sizes.remove_widget(w)
    for w in list(children(top)):
        if isinstance(w,Gtk.Button):compact(p,w,height=46)
    top.set_column_homogeneous(False)
    for w in choices.get_children():compact(p,w,height=48)
    icon_above(p.motor_button)
    for w in actions.get_children():compact(p,w,height=52)
    rows=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
    for col,key in enumerate(('flow','distance')):
        caption=adjust.get_child_at(col,0);up=adjust.get_child_at(col,1);value=adjust.get_child_at(col,2);down=adjust.get_child_at(col,3)
        row=Gtk.Box(spacing=4)
        detach(caption);caption.set_xalign(0);caption.set_size_request(130,-1)
        row.pack_start(caption,False,True,0)
        for w in (up,value,down):
            detach(w);compact(p,w,height=46)
            if w is value:
                p.values[key].set_size_request(-1,-1)
                row.pack_start(w,True,True,0)
            else:w.set_size_request(44,46);w.set_hexpand(False);row.pack_start(w,False,True,0)
        rows.pack_start(row,False,True,0)
    root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10,valign=Gtk.Align.START)
    for w in (top,choices,rows,actions):
        w.set_vexpand(False)
        root.pack_start(group(w),False,True,0)
    replace(p,root)

def zcalibrate(p):
    illustration=p.content.get_children()[0]
    illustration.set_size_request(-1,220)
    illustration.set_vexpand(False)
    root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12,valign=Gtk.Align.START)
    picture=group(Gtk.Label(label=_('Nozzle-to-bed gap'),xalign=0))
    picture.pack_start(detach(illustration),False,True,0)
    root.pack_start(picture,False,True,0)
    position=Gtk.Box(homogeneous=True)
    for name in ('zposition','zoffset'):
        value=detach(p.widgets[name]);value.set_size_request(-1,40)
        value.get_style_context().add_class('d3-z-value')
        position.pack_start(value,True,True,0)
    steps=Gtk.Box(homogeneous=True)
    for d in p.distances:steps.pack_start(compact(p,detach(p.widgets[d]),height=52),True,True,0)
    moves=Gtk.Box(homogeneous=True)
    for k in ('zpos','zneg'):moves.pack_start(compact(p,detach(p.buttons[k]),height=64),True,True,0)
    root.pack_start(group(position,steps,moves),False,True,0)
    root.pack_start(detach(p.dropdown),False,True,0)
    commands=Gtk.Box(homogeneous=True)
    for k in ('start','complete','cancel'):commands.pack_start(compact(p,detach(p.buttons[k]),height=64),True,True,0)
    root.pack_start(group(commands),False,True,0)
    replace(p,root)

def tool_temperature(p):
    for size_group in getattr(p,'_column_size_groups',[]):
        for widget in size_group.get_widgets():size_group.remove_widget(widget)
    def fit_values():
        for material,button in p.rows:
            material.set_width_chars(1);material.set_max_width_chars(7)
            material.set_line_wrap(True);material.set_lines(2);material.set_ellipsize(Pango.EllipsizeMode.END)
            label=find_widget(button,Gtk.Label)
            if label:
                from ks_includes.lugo_layout import single_line
                single_line(label)
    native_received=p.received
    def received(*args,**kwargs):
        result=native_received(*args,**kwargs);fit_values();return result
    p.received=received
    fit_values()
    p._d3_temperature_widgets=list(p.layout.get_children())
    for w in p._d3_temperature_widgets:p.layout.remove(w)
    p.layout.pack_start(detach(p.status),False,True,0)
    cards=Gtk.Box(homogeneous=True,spacing=4)
    for slot,(material,button) in enumerate(p.rows):
        card=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        card.get_style_context().add_class('d3-group')
        card.set_size_request(-1,210)
        card.set_spacing(9)
        card.pack_start(Gtk.Label(label=f'T{slot+1}'),False,True,0)
        card.pack_start(p._gtk.Image('d3-extruder',30,30),False,False,0)
        material.set_max_width_chars(7)
        card.pack_start(detach(material),False,True,0)
        compact(p,button,height=64)
        card.pack_start(detach(button),False,True,0)
        cards.pack_start(card,True,True,0)
    p.layout.pack_start(cards,False,True,0)
    bed=Gtk.Box(spacing=8)
    bed.get_style_context().add_class('d3-bed-temperature-row')
    bed_label=Gtk.Label(label=_('Bed'),xalign=0)
    bed_label.set_margin_start(4)
    bed.pack_start(bed_label,False,True,0)
    bed.pack_start(detach(p.bed_current),True,True,0)
    bed.pack_start(compact(p,detach(p.bed_button),height=52),True,True,0)
    p.layout.pack_start(group(bed),False,True,0)
