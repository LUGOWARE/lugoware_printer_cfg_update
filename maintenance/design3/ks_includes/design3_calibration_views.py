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
    from ks_includes.design3_details import compact,detach,group,replace
    size=dimensions(p._printer)
    root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10,valign=Gtk.Align.START)
    root.pack_start(group(BedDiagram(size)),False,True,0)
    results=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
    p._d3_level_results={}
    names=[('fl',_('Front left')),('fr',_('Front right')),('br',_('Rear right')),('bl',_('Rear left'))]
    for number,(key,title) in enumerate(names,1):
        row=Gtk.Box(homogeneous=True,spacing=12);row.set_size_request(-1,58)
        row.get_style_context().add_class('d3-group')
        location=label(f'{number} · {title}')
        value=label('—');row.pack_start(location,True,True,0);row.pack_start(value,True,True,0)
        results.pack_start(row,False,True,0);p._d3_level_results[key]=value
    root.pack_start(results,False,True,0)
    actions=Gtk.Box(homogeneous=True,spacing=8)
    for key in ('screws','dm'):
        if key in p.buttons:
            button=detach(p.buttons[key])
            if key=='dm':button.set_label(_('Disable Motors'))
            compact(p,button,height=52)
            actions.pack_start(button,True,True,0)
    root.pack_start(actions,False,True,0)
    replace(p,root)
    original=p.process_update
    def update(action,data):
        original(action,data)
        if 'screws_tilt_adjust' in data:show_results(data['screws_tilt_adjust'])
    def show_results(state):
        config=p._printer.get_config_section('screws_tilt_adjust')
        for screw,result in (state.get('results') or {}).items():
            if screw not in config:continue
            x,y=map(float,config[screw].split(','));x+=p.x_offset;y+=p.y_offset
            for key,pos in p.screw_positions.items():
                if key not in p._d3_level_results or not pos or (x,y)!=(pos[0],pos[1]):continue
                turns,minutes=map(int,result['adjust'].split(':'))
                if result['is_base']:text=_('Reference')
                else:
                    direction=_('Clockwise') if result['sign']=='CW' else _('Counterclockwise')
                    mark='✓' if turns==0 and minutes<6 else ('↻' if result['sign']=='CW' else '↺')
                    text=f"{mark} {direction} {turns+minutes/60:.3g} {_('turns')}"
                result_markup = escape(text)
                if text.startswith('✓'):
                    result_markup = result_markup.replace('✓', '<span foreground="#66dd88" weight="bold">✓</span>', 1)
                p._d3_level_results[key].set_markup(result_markup+f"\n<small>Z: {result['z']:.3f} mm</small>")
    p.process_update=update
    show_results(p._printer.get_stat('screws_tilt_adjust') or {})

def mesh(p):
    from ks_includes.design3_details import compact,detach,group,replace
    grid=p.labels['main_grid'];top=grid.get_child_at(0,0);profiles=grid.get_child_at(0,3)
    graph=p.labels['map'];graph.plate_dimensions=dimensions(p._printer)
    try:graph.probe_counts=tuple(int(v) for v in p._printer.get_config_section('bed_mesh')['probe_count'].split(','))
    except (ValueError,KeyError):graph.probe_counts=(5,5)
    graph.set_size_request(-1,200);graph.set_vexpand(False)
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
        if values:text+=f"\nZ: {min(values):.3f} … {max(values):.3f} mm"
        info.set_text(text)
    p.update_graph=update;refresh()
