"""Clipped, one-way filename marquee with an independently fixed job state."""
from gi.repository import Gtk,GLib,Pango,PangoCairo

class Filename(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(hexpand=True,vexpand=False)
        self.text='';self.offset=0.;self.limit=0.;self.timer=None;self.wait_until=0
        self.set_size_request(1,30)
        self.connect('draw',self.draw);self.connect('map',self.start);self.connect('unmap',self.stop)
        self.connect('destroy',self.stop)
    def set_text(self,text):
        if text==self.text:return
        self.text=text;self.offset=0.;self.wait_until=GLib.get_monotonic_time()+1000000;self.queue_draw()
    def start(self,*args):
        if self.timer is None:self.timer=GLib.timeout_add(40,self.tick)
    def stop(self,*args):
        if self.timer is not None:GLib.source_remove(self.timer);self.timer=None
    def tick(self):
        now=GLib.get_monotonic_time()
        if self.limit<=0:self.offset=0.
        elif now>=self.wait_until:
            if self.offset>=self.limit:self.offset=0.;self.wait_until=now+1000000
            else:self.offset=min(self.limit,self.offset+1.2)
        self.queue_draw();return True
    def draw(self,w,cr):
        layout=self.create_pango_layout(self.text);layout.set_font_description(Pango.FontDescription('Sans 14'))
        width,height=layout.get_pixel_size();available=self.get_allocated_width()
        self.limit=max(0,width-available);self.offset=min(self.offset,self.limit)
        cr.save();cr.rectangle(0,0,available,self.get_allocated_height());cr.clip()
        cr.set_source_rgb(.93,.93,.93);cr.move_to(-self.offset,(self.get_allocated_height()-height)/2)
        PangoCairo.show_layout(cr,layout);cr.restore()

def update(base,panel):
    import os
    active=panel is not None and hasattr(panel,'d3_readouts')
    if not hasattr(base,'d3_print_header'):
        if not active:return
        row=Gtk.Box(spacing=12,hexpand=True)
        row.set_margin_start(3);row.set_margin_end(3)
        row.set_no_show_all(True)
        base.d3_print_filename=Filename()
        base.d3_print_state=Gtk.Label(xalign=1)
        base.d3_print_state.get_style_context().add_class('d3-print-state')
        row.pack_start(base.d3_print_filename,True,True,0)
        
        base.d3_subheader.pack_start(row,True,True,0);base.d3_print_header=row
    context=base.d3_subheader.get_style_context()
    context.add_class("d3-print-tight") if active else context.remove_class("d3-print-tight")
    base.d3_print_header.set_visible(active)
    base.d3_subtitle.set_no_show_all(active);base.d3_subtitle.set_visible(not active)
    if active:
        lock=panel.d3_header_lock
        for child in list(base.d3_print_header.get_children()):
            if isinstance(child,Gtk.Button) and child is not lock:
                base.d3_print_header.remove(child)
        if lock.get_parent() is not base.d3_print_header:
            if lock.get_parent():lock.get_parent().remove(lock)
            base.d3_print_header.pack_end(lock,False,False,0)
        base.d3_print_filename.set_text(os.path.basename(panel.filename) or '—')
        state={'printing':_('Printing')+'…','paused':_('Paused'),'cancelled':_('Cancelled'),'complete':_('Complete')}.get(panel.state,_('Job Status'))
        base.d3_print_state.set_text(state)
        for child in base.d3_print_header.get_children():child.show()
