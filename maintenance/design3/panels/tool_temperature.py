"""Manual-test print temperature panel. One shared heater, four logical tools."""
import math
import logging
import time
from gi.repository import Gtk, GLib, Pango
from ks_includes.screen_panel import ScreenPanel
from ks_includes.lugo_layout import wrap_label



class TemperatureControl(Gtk.Box):
    _provider = None

    def __init__(self, gtk, callback, tool):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.set_hexpand(False)
        self.set_size_request(196, -1)
        self.get_style_context().add_class('lugo-temperature-control')
        provider = Gtk.CssProvider()
        provider.load_from_data(b'\n            .lugo-temperature-info { background-color: #252525;\n                   border: 0; border-radius: .25em; }\n            .lugo-temperature-info label { padding: 6px; }\n            .lugo-temperature-control { background-color: #252525;\n                   border: 0; border-radius: .25em; }\n            .lugo-temperature-control button { min-width: 0; min-height: 0;\n                padding: 0; margin: 0; \n                 background-image: none; background-color: #252525;   border-radius: .25em;   }\n            .lugo-temperature-control button { box-shadow: none; text-shadow: none; transition: none;   border-radius: .25em;   }\n            .lugo-temperature-control button:active,\n            .lugo-temperature-control button.lugo-tapped {\n                background-color: #424242;    border-radius: .25em;  border-color: #424242; }\n            .lugo-temperature-control button label { color: #e2e2e2; }\n            .lugo-temperature-control:disabled { background-color: #1c1c1c; }\n            .lugo-temperature-control:disabled label { color: #777777; }\n            .lugo-temperature-control button:disabled { background-color: #1c1c1c;    border-radius: .25em;  border-color: #252525; }\n        \n.lugo-temperature-control button { border: 1px solid #252525; }\n.lugo-temperature-control button:active, .lugo-temperature-control button.lugo-tapped { border-color: #424242; }\n\n.fan_controls button,\n.fine-card button,\n.lugo-temperature-control button,\n.lugo-diagnostics .diagnostic-card button,\n.lugo-theme .frame-item button,\n.lugo-theme .tz-current button,\n.lugo-settings .frame-item button { background-color: #1f1f1f; }\n.fan_controls button:active,\n.fan_controls button:checked,\n.fan_controls button.selected,\n.fan_controls button.lugo-selected,\n.fan_controls button.button_active,\n.fan_controls button.lugo-tapped,\n.fine-card button:active,\n.fine-card button:checked,\n.fine-card button.selected,\n.fine-card button.lugo-selected,\n.fine-card button.button_active,\n.fine-card button.lugo-tapped,\n.lugo-temperature-control button:active,\n.lugo-temperature-control button:checked,\n.lugo-temperature-control button.selected,\n.lugo-temperature-control button.lugo-selected,\n.lugo-temperature-control button.button_active,\n.lugo-temperature-control button.lugo-tapped,\n.lugo-diagnostics .diagnostic-card button:active,\n.lugo-diagnostics .diagnostic-card button:checked,\n.lugo-diagnostics .diagnostic-card button.selected,\n.lugo-diagnostics .diagnostic-card button.lugo-selected,\n.lugo-diagnostics .diagnostic-card button.button_active,\n.lugo-diagnostics .diagnostic-card button.lugo-tapped,\n.lugo-theme .frame-item button:active,\n.lugo-theme .frame-item button:checked,\n.lugo-theme .frame-item button.selected,\n.lugo-theme .frame-item button.lugo-selected,\n.lugo-theme .frame-item button.button_active,\n.lugo-theme .frame-item button.lugo-tapped,\n.lugo-theme .tz-current button:active,\n.lugo-theme .tz-current button:checked,\n.lugo-theme .tz-current button.selected,\n.lugo-theme .tz-current button.lugo-selected,\n.lugo-theme .tz-current button.button_active,\n.lugo-theme .tz-current button.lugo-tapped,\n.lugo-settings .frame-item button:active,\n.lugo-settings .frame-item button:checked,\n.lugo-settings .frame-item button.selected,\n.lugo-settings .frame-item button.lugo-selected,\n.lugo-settings .frame-item button.button_active,\n.lugo-settings .frame-item button.lugo-tapped,\n.lugo-extrusion button.lugo-inner-control:active,\n.lugo-extrusion button.lugo-inner-control:checked,\n.lugo-extrusion button.lugo-inner-control.selected,\n.lugo-extrusion button.lugo-inner-control.lugo-selected,\n.lugo-extrusion button.lugo-inner-control.button_active,\n.lugo-extrusion button.lugo-inner-control.lugo-tapped { background-color: #424242; }\n')
        if TemperatureControl._provider is None:
            TemperatureControl._provider = provider
            Gtk.StyleContext.add_provider_for_screen(
                self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        up = gtk.Button(label='▲', style='color1')
        down = gtk.Button(label='▼', style='color1')
        for button in (up, down):
            button.set_hexpand(False)
            button.set_size_request(60, 42)
        up.connect('clicked', self.flash)
        down.connect('clicked', self.flash)
        up.connect('clicked', callback, tool, 1)
        down.connect('clicked', callback, tool, -1)
        self.value = Gtk.Label(label='—', hexpand=True)
        self.value.set_margin_start(10)
        self.value.set_margin_end(4)
        arrows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        arrows.set_hexpand(False)
        arrows.set_margin_top(6)
        arrows.set_margin_bottom(6)
        arrows.set_margin_end(6)
        arrows.set_homogeneous(True)
        arrows.pack_start(up, True, True, 0)
        arrows.pack_start(down, True, True, 0)
        self.pack_start(self.value, True, True, 0)
        self.pack_start(arrows, False, False, 0)

    def flash(self, button):
        previous = getattr(button, '_lugo_flash', None)
        if previous is not None:
            GLib.source_remove(previous)
        button.get_style_context().add_class('lugo-tapped')
        def clear():
            button.get_style_context().remove_class('lugo-tapped')
            button._lugo_flash = None
            return False
        button._lugo_flash = GLib.timeout_add(50, clear)

    def get_label(self):
        return self.value.get_text()

    def set_label(self, text):
        self.value.set_text(text)


class Panel(ScreenPanel):
    def __init__(self, screen, title, **kwargs):
        super().__init__(screen, title or _('Tool temperatures'))
        self.timer = None
        self.generation = 0
        self.pending = 0
        self.sending = False
        self.request_serial = 0
        self.sent_at = 0
        self.socket = None
        self.state = {}
        self.rows = []
        self.layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.layout.set_margin_start(4)
        self.layout.set_margin_end(4)
        self.status = Gtk.Label(label=_('Checking printer status…'))
        wrap_label(self.status, 32)
        self.status.set_margin_bottom(0)
        self.status.set_no_show_all(True)
        self.layout.pack_start(self.status, False, False, 0)
        grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        grid.set_margin_top(8)
        groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for column in range(3)]
        self._column_size_groups=groups
        row_heights = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
        def add_row(widgets, card=True):
            row = Gtk.Box(spacing=6)
            if card:
                row.get_style_context().add_class('lugo-temperature-info')
                row.set_vexpand(True)
                row_heights.add_widget(row)
            for column, widget in enumerate(widgets):
                groups[column].add_widget(widget)
                row.pack_start(widget, column == 1, column == 1, 0)
            grid.pack_start(row, card, card, 0)
        headings = []
        for column, title in enumerate((_('Tool'), _('Filament'), _('Temperature'))):
            heading = Gtk.Label(label=title, wrap=True)
            headings.append(heading)
        add_row(headings, card=False)
        for tool in range(4):
            tool_label = Gtk.Label(label=f'T{tool + 1}')
            material = Gtk.Label(label='—', hexpand=True)
            wrap_label(material, 16)
            button = self._gtk.Button(label='—')
            button.connect('clicked', self.enter_temperature, tool)
            button.set_sensitive(False)
            add_row((tool_label, material, button))
            self.rows.append((material, button))
        bed_label = Gtk.Label(label=_('Bed'))
        wrap_label(bed_label, 6)
        self.bed_current = Gtk.Label(label='—', hexpand=True)
        self.bed_button = self._gtk.Button(label='—')
        self.bed_button.connect('clicked', self.enter_temperature, 'bed')
        self.bed_button.set_sensitive(False)
        add_row((bed_label, self.bed_current, self.bed_button))
        self.bed_target = 0
        scroll = Gtk.ScrolledWindow()
        scroll.set_overlay_scrolling(False)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(grid)
        self.layout.pack_start(scroll, True, True, 0)
        self.content.add(self.layout)

    def activate(self):
        self.reset_request()
        self.generation += 1
        self.pending = 0
        if self.timer is None:
            self.timer = GLib.timeout_add_seconds(1, self.query)
        self.query()

    def deactivate(self):
        self.reset_request()
        self.generation += 1
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def reset_request(self):
        self.request_serial += 1
        self.sending = False
        self.sent_at = 0
        self.last_status = 0
        self.pending = 0

    def query(self):
        socket = getattr(self._screen, '_ws', None)
        if socket is not self.socket:
            self.socket = socket
            self.generation += 1
            self.reset_request()
        if not socket or not getattr(socket, 'connected', False):
            self.generation += 1
            self.reset_request()
            return True
        now = time.monotonic()
        if self.sending and now - self.sent_at >= 5:
            logging.warning('Tool temperature response timed out; refreshing printer state')
            self.reset_request()
            self.status.set_text(_('Temperature response delayed; refreshing status.'))
            self.status.show()
        if self.pending and now - self.pending < 5:
            return True
        self.pending = now
        self._screen._ws.send_method('printer.objects.query', {'objects': {
            'lugo_tool_temperature': None, 'extruder': ['temperature', 'target'], 'heater_bed': ['temperature', 'target']}},
            self.received, self.generation)
        return True

    def received(self, response, method, params, generation):
        if generation != self.generation:
            return
        self.pending = 0
        self.last_status = time.monotonic()
        status = response.get('result', {}).get('status', {})
        self.state = status.get('lugo_tool_temperature', {})
        active = self.state.get('active', False)
        heater = status.get('extruder', {})
        message = '' if active else _('Available during printing · ').rstrip(' ·')
        if not self.state:
            message = _('Check tool temperature extension connection.')
        self.status.set_visible(bool(message))
        if self.status.get_text() != message:
            self.status.set_text(message)
        for tool, (material, button) in enumerate(self.rows):
            used = self.state.get('used', [None] * 4)[tool]
            name = self.state.get('materials', ['Unknown'] * 4)[tool]
            name = _('Unused') if used is False else (_('Unknown') if name == 'Unknown' else name)
            if material.get_text() != name:
                material.set_text(name)
            value = self.state.get('temperatures', [None] * 4)[tool]
            override = self.state.get('overrides', [None] * 4)[tool]
            mounted=(self._printer.get_stat('gcode_macro TOOL_STATE') or {}).get('active_tool')
            current=f"{heater.get('temperature',0):.0f}°C" if mounted==tool else '—'
            label = '—' if value is None else f'{current}/{value:g}°C'
            if button.get_label() != label:
                button.set_label(label)
            enabled = active and used is not False and value is not None
            if button.get_sensitive() != enabled:
                button.set_sensitive(enabled)
        bed = status.get('heater_bed', {})
        self.bed_target = bed.get('target', 0)
        current = f"{bed.get('temperature', 0):.1f} °C" if bed else '—'
        bed_enabled = bool(bed) and self.state.get('bed_ready', False)
        target = f"{self.bed_target:g} °C" if bed_enabled else _('Preparing') if active else '—'
        if self.bed_current.get_text() != current:
            self.bed_current.set_text(current)
        if self.bed_button.get_label() != target:
            self.bed_button.set_label(target)
        if self.bed_button.get_sensitive() != bed_enabled:
            self.bed_button.set_sensitive(bed_enabled)

    def enter_temperature(self,widget,tool):
        from ks_includes.widgets.keypad import Keypad
        previous=getattr(self,'_design3_inline_keypad',None)
        if previous is not None:self.layout.remove(previous)
        def close(*args):
            if keypad.get_parent():self.layout.remove(keypad)
            self._design3_inline_keypad=None
            self.content.show_all()
        def apply(value):
            current=self.bed_target if tool=='bed' else self.state.get('temperatures',[None]*4)[tool]
            if value is None or current is None:return
            self.adjust_temperature(widget,tool,value-current)
            close()
        keypad=Keypad(self._screen,apply,close)
        self._design3_inline_keypad=keypad
        keypad.ok_btn.set_image(None);keypad.ok_btn.set_label(_('Apply'))
        keypad.set_vexpand(False);keypad.set_valign(Gtk.Align.START)
        keypad.set_size_request(-1,340)
        self.layout.pack_start(keypad,False,True,0);self.content.show_all()

    def adjust_temperature(self, widget, tool, delta):
        if self.sending or time.monotonic() - getattr(self, 'last_status', 0) > 5:
            return
        if tool == 'bed':
            if not self.state.get('bed_ready', False):
                return
            value = self.bed_target
        else:
            if not self.state.get('active') or self.state.get('used', [None] * 4)[tool] is False:
                return
            value = self.state.get('temperatures', [None] * 4)[tool]
        if value is None:
            return
        value = max(0 if tool == 'bed' else 1, value + delta)
        script = f'M140 S{value:g}' if tool == 'bed' else f'LUGO_SET_TOOL_TEMP TOOL={tool} TEMP={value:g}'
        self.sending = True
        self.request_serial += 1
        serial = self.request_serial
        self.sent_at = time.monotonic()
        self.generation += 1  # Ignore pre-command status responses.
        self.pending = 0
        try:
            if tool == 'bed' and self.state.get('live_bed_api'):
                sent = self._screen._ws.send_method(
                    'printer.lugo_tool_temperature.set_bed',
                    {'temperature': value}, self.saved, serial)
            elif tool == 'bed' and self.state.get('active'):
                self.saved({'error': {'message': _('Update the bed temperature extension and restart Klipper.')}}, serial=serial)
                return
            elif tool != 'bed' and self.state.get('live_api'):
                sent = self._screen._ws.send_method(
                    'printer.lugo_tool_temperature.set',
                    {'tool': tool, 'temperature': value}, self.saved, serial)
            else:
                sent = self._screen._ws.send_method('printer.gcode.script', {'script': script}, self.saved, serial)
            if sent is False:
                self.saved({'error': {'message': _('Failed to send command')}}, serial=serial)
        except Exception:
            self.saved({'error': {'message': _('Check printer connection.')}}, serial=serial)

    def saved(self, response, method=None, params=None, serial=None):
        if serial != self.request_serial:
            return
        # Require a fresh target before accepting the next increment.
        self.last_status = 0
        self.sending = False
        if 'error' in response:
            self._screen.show_popup_message(str(response['error'].get('message', _('Temperature change failed'))))
        if self.timer is not None:
            self.query()
