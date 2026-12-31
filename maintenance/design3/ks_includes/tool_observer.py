"""Screen-owned read-only observer. Never initiates a test or renews a motor lease."""
import logging
from time import monotonic
from gi.repository import Gtk, GLib

CONTROL = 'printer.lugo_diagnostics.control'


def allowed(method, params):
    if method == CONTROL:
        return params.get('action', 'status') in ('sensor', 'status', 'stop', 'tool_poll')
    if method == 'printer.gcode.script':
        return str(params.get('script', '')).strip().upper() in ('TURN_OFF_HEATERS', 'M112')
    return method in {
        'printer.emergency_stop', 'printer.objects.query', 'printer.objects.subscribe',
        'printer.objects.list', 'printer.info', 'server.info', 'server.connection.identify',
        'server.files.list', 'server.files.get_directory', 'server.files.metadata',
        'server.files.roots', 'server.temperature_store', 'server.gcode_store',
        'machine.system_info', 'machine.update.status', 'machine.device_power.devices',
        'server.history.list', 'server.config', 'printer.gcode.help',
    }


class TestObserver:
    def __init__(self, base):
        self.base, self.screen = base, base._screen
        self.screen.tool_observer = self
        self.ws = None
        self.epoch = None
        self.run = ''
        self.busy = False
        self.checked = False
        self.serial = 0
        self.deadline = 0
        self.blocked = {}
        self.buttons = []
        bar = base.action_bar
        for icon, title, callback in (
                ('diagnostics-check', _('Tool change test'), self.open),
                ('stop', _('Stop test'), self.stop),
                ('cool-down', _('Turn off heaters'), self.cool)):
            b = Gtk.Button()
            b.set_image(base._gtk.Image(icon, 25, 25))
            b.set_always_show_image(True)
            b.set_tooltip_text(title)
            b.get_accessible().set_name(title)
            b.set_size_request(50, 52)
            b.set_halign(Gtk.Align.CENTER)
            b.connect('clicked', callback)
            bar.pack_start(b, False, False, 0)
            bar.reorder_child(b, 4 + len(self.buttons))
            b.show_all()
            b.set_no_show_all(True)
            b.hide()
            self.buttons.append(b)
        self.buttons[1].get_style_context().add_class('destructive-action')
        self.buttons[0].set_image_position(Gtk.PositionType.TOP)
        GLib.idle_add(self.first_query)
        GLib.timeout_add(1000, self.tick)

    def first_query(self):
        self.tick()
        return False

    def open(self, *_):
        if self.busy:
            if not hasattr(self.base.current_panel, '_tool_page'):
                self.screen.show_panel('diagnostics', title=_('Diagnostics'))
            panel = self.base.current_panel
            if hasattr(panel, '_tool_page'):
                panel._tool_page.set_visible_child_name('tools')
                panel.request()

    def stop(self, *_):
        if self.busy and self.ws and self.ws is self.screen._ws:
            panel = getattr(self.base, 'current_panel', None)
            if hasattr(panel, '_tool_page'):
                panel._accepted = False
                panel._rpc += 1
                panel.pending = False
            self.serial += 1
            self.deadline = 0
            self.ws.send_method(CONTROL, {'action':'stop'})

    def cool(self, *_):
        if self.busy and self.ws and self.ws is self.screen._ws:
            self.stop()
            self.ws.send_method('printer.gcode.script', {'script':'TURN_OFF_HEATERS'})

    def lock(self, value):
        if self.busy == value:
            return
        self.busy = value
        for button in self.buttons:
            button.set_visible(value)
        if value:
            self.limit()
        else:
            for w, (previous, handler) in self.blocked.items():
                if w.handler_is_connected(handler):
                    w.disconnect(handler)
                w.set_sensitive(previous)
            self.blocked.clear()
        self.base.update_action_bar()

    def limit(self):
        if not self.busy:
            return
        def freeze(w):
            if w not in self.blocked:
                previous = w.get_sensitive()
                def hold(widget, *_):
                    if self.busy and widget.get_sensitive():
                        widget.set_sensitive(False)
                self.blocked[w] = (previous, w.connect('notify::sensitive', hold))
            if w.get_sensitive():
                w.set_sensitive(False)
        def visit(w):
            if getattr(w, 'test_navigation', False):
                return
            if isinstance(w, (Gtk.Button, Gtk.Entry, Gtk.ComboBox, Gtk.Switch,
                              Gtk.Scale, Gtk.EventBox, Gtk.DrawingArea, Gtk.TextView)):
                freeze(w)
            elif isinstance(w, Gtk.Container):
                for child in w.get_children():
                    visit(child)
        b = self.base
        freeze(b.design3_led)
        freeze(b.control['printer_select'])
        p = getattr(b, 'current_panel', None)
        if p and not hasattr(p, '_tool_page'):
            visit(p.content)
        for dialog in list(getattr(self.screen, 'dialogs', ())):
            if not getattr(dialog, 'test_emergency', False) and dialog.get_visible():
                b._gtk.remove_dialog(dialog)

    def enter(self):
        # A newly restored dashboard must not accept input before its first
        # live state. Keep startup/error panels usable without a ready MCU.
        ws = getattr(self.screen, '_ws', None)
        if (getattr(self.base._printer, 'state', None) == 'ready'
                and getattr(ws, 'connected', False)
                and (not self.checked or self.ws is not ws
                     or getattr(ws, 'tool_epoch', 0) != self.epoch)):
            self.poll()
        self.limit()

    def observe(self, state, ws):
        if ws is not self.screen._ws or type(state.get('active')) is not bool:
            return
        self.serial += 1
        self.deadline = 0
        self.checked = True
        active = state['active'] and state.get('kind') == 'toolchange'
        run = state.get('tool_run_id')
        ws.tool_observer = self
        self.ws, self.epoch = ws, getattr(ws, 'tool_epoch', 0)
        self.run = run if active and isinstance(run, str) and len(run)==32 else ''
        self.lock(active)
        if active:
            data = state.get('data') or {}
            done, total = data.get('done',0), data.get('total',0)
            label = '%d%%' % (100 * done // total) if total else '…'
            if self.buttons[0].get_label() != label:
                self.buttons[0].set_label(label)

    def tick(self):
        if getattr(self.screen, 'tool_observer', None) is not self:
            return False
        try:
            self.poll()
        except Exception:
            logging.exception('Tool test status unavailable')
        return True

    def poll(self):
        ws = getattr(self.screen, '_ws', None)
        epoch = getattr(ws, 'tool_epoch', 0)
        if ws is not self.ws or epoch != self.epoch or not getattr(ws, 'connected', False):
            self.checked = False
            self.epoch = epoch
            self.ws, self.run, self.deadline = ws, '', 0
            self.serial += 1
        if not ws or not ws.connected:
            return
        ws.tool_observer = self
        if (not getattr(self, 'checked', False)
                and getattr(getattr(self.base, '_printer', None), 'state', None) == 'ready'
                and getattr(self.base, 'current_panel', None) is not None):
            self.lock(True)
        if self.deadline > monotonic():
            return
        self.serial += 1
        seq = self.serial
        params = {'action':'status'}
        if self.run:
            params['view_run_id'] = self.run
        self.deadline = monotonic()+2.5
        def received(reply, *_):
            if seq != self.serial or ws is not self.screen._ws or not ws.connected or epoch != getattr(ws, "tool_epoch", 0):
                return
            result = (reply or {}).get('result')
            if isinstance(result, dict):
                self.observe(result, ws)
        ws.send_method(CONTROL, params, received)
        self.limit()
