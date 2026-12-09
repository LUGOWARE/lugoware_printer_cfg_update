"""Single-heater view reusing installed setpoint validation and heater API."""
from gi.repository import Gtk
from panels.temperature import Panel as TemperaturePanel

class Panel(TemperaturePanel):
    def __init__(self,screen,title,**kwargs):
        self._d3_temperature_ready = False
        self.active_heater = None
        self.active_heaters = []
        self.only_device=kwargs.get('extra','heater_bed')
        super().__init__(screen,title,**kwargs)
        self._show_heater_power=False
        self.grid.set_row_homogeneous(False)
    def add_device(self,device):
        if device != self.only_device: return False
        return super().add_device(device)
    def update_graph_visibility(self,*args,**kwargs):
        if getattr(self,'_d3_temperature_ready',False):
            self.labels['da'].queue_draw()
            return
        return super().update_graph_visibility(*args,**kwargs)
    def hide_numpad(self,widget=None):
        if getattr(self,'_d3_temperature_ready',False):
            self.labels['keypad'].clear()
            return
        return super().hide_numpad(widget)
    def set_extra(self,extra=None,**kwargs):
        if extra and extra != self.only_device:
            self.__init__(self._screen,_('Bed temperature') if extra=='heater_bed' else _('Hotend temperature'),extra=extra)
    def show_numpad(self,widget,device=None):
        if self.numpad_visible: return
        super().show_numpad(widget,device)
        self.update_graph_visibility()
        self.left_panel.set_vexpand(True)
        self.labels['da'].set_size_request(-1,180)
        self.labels['keypad'].set_vexpand(False)
        def hide_calibration(node):
            if isinstance(node,Gtk.Button):
                from ks_includes.KlippyGtk import find_widget
                label=find_widget(node,Gtk.Label)
                if label and any(s in label.get_text() for s in ('PID','MPC')):
                    node.set_no_show_all(True);node.hide();return
            if isinstance(node,Gtk.Container):
                for child in node.get_children(): hide_calibration(child)
        hide_calibration(self.labels['keypad'])
        self.arrange_design3()

    def arrange_design3(self):
        from ks_includes.design3_details import detach,group
        if getattr(self,'_d3_temperature_ready',False):return
        self._d3_temperature_ready=True
        device=self.only_device
        title=(_('Nozzle block temperature') if self._printer.get_config_section('heater_generic Toolhead') else _('Hotend temperature')) if device.startswith('extruder') else _('Bed temperature') if device=='heater_bed' else _('Hotend temperature')
        self.title=title
        keypad=self.labels['keypad']
        keypad.set_size_request(-1,300)
        readout=self.devices[device]['temp']
        readout.get_style_context().add_class('d3-temperature-readout')
        readout.set_size_request(-1,36);readout.set_vexpand(False)
        readout.set_image(None)
        row=Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label=_('Current / Target'),xalign=0),False,False,0)
        row.pack_start(detach(readout),True,True,0)
        entry=detach(keypad.entry);entry.set_alignment(1)
        entry.set_placeholder_text('0')
        keypad.top_box.hide();keypad.top_box.set_no_show_all(True)
        graph=detach(self.labels['da']);graph.set_size_request(-1,140);graph.set_vexpand(False)
        keypad.ok_btn.set_image(None);keypad.ok_btn.set_label(_('Apply'))
        off=self._gtk.Button(label=_('Cooldown'))
        off.connect('clicked',lambda w:self.change_target_temp(0))
        keypad.action_box.pack_start(off,True,True,0)
        root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        root.pack_start(group(Gtk.Label(label=title,xalign=0),row,entry),False,True,0)
        graphbox=group();graphbox.pack_start(graph,False,True,0)
        root.pack_start(graphbox,False,True,0)
        root.pack_start(detach(keypad),False,True,0)
        self._d3_temperature_old=list(self.content.get_children())
        for w in self._d3_temperature_old:self.content.remove(w)
        self.content.add(root);root.show_all()
    def activate(self):
        super().activate()
        if self.devices and not self.numpad_visible:
            device=next(iter(self.devices))
            self.active_heaters=[device]
            self.show_numpad(None,device)
        for device in self.devices:
            data=self._printer.get_stat(device) or {}
            self.update_temp(device,data.get('temperature'),data.get('target'),0)

    def update_temp(self,device,temp,target,power,**kwargs):
        from ks_includes.KlippyGtk import find_widget
        if device in self.devices:
            text=f'{temp or 0:.0f}°C / {target or 0:.0f}°C'
            if device=='heater_generic Toolhead' and self._printer.get_stat('filament_switch_sensor toolhead_sensor','filament_detected') is False:
                text=_('Not mounted')+' / 0°C'
            find_widget(self.devices[device]['temp'],Gtk.Label).set_text(text)
