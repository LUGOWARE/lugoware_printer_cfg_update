"""Design-3 home layout; inherited prepare actions/guards remain unchanged."""
from gi.repository import Gtk
from panels.tool_prepare import Panel as PreparePanel
from ks_includes.lugo_tool_cards import tool_image
from ks_includes.lugo_layout import wrap_label

class Panel(PreparePanel):
    def __init__(self, screen, title, items=None):
        super().__init__(screen, title)
        self.title = None  # Base panel resolves the real local IP address.
        self.content.get_style_context().add_class('design3-home')
        overlay=self.content.get_children()[0]
        viewport=overlay.get_child()
        layout=viewport.get_child()
        if isinstance(layout,Gtk.Viewport):layout=layout.get_child()
        tools=layout.get_children()[0]
        layout.remove(tools)
        self._retained_prepare_widgets=list(layout.get_children())
        for child in layout.get_children():layout.remove(child)
        layout.set_border_width(0)
        layout.set_spacing(9)
        layout.set_margin_start(8);layout.set_margin_end(10)
        layout.set_margin_top(12);layout.set_margin_bottom(12)
        self.heat_labels={}
        heat=Gtk.Grid(column_homogeneous=True,column_spacing=6,vexpand=False)
        heat.set_size_request(-1,95)
        self.heaters=[('extruder',_('Nozzle block') if self._printer.get_config_section('heater_generic Toolhead') else _('Hotend'),'d3-extruder'),('heater_bed',_('Bed'),'d3-bed')]
        if self._printer.get_config_section('heater_generic Toolhead'):
            self.heaters.append(('heater_generic Toolhead',_('Hotend'),'d3-extruder'))
        for col,(device,name,icon) in enumerate(self.heaters):
            button=Gtk.Button(vexpand=False)
            button.set_size_request(-1,95)
            button.get_style_context().add_class('d3-heat')
            button.test_navigation=True
            button.connect('clicked',self.open_heat,device)
            box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=0)
            box.set_margin_start(10);box.set_margin_end(10)
            box.set_margin_top(12);box.set_margin_bottom(12)
            heading=Gtk.Box(spacing=5,vexpand=False)
            heading.get_style_context().add_class('d3-heat-heading')
            heading.pack_start(self._gtk.Image(icon,18,18),False,False,0)
            caption=Gtk.Label(label=name,xalign=0)
            wrap_label(caption,18,2);caption.set_xalign(0)
            heading.pack_start(caption,True,True,0)
            value=Gtk.Label(label='— / — °C',xalign=0,valign=Gtk.Align.END)
            value.get_style_context().add_class('d3-heat-value')
            wrap_label(value,20,2);value.set_xalign(0)
            box.pack_start(heading,False,False,0);box.pack_start(value,True,True,14)
            self.heat_labels[device]=value
            button.add(box);heat.attach(button,col,0,1,1)
        print_group=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=9,vexpand=False)
        print_group.pack_start(heat,False,True,0)
        print_button=Gtk.Button(vexpand=False)
        print_button.get_style_context().add_class('d3-print')
        print_button.set_size_request(-1,92)
        row=Gtk.Box(spacing=18,valign=Gtk.Align.CENTER)
        row.set_margin_start(24);row.set_margin_end(24)
        row.pack_start(self._gtk.Image('d3-printer',34,34),False,False,0)
        row.pack_start(Gtk.Label(label=_('Print'),xalign=0),True,True,0)
        arrow=Gtk.Label(label='›');arrow.get_style_context().add_class('d3-print-arrow')
        row.pack_end(arrow,False,False,0)
        print_button.add(row)
        print_button.test_navigation=True
        print_button.connect('clicked',lambda w:self._screen.show_panel('gcodes',title=_('Print')))
        print_group.pack_start(print_button,False,True,0)
        layout.pack_start(print_group,False,True,0)
        group=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,vexpand=True)
        group.get_style_context().add_class('d3-tools')
        tools.set_column_spacing(3);tools.set_vexpand(True)
        tools.set_margin_start(6);tools.set_margin_end(6)
        tools.set_margin_top(14);tools.set_margin_bottom(14)
        for slot,card in self.tool_buttons.items():
            old=card.get_child();self._retained_prepare_widgets.append(old)
            old.remove(card.temperature)
            card.remove(old)
            box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=18,valign=Gtk.Align.CENTER)
            title_label=Gtk.Label(label=f'T{slot+1}')
            title_label.get_style_context().add_class('d3-tool-title')
            box.pack_start(title_label,False,False,0)
            box.pack_start(tool_image(196),False,False,0)
            box.pack_start(card.temperature,False,False,0)
            card.add(box);card.set_vexpand(True)
        group.pack_start(tools,True,True,0)
        layout.pack_start(group,True,True,0)
        menu=Gtk.Grid(column_homogeneous=True,row_homogeneous=True,column_spacing=9,row_spacing=9,vexpand=False)
        menu.set_size_request(-1,174)
        for i,(label,icon,panel,extra) in enumerate([(_('Move'),'move','move',None),(_('Extrude'),'extrude','extrude',None),(_('Calibration'),'bed-level','design3_calibration',None),(_('Settings'),'settings','design3_hub','settings')]):
            button=Gtk.Button(vexpand=False)
            button.get_style_context().add_class('d3-menu')
            box=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,valign=Gtk.Align.CENTER)
            box.set_margin_start(20)
            image=self._gtk.Image('d3-'+icon,24,24);image.set_halign(Gtk.Align.START)
            box.pack_start(image,False,False,0)
            box.pack_start(Gtk.Label(label=label,xalign=0),False,False,0)
            button.add(box)
            button.test_navigation=True
            button.connect('clicked',lambda w,p=panel,e=extra:self._screen.show_panel(p,**({'extra':e} if e else {})))
            menu.attach(button,i%2,i//2,1,1)
        layout.pack_start(menu,False,True,0)
        self.refresh_heaters();layout.show_all()

    def open_heat(self,widget,device):
        if device=='extruder':self._screen.show_panel('nozzle_temperature',title=(_('Nozzle block temperature') if self._printer.get_config_section('heater_generic Toolhead') else _('Hotend temperature')))
        elif device=='heater_generic Toolhead':
            self._screen.show_panel('toolhead_temperature',title=_('Hotend temperature'))
        elif device=='heater_bed':
            self._screen.show_panel('heater_temperature',title=_('Bed temperature'),extra=device)

    def refresh_heaters(self):
        for device,label in self.heat_labels.items():
            data=self._printer.get_stat(device) or {}
            sensor=self._status.get('filament_switch_sensor toolhead_sensor',{})
            if device=='heater_generic Toolhead' and sensor.get('filament_detected') is False:
                label.set_text(_('Not mounted')+' / 0°C')
            else:
                t=data.get('temperature');target=data.get('target',0)
                label.set_text(f'{t:.0f}°C / {target:.0f}°C' if isinstance(t,(int,float)) else '— / — °C')

    def _refresh_tool_cards(self):
        super()._refresh_tool_cards()
        state=self._status.get('gcode_macro TOOL_STATE',{})
        sensor=self._status.get('filament_switch_sensor toolhead_sensor',{}).get('filament_detected')
        device='heater_generic Toolhead' if self._printer.get_config_section('heater_generic Toolhead') else 'extruder'
        current=self._status.get(device,{}).get('temperature')
        for slot,card in self.tool_buttons.items():
            if sensor is True and state.get('active_tool')==slot and current is not None:
                card.temperature.set_text(f'{current:.0f}°C')

    def process_update(self,action,data):
        super().process_update(action, data)
        if action=='notify_status_update':self.refresh_heaters()
