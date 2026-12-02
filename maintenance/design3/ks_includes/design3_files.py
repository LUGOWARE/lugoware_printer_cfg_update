"""File presentation only. Existing file, recovery and print handlers are reused."""
import os
from gi.repository import Gtk, GLib

class FileView:
    def __init__(self,panel):
        self.p=panel;self.page=0;self.visible=set();self.external=False
        p=panel
        self.source=Gtk.Box(spacing=5,vexpand=False)
        self.internal=p._gtk.Button('file',_('Internal storage'),scale=.45)
        self.usb=p._gtk.Button('usb',_('External storage'),scale=.45)
        self.internal.connect('clicked',self.select,False)
        self.usb.connect('clicked',self.select,True)
        p.headerbox.remove(p.refresh)
        for b in (self.internal,self.usb,p.refresh): self.source.pack_start(b,b is not p.refresh,True,0)
        p.main.pack_start(self.source,False,False,0);p.main.reorder_child(self.source,0)
        for fixed in (self.source,p.headerbox,p.labels['path']):
            fixed.set_vexpand(False)
            p.main.set_child_packing(fixed,False,True,0,Gtk.PackType.START)
        p.main.set_child_packing(p.scroll,True,True,0,Gtk.PackType.START)
        p.headerbox.remove(p.switch_mode)
        p.headerbox.remove(p.labels['sort_size'])
        p.labels['sort_date'].set_label(_('Upload date'));p.labels['sort_name'].set_label(_('Name'))
        self.prev=p._gtk.Button('arrow-left',scale=.35)
        self.next=p._gtk.Button('arrow-right',scale=.35)
        self.number=Gtk.Label(label='1 / 1')
        self.prev.connect('clicked',self.turn,-1);self.next.connect('clicked',self.turn,1)
        for w in (self.prev,self.number,self.next): p.headerbox.pack_start(w,False,False,0)
        p.flowbox.set_row_spacing(8)
        p.flowbox.set_valign(Gtk.Align.START)
        p.flowbox.set_vexpand(False)
        p.flowbox.set_filter_func(lambda child: child in self.visible)
        p.flowbox.connect('add',lambda *a:GLib.idle_add(self.refresh))
        p.flowbox.connect('remove',lambda *a:GLib.idle_add(self.refresh))
        self.was_present=None
        p.content.connect('map',self.mapped)
        p.content.connect('unmap',self.unmapped)
        self.timer=None
        self.check_usb()
    def mapped(self,*args):
        if self.timer is None: self.timer=GLib.timeout_add_seconds(2,self.check_usb)
    def unmapped(self,*args):
        if self.timer is not None: GLib.source_remove(self.timer);self.timer=None
    def check_usb(self):
        root=self.p._printer.get_config_section('virtual_sdcard').get('path','')
        present=bool(root and os.path.ismount(os.path.join(os.path.expanduser(root),'usb')))
        self.usb.set_sensitive(present)
        if self.was_present != present and self.external:
            if present: self.p.change_dir(None,'gcodes/usb')
            else:
                for child in self.p.flowbox.get_children(): self.p.flowbox.remove(child)
                self.p.labels['path'].set_text(_('No external storage device'));self.p.labels['path'].show()
        self.was_present=present
        return True
    def select(self,widget,external):
        self.external=external;self.page=0
        for button,active in ((self.internal,not external),(self.usb,external)):
            ctx=button.get_style_context()
            ctx.add_class('button_active') if active else ctx.remove_class('button_active')
        self.p.change_dir(None,'gcodes/usb' if external else 'gcodes')
    def turn(self,widget,delta):
        self.page+=delta;self.refresh()
        self.p.scroll.get_vadjustment().set_value(0)
    def refresh(self):
        children=sorted(self.p.flowbox.get_children(),key=lambda w:w.get_index())
        pages=max(1,(len(children)+9)//10)
        self.page=max(0,min(self.page,pages-1))
        self.visible=set(children[self.page*10:(self.page+1)*10])
        self.p.flowbox.invalidate_filter()
        self.number.set_text(f'{self.page+1} / {pages}')
        self.prev.set_sensitive(self.page>0);self.next.set_sensitive(self.page+1<pages)
        return False
