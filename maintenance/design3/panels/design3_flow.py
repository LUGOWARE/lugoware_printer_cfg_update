from gi.repository import Gtk, GLib, Pango
from ks_includes.screen_panel import ScreenPanel
from ks_includes.widgets.keypad import Keypad


class Panel(ScreenPanel):
    """The firmware owns all four rates, including the initial 100%."""
    def __init__(self, screen, title=None):
        super().__init__(screen, title or _('Tool flow'))
        self.active = False
        self.writing = False
        self.pending = self.timer = self.pad = self.rates = None
        self.rows = []
        self.materials = []
        cards = Gtk.Box(homogeneous=True, spacing=4)
        cards.get_style_context().add_class('d3-flow-cards')
        cards.set_margin_start(4)
        cards.set_margin_end(4)
        for i in range(4):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            card.get_style_context().add_class('d3-group')
            card.pack_start(Gtk.Label(label=f'T{i+1}'), False, True, 0)
            card.pack_start(self._gtk.Image('d3-extruder', 30, 30), False, False, 0)
            material = Gtk.Label(label='—')
            material.set_width_chars(1)
            material.set_max_width_chars(7)
            material.set_single_line_mode(True)
            material.set_ellipsize(Pango.EllipsizeMode.END)
            card.pack_start(material, False, True, 0)
            self.materials.append(material)
            buttons = []
            for delta, icon in ((1, 'arrow-up'), (0, None), (-1, 'arrow-down')):
                button = Gtk.Button()
                if icon:
                    button.set_image(self._gtk.Image(icon, 24, 24))
                    button.set_always_show_image(True)
                    button.get_accessible().set_name(f'T{i+1} {delta:+d}%')
                else:
                    button.set_label('—')
                button.set_sensitive(False)
                button.set_size_request(-1, 46 if delta else 56)
                button.connect('clicked', self.change, i, delta)
                card.pack_start(button, False, True, 0)
                buttons.append(button)
            self.rows.append(buttons)
            cards.pack_start(card, True, True, 0)
        self.content.pack_start(cards, False, True, 0)
        self.hint = Gtk.Label(label='1–200%')
        self.hint.set_line_wrap(True)
        self.hint.set_max_width_chars(32)
        self.hint.set_justify(Gtk.Justification.CENTER)
        self.content.pack_start(self.hint, False, False, 4)

    def activate(self):
        self.deactivate()
        self.active = True
        self.query()
        self.timer = GLib.timeout_add_seconds(2, self.query)

    def deactivate(self):
        self.active = False
        if self.timer:
            GLib.source_remove(self.timer)
        self.writing = False
        self.timer = self.pending = self.rates = None
        self.close_pad()
        self.paint()

    def close_pad(self, *args):
        if self.pad is not None:
            self.content.remove(self.pad)
            self.pad = None
        self.hint.set_text('1–200%')
        self.paint()

    def paint(self):
        for i, buttons in enumerate(self.rows):
            rate = self.rates[i] if self.rates else None
            buttons[1].set_label(f'{rate}%' if rate else '—')
            if rate is None:
                self.materials[i].set_text('—')
            for delta, button in zip((1, 0, -1), buttons):
                button.set_sensitive(bool(rate and self.pad is None and not self.writing
                                          and 1 <= rate+delta <= 200))

    def show_materials(self, state):
        names = state.get('materials')
        used = state.get('used')
        for i, label in enumerate(self.materials):
            name = names[i] if isinstance(names, list) and i < len(names) else None
            if isinstance(used, list) and i < len(used) and used[i] is False:
                name = _('Unused')
            elif not isinstance(name, str) or not name.strip():
                name = '—'
            elif name == 'Unknown':
                name = _('Unknown')
            label.set_text(' '.join(name.split()))

    def query(self):
        if self.active and not self.pending:
            self.send()
        return self.active

    def send(self, script=None):
        socket = self._screen._ws
        token = self.pending = object()
        self.writing = bool(script)
        if script:
            self.paint()

        def received(response, *args):
            if not self.active or self.pending is not token:
                return False
            self.pending = None
            self.writing = False
            valid = (socket is self._screen._ws and socket.connected and isinstance(response, dict)
                     and 'result' in response and 'error' not in response)
            if valid and script:
                self.rates = None
                self.paint()
                self.query()
                return False
            try:
                status = response['result']['status'] if valid else {}
                rates = status['lugo_tool_temperature']['flow_rates']
                if (status['print_stats']['state'] not in ('printing', 'paused')
                        or not isinstance(rates, list) or len(rates) != 4
                        or not all(type(v) is int and 1 <= v <= 200 for v in rates)):
                    raise ValueError
                self.rates = tuple(rates)
                self.rate_socket = socket
                self.show_materials(status['lugo_tool_temperature'])
            except (KeyError, TypeError, ValueError):
                self.rates = None
                self.close_pad()
                self.hint.set_text(_('Unable to confirm printer state'))
                if script:
                    self._screen.show_popup_message(_('Check command result'))
            else:
                if self.pad is None:
                    self.hint.set_text('1–200%')
            self.paint()
            return False

        method, params = ('printer.gcode.script', {'script': script}) if script else (
            'printer.objects.query', {'objects': {'lugo_tool_temperature': ['flow_rates', 'materials', 'used'],
                                                  'print_stats': ['state']}})
        GLib.timeout_add_seconds(5, received, None)
        try:
            if not socket or not socket.connected or socket.send_method(method, params, received) is False:
                received(None)
        except Exception:
            received(None)

    def change(self, widget, i, delta):
        if not self.active or self.writing or not self.rates or self.pad is not None:
            return
        if delta:
            self.apply_rate(i, self.rates[i]+delta)
            return
        self.hint.set_text(f'T{i+1}   ·   1–200%')
        self.pad = Keypad(self._screen, lambda value: self.apply_rate(i, value), self.close_pad, entry_max=3)
        self.pad.ok_btn.set_image(None)
        self.pad.ok_btn.set_label(_('Apply'))
        self.pad.set_size_request(-1, 330)
        self.content.pack_start(self.pad, False, True, 0)
        self.pad.show_all()
        self.paint()

    def apply_rate(self, i, value):
        if not (1 <= value <= 200 and int(value) == value):
            self._screen.show_popup_message(_('Invalid Number') + ' · 1–200%')
            return
        if (not self.active or not self.rates or self.writing or self.rate_socket is not self._screen._ws
                or not self.rate_socket.connected):
            self._screen.show_popup_message(_('Unable to confirm printer state'))
            return
        self.close_pad()
        self.send(f'SET_TOOL_FLOW TOOL={i} RATE={int(value)}')
