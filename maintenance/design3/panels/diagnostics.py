"""User-started diagnostics UI. Polling only until the user confirms a test."""
import json
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib
from ks_includes.screen_panel import ScreenPanel


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        super().__init__(screen, title or _('Diagnostics'))
        self.timer = None
        self.sensor_timer = None
        self.sensor_pending = False
        self.pending = False
        self.state = {}
        self.last_serial = None
        self.buttons = {}
        self.details = {}
        self.result_buttons = {}
        self.progress_bars = {}
        self.progress_labels = {}
        self.names = {'sensor': _('Toolhead sensor test'), 'heater': _('Nozzle heater test'),
                      'motor': _('Motor test'), 'probe': _('Probe test'), 'fan': _('Fan test')}
        self.instructions = {
            'heater': _('Tests the configured nozzle heaters. Remove the toolhead and start below 50°C.'),
            'motor': _('Park and remove the toolhead before this test'),
            'probe': _('Clear the bed and remove the toolhead. After HOME_CHECK, checks deployment 10 times and measures 10 sets of 3 samples at the bed center. Probe speed is unchanged. No mesh or offset is saved.'),
            'fan': _('Please check that the fans are actually running.'),
            'sensor': _('Press and release the switch to view its current state.')}
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.get_style_context().add_class('lugo-diagnostics')
        outer.set_margin_start(8)
        outer.set_margin_end(8)
        self.summary = Gtk.Label(label=_('Checking printer status…'), xalign=0, wrap=True)
        outer.pack_start(self.summary, False, False, 0)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for kind, name in self.names.items():
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class('diagnostic-card')
            head = Gtk.Box(spacing=8)
            heading = Gtk.Label(label=name, xalign=0, hexpand=True)
            from ks_includes.lugo_layout import single_line
            single_line(heading)
            head.pack_start(heading, True, True, 0)
            card.pack_start(head, False, False, 0)
            detail = Gtk.Label(label=_('Checking printer status…') if kind == 'sensor' else _('Not tested'), xalign=0, wrap=True)
            single_line(detail)
            if kind == 'sensor':
                detail.set_xalign(1)
                status_row = Gtk.Box(spacing=8)
                self.sensor_indicator = Gtk.Label(label='●')
                self.sensor_indicator.get_style_context().add_class('sensor-indicator')
                self.sensor_indicator.get_style_context().add_class('sensor-unknown')
                status_row.pack_end(detail, False, False, 0)
                status_row.pack_end(self.sensor_indicator, False, False, 0)
                card.pack_start(status_row, False, False, 0)
            else:
                card.pack_start(detail, False, False, 0)
            self.details[kind] = detail
            if kind != 'sensor':
                start = Gtk.Button(label=_('Start test'))
                start.connect('clicked', self.confirm, kind)
                result = Gtk.Button(label=_('View results'))
                result.set_sensitive(False)
                result.connect('clicked', self.show_result, kind)
                controls = Gtk.Box(spacing=8)
                controls.pack_start(start, True, True, 0)
                controls.pack_start(result, True, True, 0)
                controls.set_homogeneous(True)
                for button in (start, result):
                    button.set_hexpand(True)
                    single_line(button.get_child())
                card.pack_start(controls, False, False, 0)
                progress = Gtk.ProgressBar()
                progress.set_show_text(False)
                progress.set_fraction(0)
                progress.set_text('0%')
                overlay = Gtk.Overlay()
                overlay.add(progress)
                value_label = Gtk.Label(label='0%')
                value_label.set_halign(Gtk.Align.CENTER)
                value_label.set_valign(Gtk.Align.CENTER)
                value_label.get_style_context().add_class('diagnostic-percent')
                overlay.add_overlay(value_label)
                overlay.set_overlay_pass_through(value_label, True)
                card.pack_start(overlay, False, False, 0)
                self.progress_labels[kind] = value_label
                self.progress_bars[kind] = progress
                self.buttons[kind], self.result_buttons[kind] = start, result
            rows.pack_start(card, False, False, 0)
        scroll = self._gtk.ScrolledWindow()
        scroll.add(rows)
        outer.pack_start(self.tool_panel(rows, scroll), True, True, 0)
        self.stop_button = Gtk.Button(label=_('Stop test'))
        self.stop_button.connect('clicked', self.stop)
        self.stop_button.set_sensitive(False)
        self._tool_size(self.stop_button, 19, 58)
        outer.pack_end(self.stop_button, False, False, 0)
        css = Gtk.CssProvider()
        css.load_from_data(b'\n            .lugo-diagnostics .diagnostic-card { background-color: #252525;\n                border: 0; border-radius: .25em; padding: 10px; }\n            .lugo-diagnostics button { background-image: none; background-color: #252525;\n                border: 1px solid #252525; border-radius: .25em; padding: 8px;\n                box-shadow: none; }\n            .lugo-diagnostics button:active { background-color: #424242; }\n            .lugo-diagnostics .diagnostic-percent { color: #e2e2e2; font-weight: bold;\n                text-shadow: 0 1px 2px #000000; }\n            .lugo-diagnostics .sensor-indicator { font-size: 1.35em; }\n            .lugo-diagnostics .sensor-off { color: #000000; }\n            .lugo-diagnostics .sensor-on { color: #2196f3; }\n            .lugo-diagnostics .sensor-unknown { color: #888888; }\n            .lugo-diagnostics button:disabled { color: #888888; }\n            .lugo-diagnostics progressbar trough { min-height: 30px;\n                background-color: #1c1c1c; border-radius: .25em; }\n            .lugo-diagnostics progressbar progress { min-height: 30px;\n                background-color: #2f5631; border-radius: .25em; }\n        \n.fan_controls button,\n.fine-card button,\n.lugo-temperature-control button,\n.lugo-diagnostics .diagnostic-card button,\n.lugo-theme .frame-item button,\n.lugo-theme .tz-current button,\n.lugo-settings .frame-item button { background-color: #1f1f1f; }\n.fan_controls button:active,\n.fan_controls button:checked,\n.fan_controls button.selected,\n.fan_controls button.lugo-selected,\n.fan_controls button.button_active,\n.fan_controls button.lugo-tapped,\n.fine-card button:active,\n.fine-card button:checked,\n.fine-card button.selected,\n.fine-card button.lugo-selected,\n.fine-card button.button_active,\n.fine-card button.lugo-tapped,\n.lugo-temperature-control button:active,\n.lugo-temperature-control button:checked,\n.lugo-temperature-control button.selected,\n.lugo-temperature-control button.lugo-selected,\n.lugo-temperature-control button.button_active,\n.lugo-temperature-control button.lugo-tapped,\n.lugo-diagnostics .diagnostic-card button:active,\n.lugo-diagnostics .diagnostic-card button:checked,\n.lugo-diagnostics .diagnostic-card button.selected,\n.lugo-diagnostics .diagnostic-card button.lugo-selected,\n.lugo-diagnostics .diagnostic-card button.button_active,\n.lugo-diagnostics .diagnostic-card button.lugo-tapped,\n.lugo-theme .frame-item button:active,\n.lugo-theme .frame-item button:checked,\n.lugo-theme .frame-item button.selected,\n.lugo-theme .frame-item button.lugo-selected,\n.lugo-theme .frame-item button.button_active,\n.lugo-theme .frame-item button.lugo-tapped,\n.lugo-theme .tz-current button:active,\n.lugo-theme .tz-current button:checked,\n.lugo-theme .tz-current button.selected,\n.lugo-theme .tz-current button.lugo-selected,\n.lugo-theme .tz-current button.button_active,\n.lugo-theme .tz-current button.lugo-tapped,\n.lugo-settings .frame-item button:active,\n.lugo-settings .frame-item button:checked,\n.lugo-settings .frame-item button.selected,\n.lugo-settings .frame-item button.lugo-selected,\n.lugo-settings .frame-item button.button_active,\n.lugo-settings .frame-item button.lugo-tapped,\n.lugo-extrusion button.lugo-inner-control:active,\n.lugo-extrusion button.lugo-inner-control:checked,\n.lugo-extrusion button.lugo-inner-control.selected,\n.lugo-extrusion button.lugo-inner-control.lugo-selected,\n.lugo-extrusion button.lugo-inner-control.button_active,\n.lugo-extrusion button.lugo-inner-control.lugo-tapped { background-color: #424242; }\n')
        def style(widget):
            widget.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER+1)
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    style(child)
        style(outer)
        self.content.add(outer)

    @staticmethod
    def _tool_size(widget, pixels, height=0):
        provider = Gtk.CssProvider()
        provider.load_from_data(('* { font-size: %dpx; }' % pixels).encode())
        target = widget.get_child() if isinstance(widget, Gtk.Button) else widget
        target.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 20)
        if isinstance(target, Gtk.Label):
            from gi.repository import Pango
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_size_new_absolute(pixels * Pango.SCALE))
            target.set_attributes(attrs)
            target.set_line_wrap(True)
            target.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            target.set_justify(Gtk.Justification.CENTER)
            target.set_max_width_chars(30)
        if height:
            widget.set_size_request(-1, height)

    def tool_panel(self, rows, scroll):
        self._restoring = False
        self._show_running = True
        self._owner_socket = None
        self._accepted = False
        self._tool_count = 1
        self._tool_token = None
        self._tool_confirming = False
        self._rpc = 0
        self._tool_page = Gtk.Stack()
        self._tool_page.add_named(scroll, 'list')
        self._tool_open = Gtk.Button(label=_('Tool change test')+'   ›')
        self._tool_open.connect('clicked', lambda *_: self._tool_page.set_visible_child_name('tools'))
        rows.pack_start(self._tool_open, False, False, 0)
        rows.reorder_child(self._tool_open, 1)
        self._tool_size(self._tool_open, 19, 60)
        self._mount_detected = None
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        page.get_style_context().add_class('lugo-rack-page')
        self._count_pad = None
        heading = Gtk.Label(label=_('Tool change test'), wrap=True)
        self._tool_size(heading, 21, 38)
        page.pack_start(heading, False, False, 0)
        box = Gtk.Grid(column_homogeneous=True, column_spacing=2, row_spacing=9, hexpand=True)
        self._tools = []
        for i in range(4):
            button = Gtk.ToggleButton(label='T%d' % (i+1))
            button.connect('toggled', self.tool_refresh)
            self._tool_size(button, 22, 66)
            self._tools.append(button)
            box.attach(button, i, 0, 1, 1)
        self._cycles = Gtk.Button(label='')
        self._cycles.connect('clicked', self._edit_count)
        self._tool_size(self._cycles, 21)
        self._cycles.get_child().set_max_width_chars(8)
        box.attach(self._cycles, 1, 1, 2, 1)
        for delta, icon in ((-1, 'arrow-down'), (1, 'arrow-up')):
            arrow = Gtk.Button()
            arrow.set_image(self._gtk.Image(icon, 26, 26))
            arrow.set_always_show_image(True)
            arrow.set_size_request(-1, 66)
            arrow.connect('clicked', self.tool_adjust, delta)
            box.attach(arrow, 0 if delta < 0 else 3, 1, 1, 1)
        page.pack_start(box, False, False, 0)
        self._heat = Gtk.CheckButton()
        self._heat.add(Gtk.Label(label=_('Preheat on tool change')+'  200°C', wrap=True))
        self._tool_size(self._heat, 19, 60)
        self._heat.set_hexpand(True)
        self._heat.set_halign(Gtk.Align.FILL)
        self._heat.get_style_context().add_class('lugo-rack-preheat')
        # GTK draws the check mark in a child CSS node.
        check_css = Gtk.CssProvider()
        check_css.load_from_data(b'''
            .lugo-rack-page { background-color: #222; border-radius: 8px; padding: 7px; }
            .lugo-rack-page button {
                background-image: none; background-color: #303030; border: 1px solid #3a3a3a;
                border-radius: 7px; margin: 3px; padding: 4px; box-shadow: none;
            }
            .lugo-rack-page button:active, .lugo-rack-page button:checked {
                background-color: #555; border-color: #bcbcbc;
            }
            checkbutton.lugo-rack-preheat check {
                min-width: 18px; min-height: 18px; padding: 0; margin-right: 10px;
                border-radius: 4px; border: 1px solid #aaaaaa;
            }
            checkbutton.lugo-rack-preheat check:checked {
                background-image: none; background-color: #1565c0;
                border-color: #64b5f6; color: white;
            }
        ''')
        screen = self._heat.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, check_css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 20)
        self._heat.connect('destroy', lambda *_: Gtk.StyleContext.remove_provider_for_screen(screen, check_css))
        page.pack_start(self._heat, False, False, 0)
        self._tool_status = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._tool_size(self._tool_status, 20, 68)
        page.pack_start(self._tool_status, False, False, 0)
        self._tool_bar = Gtk.ProgressBar(show_text=True)
        self._tool_size(self._tool_bar, 18)
        page.pack_start(self._tool_bar, False, False, 0)
        self._cleared_test = None
        self._tool_reset = Gtk.Button(label=_('Reset test'))
        self._tool_reset.set_no_show_all(True)
        self._tool_reset.connect('clicked', self.reset_test)
        self._tool_size(self._tool_reset, 19, 58)
        actions = Gtk.Box(spacing=4, homogeneous=True)
        actions.set_margin_top(5)  # Approximately 4 pt at 96 dpi.
        actions.pack_start(self._tool_reset, True, True, 0)
        self._tool_start = Gtk.Button(label=_('Start test'))
        self._tool_start.connect('clicked', self.tool_confirm)
        self._tool_size(self._tool_start, 20, 66)
        actions.pack_start(self._tool_start, True, True, 0)
        page.pack_start(actions, False, False, 0)
        scroller = self._gtk.ScrolledWindow()
        scroller.add(page)
        self._tool_page.add_named(scroller, 'tools')
        self._tool_page.set_visible_child_name('list')
        self._tool_settings = [box, self._heat]
        self.tool_refresh()
        return self._tool_page

    def _can_edit_count(self):
        return (self.state.get('active') is False and self.state.get('tool_test_version') == 1
                and not self._tool_token and not self._tool_confirming)

    def _edit_count(self, button):
        if not self._can_edit_count() or self._tool_page.get_visible_child_name() != 'tools':
            return
        if self._count_pad is None:
            from ks_includes.widgets.keypad import Keypad

            class CountPad(Keypad):
                def get_value(self):
                    raw = self.entry.get_text()
                    if raw.isascii() and raw.isdigit() and 1 <= len(raw) <= 4 and 1 <= int(raw) <= 1000:
                        return int(raw)
                    return None

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            label = Gtk.Label(label=_('Tool change test') + '  ·  1–1000')
            self._tool_size(label, 19, 58)
            box.pack_start(label, False, False, 0)
            pad = self._count_pad = CountPad(self._screen, self._apply_count, self._close_count,
                                             entry_max=5, error_msg=_('Invalid Number') + ' (1–1000)')
            for child in pad.get_children():
                if isinstance(child, Gtk.Grid):
                    dot = child.get_child_at(2, 3)
                    if dot is not None:
                        dot.set_sensitive(False)
                        dot.set_label('')
            box.pack_start(pad, False, False, 0)
            self._tool_page.add_named(box, 'count')
            box.show_all()
        self._count_pad.clear()
        self._count_pad.entry.set_placeholder_text(str(self._tool_count))
        self._tool_page.set_visible_child_name('count')

    def _close_count(self, *args):
        if self._tool_page.get_visible_child_name() == 'count':
            self._count_pad.clear()
            self._tool_page.set_visible_child_name('tools')

    def _apply_count(self, value):
        if self._tool_page.get_visible_child_name() != 'count':
            return
        if self._can_edit_count() and type(value) is int and 1 <= value <= 1000:
            self._tool_count = value
            self.tool_refresh(self._cycles)
        self._close_count()

    def back(self):
        if self._tool_page.get_visible_child_name() == 'count':
            self._close_count()
            return True
        if self._tool_page.get_visible_child_name() == 'tools':
            if not self._tool_token or self._handed_over():
                self._tool_page.set_visible_child_name('list')
            return True
        return False

    def tool_adjust(self, button, delta):
        self._tool_count = min(1000, max(1, self._tool_count + delta))
        self.tool_refresh(button)

    def tool_mask(self):
        return sum(1 << i for i, b in enumerate(self._tools) if b.get_active())

    def reset_test(self, button):
        # Clear only the completed run on this panel. Never issue motion,
        # unlock a heater, acknowledge a fault or discard the incident log.
        result = self.state.get('result') or {}
        if (self.state.get('active') is not False or self._tool_token or self._tool_confirming
                or result.get('kind') != 'toolchange' or result.get('outcome') not in ('failed', 'stopped')):
            return
        self._cleared_test = (result['serial'], result.get('timestamp'))
        self.tool_refresh()
        if self._mount_detected is True:
            self.dialog(_('Tool change test'), _('Park the mounted tool before starting the test.'))

    def _handed_over(self):
        s = self.state
        run = s.get('tool_run_id')
        return (s.get('active') is True and s.get('kind') == 'toolchange'
                and s.get('tool_supervision_version') == 1 and s.get('tool_supervised') is True
                and isinstance(run, str) and len(run) == 32)

    def tool_refresh(self, *args):
        if getattr(self, '_restoring', False):
            return
        if not hasattr(self, '_tool_settings'):
            return
        if self.state.get('active') and self.state.get('kind') == 'toolchange':
            data = self.state.get('data') or {}
            if all(k in data for k in ('mask','count','heat')):
                self._restoring = True
                try:
                    self._tool_count = data['count']
                    for i, tool in enumerate(self._tools):
                        tool.set_active(bool(data['mask'] & (1 << i)))
                    self._heat.set_active(bool(data['heat']))
                finally:
                    self._restoring = False
        mask = self.tool_mask()
        self._cycles.get_child().set_text(_('{count} cycles').format(count=self._tool_count))
        active = self.state.get('active')
        if active and self._count_pad is not None:
            self._close_count()
        enabled = (active is False and self.state.get('tool_test_version') == 1
                   and not self._tool_token and not self._tool_confirming)
        for widget in self._tool_settings:
            widget.set_sensitive(bool(enabled))
        result = self.state.get('result') or {}
        cleared = self._cleared_test == (result.get('serial'), result.get('timestamp'))
        retry = (result.get('kind') == 'toolchange' and not cleared
                 and result.get('outcome') in ('failed','stopped'))
        self._tool_reset.set_visible(bool(retry and enabled))
        self._tool_start.set_sensitive(bool(enabled and mask))
        self._tool_open.set_sensitive(bool(self.state.get('tool_test_version') == 1))
        if active and self.state.get('kind') == 'toolchange':
            d = self.state['data']
            phase = {'homing': _('Homing XYZ'), 'dock': _('Docking'), 'heating': _('Heating'), 'park': _('Parking')}
            text = phase.get(self.state['phase'], _('Test running'))
            if self.state['phase'] != 'homing' and d.get('tool'):
                text = 'T%d · %s' % (d['tool'], text)
            if self.state['phase'] == 'heating':
                title = GLib.markup_escape_text(text)
                markup = '<span weight="bold">%s</span>' % title
                if d.get('temps'):
                    temps = ' / '.join('%.1f°C' % t for t in d['temps'])
                    markup += '\n<span weight="bold">%s</span>' % temps
                self._tool_status.set_markup(markup)
            else:
                self._tool_status.set_text(text)
            self._tool_bar.set_fraction(d['done']/d['total'])
            self._tool_bar.set_text('%d / %d' % (d['done'],d['total']))
            if getattr(self, '_show_running', True):
                self._tool_page.set_visible_child_name('tools')
                self._show_running = False
        elif args or not self._tool_token:
            self._tool_status.set_text(' → '.join('T%d' % (i+1) for i in range(4) if mask & (1 << i)))
            self._tool_bar.set_fraction(0)
            self._tool_bar.set_text('0 / %d' % (bin(mask).count('1')*self._tool_count))
            result = self.state.get('result') or {}
            if (not cleared and result.get('kind') == 'toolchange' and not args and
                    result['data']['mask'] == mask and result['data']['count'] == self._tool_count):
                self.tool_result(result)

    def tool_result(self, result):
        data = result['data']
        self._tool_bar.set_fraction(data['done']/data['total'])
        self._tool_bar.set_text('%d / %d' % (data['done'],data['total']))
        self._tool_status.set_text(_(result['message']))

    def tool_confirm(self, button):
        if self._tool_confirming or self._tool_token or self.state.get('active') is not False or not self.tool_mask():
            return
        if self._mount_detected is True:
            self.dialog(_('Tool change test'), _('Park the mounted tool before starting the test.'))
            return
        self._tool_confirming = True
        self.tool_refresh()
        socket = self._screen._ws
        serial = self.state['serial']
        mask, count, heat = self.tool_mask(), self._tool_count, int(self._heat.get_active())
        text = ' → '.join('T%d' % (i+1) for i in range(4) if mask & (1 << i))
        text += ' · ' + _('{count} cycles').format(count=count)
        text += '\n\n'+_('XYZ will home automatically and Z will rise to a safe height.\nStarting the test automatically turns off existing preheat.\n\nRemove previous prints and clear the bed and travel path.\nConfirm the mount is empty and each selected tool is in its own dock.\n\nStay nearby. Stop takes effect after the current move.')
        if heat:
            text += '\n\n'+_('Each tool is picked up, preheated to 200°C and parked automatically.\nHot surfaces. Do not touch the tools.')
        def begin():
            import uuid
            if (self.timer is None or self._screen._ws is not socket or not self._tool_confirming
                    or self._tool_token or self.state.get('serial') != serial or self.state.get('active')):
                return
            if self._mount_detected is True:
                self.dialog(_('Tool change test'), _('Park the mounted tool before starting the test.'))
                return
            self._owner_socket = socket
            self._owner_epoch = getattr(socket, 'tool_epoch', 0)
            self._accepted = False
            self._show_running = True
            self._tool_token = uuid.uuid4().hex
            self.stop_button.set_sensitive(True)
            self.request('tool_start', extra=dict(token=self._tool_token, serial=serial,
                         mask=mask, count=count, heat=heat, confirmed=1, auto_home=1, supervised=1))
        self.dialog(_('Tool change test'), text, begin)

    def dialog(self, title, body, callback=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.pack_start(Gtk.Label(label=title, wrap=True), False, False, 0)
        label = Gtk.Label(label=body, wrap=True, xalign=.5, yalign=.5,
                          justify=Gtk.Justification.CENTER, hexpand=True, vexpand=True)
        if title == _('Tool change test'):
            self._tool_size(label, 17)
        scroll = self._gtk.ScrolledWindow()
        scroll.add(label)
        box.pack_start(scroll, True, True, 0)
        buttons = [{'name': _('Start test'), 'response': Gtk.ResponseType.OK, 'style': 'diagnostic-confirm'},
                   {'name': _('Cancel'), 'response': Gtk.ResponseType.CANCEL, 'style': 'diagnostic-confirm'}] if callback else [
                       {'name': _('Confirm'), 'response': Gtk.ResponseType.CLOSE, 'style': 'diagnostic-confirm'}]
        def answer(dialog, response):
            self._gtk.remove_dialog(dialog)
            if callback and response == Gtk.ResponseType.OK:
                callback()
            if self._tool_confirming and title == _('Tool change test'):
                self._tool_confirming = False
                self.tool_refresh()
        popup = self._gtk.Dialog(title, buttons, box, answer)
        if callback:
            self.neutral_confirm(popup, Gtk.ResponseType.OK)
            self.neutral_confirm(popup, Gtk.ResponseType.CANCEL)
        else:
            self.neutral_confirm(popup)

    def neutral_confirm(self, popup, response=Gtk.ResponseType.CLOSE):
        button = popup.get_widget_for_response(response)
        css = Gtk.CssProvider()
        css.load_from_data(b'''
            button.diagnostic-confirm, button.diagnostic-confirm:focus {
                background-image: none; background-color: #252525;
                border: 0; border-image: none; border-radius: .25em;
                box-shadow: none; }
            button.diagnostic-confirm:active { background-color: #424242;
                border: 0; box-shadow: none; }
        ''')
        button.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 10)

    def confirm(self, button, kind):
        self.dialog(self.names[kind], self.instructions[kind], lambda: self.request('start', kind))

    def request(self, action='status', kind=None, extra=None):
        if self.pending and action == 'status':
            return True
        params = {'action': action}
        if extra:
            params.update(extra)
        if getattr(self, '_owner_socket', None) is not self._screen._ws or (
                getattr(self, '_owner_epoch', 0) != getattr(self._screen._ws, 'tool_epoch', 0)):
            self._tool_token = None
        if action == 'status' and self._tool_token and self._accepted:
            params.update(action='tool_poll', token=self._tool_token)
        if kind:
            params['kind'] = kind
        if action == 'start':
            for button in self.buttons.values():
                button.set_sensitive(False)
        self.pending = True
        self._rpc += 1
        seq = self._rpc
        ws = self._screen._ws
        epoch = getattr(ws, 'tool_epoch', 0)
        def received(reply=None, *args):
            if seq != self._rpc or not self.pending:
                return False
            if not reply or ws is not self._screen._ws or epoch != getattr(ws, 'tool_epoch', 0):
                self.pending = False
                self._tool_token = None
                self.state = {}
                self.summary.set_text(_('Check printer connection.'))
                self._tool_reset.hide()
                self._tool_start.set_sensitive(False)
                return False
            state = reply.get('result') or {}
            if action == 'tool_start':
                self._accepted = ('error' not in reply and state.get('active') is True
                                  and state.get('kind') == 'toolchange')
                if not self._accepted:
                    self._tool_token = None
            self.response(reply, action=action)
            observer = getattr(self._screen, 'tool_observer', None)
            if observer and action in ('tool_start','stop'):
                observer.observe(state, ws)
            if action == 'tool_start' and self._accepted and self._tool_token:
                self.request()
            return False
        GLib.timeout_add(2500, received)
        try:
            if not ws or ws.send_method('printer.lugo_diagnostics.control', params, received) is False:
                received()
        except Exception:
            received()
        return True

    def response(self, response, method=None, params=None, action='status'):
        self.pending = False
        if 'error' in response:
            error = response['error']
            message = error.get('message', str(error)) if isinstance(error, dict) else str(error)
            self.summary.set_text(_(message))
            if action != 'status':
                self.dialog(_('Check printer readiness'), _(message))
            return
        self.state = response.get('result', {})
        active = self.state.get('active', False)
        if not active or self.state.get('kind') != 'toolchange' or self._handed_over():
            self._tool_token = None
        self.tool_refresh()
        self.summary.set_text((_('Test running') + f" · {self.state.get('elapsed', 0):.0f}s")
                              if active else _('Select a test. Each test requires confirmation.'))
        for kind, button in self.buttons.items():
            button.set_sensitive(not active)
            result = self.state.get('results', {}).get(kind)
            self.result_buttons[kind].set_sensitive(bool(result))
            self.details[kind].set_text((_('Last test date') + ': ' + result.get('timestamp', '—')) if result else _('Not tested'))
        kind = self.state.get('kind')
        data = self.state.get('data', {})
        sensor = self.state.get('toolhead_sensor')
        self.update_sensor(sensor)
        if active and kind in self.details:
            phase = self.state.get('phase')
            text = _('Test running')
            activity = ''
            if kind == 'heater':
                activity = _('Cooling heaters') if phase == 'heater_cooling' else (
                    _('Heating H2') if data.get('stage') == 3 else _('Heating H1'))
            elif kind == 'probe':
                activity = (_('Deployment check') + f" {data.get('deployment_cycles',0)}/10"
                            if data.get('schema') == 4 and data.get('activity') == 'deployment' else
                            _('Measurements') + f" {data.get('sets',0)}/10 × 3" if data.get('schema') == 4 else
                            _('Measurements') + f" {len(data.get('samples', []))}/10")
            elif kind == 'motor':
                segment = data.get('segment', 0)
                labels = {'position':_('Positioning'), 'x':_('X-axis motion'), 'y':_('Y-axis motion'),
                          'diagonal_a':_('Diagonal motion'), 'diagonal_b':_('Diagonal motion'),
                          'z_down':_('Z-axis motion') + ' ↓', 'z_up':_('Z-axis motion') + ' ↑', 'z_finish':_('Z-axis motion') + ' ↕', 'z_repeat':_('Z-axis motion') + ' ↕'}
                labels['ellipse'] = _('Motor test - circular')
                for corner in range(1,5):
                    labels['infill_'+str(corner)] = _('Diagonal motion') + f' {corner}/4'
                activity = labels.get(data.get('activity'), _('Positioning'))
                if str(data.get('activity','')).startswith('infill_'):
                    activity += f" · {data.get('cycle',0)}/50"
                if data.get('activity') == 'z_repeat':
                    activity += f" {data.get('cycle',0)}/20"
                if data.get('activity') in ('x','y','diagonal_a','diagonal_b','ellipse'):
                    activity += f" {data.get('cycle',0)}/5"
            elif kind == 'fan':
                if phase == 'fan_heating':
                    activity = _('Heating nozzle to 50°C')
                elif phase == 'fan_nozzle':
                    activity = _('Nozzle fan check (5 s)')
                else:
                    activity = _('Part cooling fan')
                    activity += f" {data.get('percent', 0)}%"
            if activity:
                text += ' - ' + activity
            if phase == 'homing':
                text = _('Checking home position…')
            self.details[kind].set_text(text)
        for test_kind, bar in self.progress_bars.items():
            running = active and kind == test_kind
            record = self.state.get('results', {}).get(test_kind, {})
            values = data if running else record.get('data', {})
            elapsed = self.state.get('elapsed', 0) if running else record.get('duration', 0)
            phase = self.state.get('phase', '') if running else ''
            percent = self.test_progress(test_kind, values, elapsed, phase)
            if not running and record.get('outcome') in ('passed', 'warning', 'review'):
                percent = 100
            elif not running and test_kind == 'heater' and ('result1' if values.get('heater_count') == 1 else 'result2') in values:
                percent = 100
            if running:
                percent = min(99, percent)
            bar.set_fraction(percent / 100.)
            self.progress_labels[test_kind].set_text(f'{percent}%')
        self.stop_button.set_sensitive(active)
        result = self.state.get('result', {})
        serial = result.get('serial')
        if self.last_serial is None:
            self.last_serial = serial or 0
        elif serial and serial != self.last_serial:
            self.last_serial = serial
            if result['kind'] == 'toolchange':
                self.tool_result(result)
            else:
                self.show_result(None, result['kind'])

    @staticmethod
    def test_progress(kind, data, elapsed, phase):
        # Stage completion, not an estimate of remaining wall-clock time.
        if phase == 'homing' or not data:
            return 0
        if kind == 'heater':
            value = elapsed / (10. if data.get('heater_count') == 1 else 32.) * 100
        elif kind == 'probe':
            value = (data.get('deployment_cycles',0)*2 + data.get('sets',0)*8
                     if data.get('schema') == 4 else len(data.get('samples', []))*10)
        elif kind == 'motor':
            value = data.get('segment', 0) / max(1, data.get('segments',14)) * 100
        elif kind == 'fan':
            completed = data.get('completed', [])
            if 'nozzle' in completed:
                value = 100
            elif phase == 'fan_nozzle':
                value = 95
            elif phase == 'fan_heating' or 'part' in completed:
                value = 80
            else:
                value = data.get('percent', 0) * .8
        else:
            value = 0
        return max(0, min(100, int(value)))

    def outcome(self, value):
        return {'passed': _('Within test reference'), 'review': _('Visual check required'),
                'warning': _('Outside test reference'), 'failed': _('Test failed'),
                'stopped': _('Test stopped')}.get(value, _('Not tested'))

    def result_content(self, kind, result):
        data = result.get('data', {})
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.get_style_context().add_class('diagnostic-results')
        root.set_margin_start(8)
        root.set_margin_end(8)
        root.set_margin_top(10)
        root.set_margin_bottom(10)
        root.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label=self.names[kind], wrap=True, justify=Gtk.Justification.CENTER)
        title.get_style_context().add_class('result-status')
        title.get_style_context().add_class('result-' + result.get('outcome', 'review'))
        root.pack_start(title, False, False, 0)

        def card(title=None):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            box.get_style_context().add_class('result-card')
            if title:
                label = Gtk.Label(label=title, xalign=0, wrap=True)
                label.get_style_context().add_class('result-heading')
                box.pack_start(label, False, False, 0)
            root.pack_start(box, False, False, 0)
            return box

        def row(box, title, value, emphasis=False):
            line = Gtk.Box(spacing=12)
            label = Gtk.Label(label=title, xalign=0, wrap=True)
            label.set_hexpand(True)
            val = Gtk.Label(label=str(value), xalign=1, wrap=True)
            val.set_justify(Gtk.Justification.RIGHT)
            val.set_max_width_chars(22)
            if emphasis:
                val.get_style_context().add_class('result-value')
            line.pack_start(label, True, True, 0)
            line.pack_end(val, False, False, 0)
            box.pack_start(line, False, False, 0)

        def note(box, text):
            label = Gtk.Label(label=text, xalign=0, wrap=True)
            label.get_style_context().add_class('result-note')
            box.pack_start(label, False, False, 0)

        if kind == 'heater':
            grades = {'normal': _('Normal operation'), 'degraded': _('Suspected heater degradation'),
                      'fault': _('Heater fault')}
            for number in range(1, int(data.get('heater_count', 2)) + 1):
                box = card()
                delta = data.get(f'delta{number}')
                row(box, f'H{number}', f'{delta:+.2f} °C' if delta is not None else '—', True)
                grade = grades.get(data.get(f'result{number}'), _('Previous criteria')
                                  if delta is not None and not data.get('schema') else _('Not tested'))
                note(box, grade)
        elif kind == 'probe':
            if data.get('schema') == 4:
                box = card(_('Deployment check'))
                row(box, _('Deployment signal OK'), f"{data.get('deployment_cycles',0)} / 10")
                row(box, _('Deployment errors'), str(data.get('deployment_errors',0)))
                row(box, _('Measurements'), f"{data.get('sets',0)} / 10 × 3")
                note(box, _('Signal checks do not prove mechanical retraction.'))
                box = card(_('Errors and retries'))
                for key,title in [('trigger_errors',_('Trigger errors')),
                                  ('tolerance_errors',_('Tolerance errors')),
                                  ('tolerance_retries',_('Measurement retries')),
                                  ('reactivations',_('Recovery redeployments')),
                                  ('recoveries',_('Recovered measurements'))]:
                    row(box,title,str(data.get(key,0)))
            if 'spread' in data:
                box=card(_('Measurements'))
                row(box,_('Range'),f"{data['spread']:.5f} mm",True)
                row(box,_('Standard deviation'),f"{data['stddev']:.5f} mm")
                for key,title in [('minimum',_('Minimum')),('maximum',_('Maximum')),('mean',_('Average'))]:
                    row(box,title,f'{data[key]:.5f} mm')
                details=Gtk.Expander(label=_('Measurement details'))
                samples=Gtk.Label(label='\n'.join(f'{i+1:02d}    {v:.5f} mm' for i,v in enumerate(data.get('samples',[]))),xalign=0)
                details.add(samples)
                box.pack_start(details,False,False,0)
            note(card(),_('Reference range: 0.030 mm. Repeatability does not guarantee bed leveling accuracy.'))
        elif kind == 'motor':
            if data.get('model'):
                box = card('FLEX4 ' + data['model'])
                from ks_includes.w_profile import profile_label
                profile = profile_label(self, data['model'])
                if profile:
                    note(box, profile)
                row(box, 'XY', '500 mm/s · 16000 mm/s²')
                row(box, 'Z', f"{data.get('z_speed',40):g} mm/s · {data.get('z_accel',0):g} mm/s²")
            for name, values in data.get('after', {}).items():
                driver, axis = name.split(maxsplit=1)
                box = card(axis.replace('stepper_', '').upper() + ' · ' + driver.upper())
                for key, label in [('run_current', _('Configured run current')),
                                   ('hold_current', _('Configured hold current'))]:
                    current = values.get(key)
                    row(box, label, f'{current:.2f} A' if current is not None else _('Unavailable'))
                for snapshot, title in [('before', _('Before test')), ('after', _('After test'))]:
                    state = data.get(snapshot, {}).get(name, {}).get('drv_status')
                    section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                    details = Gtk.Expander(label=title)
                    details.set_expanded(False)
                    if isinstance(state, dict):
                        row(section, _('Drive mode'), _('Quiet mode') if state.get('stealth') else _('SpreadCycle'))
                        row(section, _('Motor state'), _('Stopped') if state.get('stst') else _('Moving'))
                        if 'cs_actual' in state:
                            row(section, _('Current control scale'), str(state['cs_actual']) + ' / 31')
                        for bits, label in [(('otpw',), _('Overheat warning')),
                                            (('ot',), _('Overheat shutdown')),
                                            (('s2ga','s2gb'), _('Short to ground')),
                                            (('s2vsa','s2vsb'), _('Short to supply'))]:
                            row(section, label, _('Detected') if any(state.get(k, 0) for k in bits)
                                else _('No flag in snapshot'))
                    else:
                        note(section, _('Unavailable'))
                    details.add(section)
                    box.pack_start(details, False, False, 0)
            guidance = card()
            note(guidance, _('These are snapshots before and after the test, not continuous monitoring.'))
            note(guidance, _('Displayed current is configured current, not measured current.'))
            note(guidance, _('Check for noise during movement and whether it occurs at a particular position.'))
        elif kind == 'fan':
            for key, title in [('part', _('Part cooling fan')),
                               ('nozzle', _('Nozzle cooling fan'))]:
                box = card(title)
                if data.get('schema') == 3:
                    row(box, '50°C · 5 s' if key == 'nozzle' else '0 → 100% · 10% / 2 s',
                        '✓' if key in data.get('completed', []) else '—')
                else:
                    states = [o.get(key, {}) for o in data.get('observations', [])]
                    speeds = sorted({round(v.get('speed', 0)*100) for v in states})
                    row(box, _('Fan test'), ' / '.join(str(v)+'%' for v in speeds) or '—')
            note(card(), _('Please check that the fans are actually running.'))

        meta = card()
        row(meta, _('Duration'), f"{result.get('duration', 0):.1f} s")
        row(meta, _('Last test date'), result.get('timestamp', '—'))
        if kind == 'heater':
            rules = card(_('Assessment criteria'))
            note(rules, _('Temperature rise after 10 seconds of heating'))
            row(rules, '≥ 7°C', _('Normal operation'))
            row(rules, '5°C ~ < 7°C', _('Suspected heater degradation'))
            row(rules, '< 5°C', _('Heater fault'))
            if not data.get('schema'):
                note(rules, _('This record used the previous criteria. Run a new test for the updated assessment.'))
        message = result.get('message', '')
        if result.get('outcome') in ('failed', 'stopped') and message != 'Heater test complete':
            note(card(), _(message))
        if data.get('cleanup_errors'):
            note(card(), _('Restoration failed. Check heater, fan and sensor states before use.'))

        css = Gtk.CssProvider()
        css.load_from_data(b'''
            .diagnostic-results .result-card { background-color: #252525;
                border: 0; border-radius: .25em; padding: 10px 12px; }
            .diagnostic-results label { color: #e2e2e2; }
            .diagnostic-results .result-status { font-size: 1.15em; font-weight: bold; padding: 6px; }
            .diagnostic-results .result-passed { color: #9bc59b; }
            .diagnostic-results .result-warning, .diagnostic-results .result-review { color: #d9bb85; }
            .diagnostic-results .result-failed { color: #df9999; }
            .diagnostic-results .result-value { font-size: 1.2em; font-weight: bold; }
            .diagnostic-results .result-heading { font-weight: bold; }
            .diagnostic-results .result-note { color: #bcbcbc; }
        ''')
        def style(widget):
            widget.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():style(child)
        style(root)
        scroll = self._gtk.ScrolledWindow()
        scroll.add(root)
        return scroll

    def show_result(self, button, kind):
        result = self.state.get('results', {}).get(kind)
        if not result:
            return
        content = self.result_content(kind, result)
        buttons = [{'name': _('Confirm'), 'response': Gtk.ResponseType.CLOSE, 'style': 'diagnostic-confirm'}]
        def close(dialog, response):
            self._gtk.remove_dialog(dialog)
        popup = self._gtk.Dialog(self.names[kind], buttons, content, close)
        self.neutral_confirm(popup)

    def stop(self, button=None):
        self._accepted = False
        self.summary.set_text(_('Stopping after the current move or probe sample…'))
        self.request('stop')

    def activate(self):
        self._show_running = True
        self.pending = False
        self.request()
        if self.timer is None:
            self.timer = GLib.timeout_add_seconds(1, self.request)
        self.sensor_pending = False
        if self.sensor_timer is None:
            self.sensor_timer = GLib.timeout_add(250, self.poll_sensor)

    def poll_sensor(self):
        if not self.sensor_pending:
            self.sensor_pending = True
            sent = self._screen._ws.send_method('printer.lugo_diagnostics.control',
                {'action': 'sensor'}, self.sensor_response)
            if sent is False:
                self.sensor_pending = False
        return True

    def sensor_response(self, response, *args):
        self.sensor_pending = False
        value = response.get('result', {}).get('detected')
        self.update_sensor(value)

    def update_sensor(self, value):
        self._mount_detected = value
        self.details['sensor'].set_text(_('Detected') if value is True else _('Not detected')
                                       if value is False else _('Toolhead sensor unavailable'))
        context = self.sensor_indicator.get_style_context()
        for name in ('sensor-on', 'sensor-off', 'sensor-unknown'):
            context.remove_class(name)
        context.add_class('sensor-on' if value is True else 'sensor-off' if value is False else 'sensor-unknown')

    def deactivate(self):
        self._close_count()
        self._tool_confirming = False
        stop = (self._tool_token or self.state.get('active')) and not self._handed_over()
        self._accepted = False
        self._tool_token = None
        self._rpc += 1
        self.pending = False
        if stop:
            self.request('stop')
            self._rpc += 1
            self.pending = False
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.sensor_timer is not None:
            GLib.source_remove(self.sensor_timer)
            self.sensor_timer = None
