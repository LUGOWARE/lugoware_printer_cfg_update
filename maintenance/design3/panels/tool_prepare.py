"""Four-column preparation UI backed by guarded PREPARE_ACTION macros."""

import logging
import math
import time
import unicodedata

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

from ks_includes.screen_panel import ScreenPanel
from ks_includes.lugo_layout import wrap_label
from ks_includes.lugo_tool_cards import ToolCard, install_style, neutral


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        super().__init__(screen, title or _('Prepare'))
        self.selected_tool = None
        self._timer = None
        self._active = False
        self._generation = 0
        self._pending = False
        self._requested_at = 0
        self._job_active = False
        self._switch_revision = 0
        self._switch_level = None
        self._socket = None
        self.tool_buttons = {}
        self._status = {}
        self._status_time = 0
        self._action_pending = False
        self._action_query = None
        self._sent_action = None
        self._display_pending_tool = None
        self._reported_error = False
        self._confirm_dialog = None
        self._popup_slot = None
        install_style(self.content)

        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        layout.set_border_width(4)
        row = Gtk.Grid(column_homogeneous=True, column_spacing=5, vexpand=False)
        image_height = max(54, min(192, round(self._gtk.height * .24), round(self._gtk.width * .4)))
        for tool in range(4):
            button = ToolCard(tool, image_height, show_status=False)
            button.connect("clicked", self._show_tool_actions, tool)
            row.attach(button, tool, 0, 1, 1)
            self.tool_buttons[tool] = button
        layout.pack_start(row, False, False, 0)
        hint = Gtk.Label(label=_('Tap a tool to choose an action.'))
        wrap_label(hint, 38)
        hint.get_style_context().add_class("printing-status-label")
        layout.pack_start(hint, False, False, 3)

        # Retained internally for diagnostics, omitted from the requested layout.
        for name in ("selected", "mount", "temperature"):
            label = Gtk.Label(xalign=0)
            wrap_label(label, 32)
            self.labels[name] = label
        actions = Gtk.Grid(column_homogeneous=True, row_homogeneous=True,
                           column_spacing=5, row_spacing=5, vexpand=True)
        self.nozzle_button = neutral(self._gtk.Button("extruder", "— / — ℃", scale=0.8))
        actions.attach(self._readonly(self.nozzle_button), 0, 0, 2, 1)
        temperature_button = neutral(self._gtk.Button("heat-up", _('Temperature'), scale=0.8))
        temperature_button.connect("clicked", self._open_nozzle_temperature)
        actions.attach(temperature_button, 2, 0, 2, 1)
        fast = _('Fast Extrude')
        slow = _('Slow Extrude')
        for col, diameter, label in ((0, 1.75, fast), (2, 2.85, slow)):
            button = neutral(self._gtk.Button(label=label))
            button.set_size_request(-1, max(42, round(self._gtk.font_size * 2.5)))
            button.connect("clicked", self._extrude_current, diameter)
            actions.attach(button, col, 1, 2, 1)
        motor = neutral(self._gtk.Button("motor-off", _('Motors Off'), scale=0.8,
                                         position=Gtk.PositionType.TOP))
        motor.connect("clicked", self._action_clicked, "motor_off", None, None)
        actions.attach(motor, 0, 2, 4, 1)
        layout.pack_start(actions, True, True, 0)
        # Do not let the panel's natural height push the shared action bar
        # below the screen. Large fonts can scroll within the content area.
        viewport = self._gtk.ScrolledWindow()
        viewport.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        viewport.set_hexpand(True)
        viewport.set_vexpand(True)
        viewport.add(layout)
        overlay = Gtk.Overlay()
        overlay.add(viewport)
        self._tool_popup = Gtk.EventBox()
        self._tool_popup.set_no_show_all(True)
        self._tool_popup.get_style_context().add_class("lugo-tool-scrim")
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        frame.get_style_context().add_class("lugo-tool-popup")
        frame.set_size_request(round(self._gtk.width * .84), -1)
        header = Gtk.Box(spacing=8)
        self._popup_title = Gtk.Label(xalign=0, hexpand=True)
        header.pack_start(self._popup_title, True, True, 0)
        self._close_tool = neutral(self._gtk.Button(label="×"))
        self._close_tool.set_size_request(44, 42)
        self._close_tool.set_hexpand(False)
        self._close_tool.set_tooltip_text(_('Close'))
        self._close_tool.connect("clicked", self._hide_tool_actions)
        header.pack_end(self._close_tool, False, False, 0)
        frame.pack_start(header, False, False, 0)
        self._popup_status = Gtk.Label(xalign=.5, justify=Gtk.Justification.CENTER)
        self._popup_status.set_size_request(-1, 52)
        self._popup_status.set_line_wrap(True)
        self._popup_status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._popup_status.set_max_width_chars(20)
        frame.pack_start(self._popup_status, False, False, 0)
        commands = Gtk.Grid(column_homogeneous=True, column_spacing=6)
        for index, (action, label) in enumerate((("dock", _('Dock')), ("park", _('Park')), ("prime", _('Prime')))):
            button = neutral(self._gtk.Button(label=label))
            button.set_size_request(-1, 52)
            button.connect("clicked", self._popup_action, action)
            commands.attach(button, index, 0, 1, 1)
        frame.pack_start(commands, False, False, 0)
        self._tool_popup.add(frame)
        frame.show_all()
        overlay.add_overlay(self._tool_popup)
        self.content.add(overlay)
        self._indicate_tool(None)
        self._unknown(_('Waiting for status'))

    def _open_nozzle_temperature(self, widget):
        self.menu_item_clicked(widget, {"panel": "nozzle_temperature"})

    def _show_tool_actions(self, _widget, tool):
        self._popup_slot = tool
        self._popup_title.set_text(f"T{tool + 1}")
        self._refresh_tool_cards()
        self._tool_popup.show()
        self._close_tool.grab_focus()

    def _hide_tool_actions(self, *_args):
        self._tool_popup.hide()
        self._popup_slot = None

    def _popup_action(self, widget, action):
        tool = self._popup_slot
        self._hide_tool_actions()
        if tool is not None:
            self._action_clicked(widget, action, tool, None)

    def _refresh_tool_cards(self):
        state = self._status.get("gcode_macro TOOL_STATE", {})
        sensor = self._status.get("filament_switch_sensor toolhead_sensor", {}).get("filament_detected")
        heater_name = "heater_generic Toolhead" if self._printer.get_config_section("heater_generic Toolhead") else "extruder"
        heater = self._status.get(heater_name, {})
        for slot, card in self.tool_buttons.items():
            mounted = sensor is True and state.get("active_tool") == slot
            moving = self._display_pending_tool == slot
            text = _('Changing tools') if moving else _('Docked') if mounted else _('Parked') if sensor is not None else _('Unknown')
            if not moving and sensor is False and state.get('active_tool') == slot:
                text = _('Unknown')
            temperature = "—"
            if mounted and heater.get("temperature") is not None:
                temperature = f"{self._temperature(heater['temperature'], 0)} / {self._temperature(heater.get('target'), 0)} ℃"
            card.update(text, mounted, temperature)
            if slot == self._popup_slot:
                self._popup_status.set_text(text if temperature == "—" else f"{text} · {temperature}")

    @staticmethod
    def _compact_message(message, columns=28):
        text = str(message).strip()
        # Keep the useful macro message, not the lengthy evaluation prefix.
        if "gcode.CommandError:" in text:
            text = text.split("gcode.CommandError:", 1)[1].strip()
        lines = []
        for paragraph in text.splitlines():
            line, width = "", 0
            for char in paragraph:
                size = 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
                if line and width + size > columns:
                    lines.append(line.rstrip())
                    line, width = "", 0
                line += char
                width += size
            if line.strip():
                lines.append(line.strip())
        if len(lines) > 4:
            lines = lines[:3] + [_('See log for details')]
        return "\n".join(lines)

    def _notify(self, message):
        logging.warning("Preparation notice: %s", message)
        from ks_includes.printer_messages import translate_printer_message
        localized = translate_printer_message(message, _)
        self._screen.show_popup_message(localized if localized is not None else self._compact_message(message))

    def _extrude_current(self, widget, diameter):
        # Common extrusion buttons always target the physically reported tool.
        tool = self._status.get("gcode_macro TOOL_STATE", {}).get("active_tool")
        self._action_clicked(widget, "extrude", tool, diameter)

    @staticmethod
    def _readonly(widget):
        # Intercept pointer events without the theme's dimmed disabled appearance.
        widget.set_can_focus(False)
        cover = Gtk.EventBox()
        cover.set_visible_window(False)
        cover.set_above_child(True)
        cover.add(widget)
        return cover

    def _indicate_tool(self, tool):
        self.selected_tool = tool
        self._refresh_tool_cards()
        self.labels["selected"].set_text(_('Active tool: T{v0}').format(v0=tool + 1) if tool is not None else _('Active tool: —'))

    def _update_indicator(self):
        state = self._status.get("gcode_macro TOOL_STATE", {})
        prep = self._status.get("gcode_macro PREPARE_STATE", {})
        if self._display_pending_tool is not None:
            self._indicate_tool(self._display_pending_tool)
            return
        active = state.get("active_tool")
        if self._status.get("filament_switch_sensor toolhead_sensor", {}).get("filament_detected") is not True:
            active = None
        tool = prep.get("last_tool") if prep.get("busy") else active
        self._indicate_tool(int(tool) if type(tool) in (int, float) and tool in range(4) else None)

    @staticmethod
    def _reset_candidate(status):
        tool = status.get('gcode_macro TOOL_STATE', {})
        return (status.get('webhooks', {}).get('state') == 'ready'
                and status.get('print_stats', {}).get('state') in ('standby', 'cancelled', 'complete')
                and status.get('idle_timeout', {}).get('state') in ('Ready', 'Idle')
                and bool(tool.get('changing') or status.get('gcode_macro PREPARE_STATE', {}).get('busy')
                         or (tool.get('active_tool') in range(4) and
                             status.get('filament_switch_sensor toolhead_sensor', {}).get('filament_detected') is False)))

    def _manual_empty_notice(self, status):
        # An open switch does not establish where a tool was put.
        tool = status.get('gcode_macro TOOL_STATE', {})
        prep = status.get('gcode_macro PREPARE_STATE', {})
        fast = status.get('fast_cancel', {})
        slot = tool.get('active_tool')
        target = status.get('extruder', {}).get('target')
        now = time.monotonic()
        sensor = status.get('filament_switch_sensor toolhead_sensor', {})
        eligible = (type(slot) is int and slot in range(4)
                    and self._reset_candidate(status)
                    and ((tool.get('changing') == 0 and prep.get('busy') == 0)
                         or prep.get('motor_released') == 1)
                    and sensor.get('filament_detected') is False
                    and (sensor.get('source') != 'PA2 thermistor' or
                         (sensor.get('state') == 'disconnected' and sensor.get('sensor_connected') is False
                          and sensor.get('diagnostic_only') is False))
                    and type(target) in (int, float) and 0 <= target < float('inf')
                    and status.get('pause_resume', {}).get('is_paused') is False
                    and fast.get('requested') is False and fast.get('cleaning') is False
                    and fast.get('phase') in ('normal', 'empty', 'docked')
                    and not self._action_pending and self._action_query is None
                    and now - self._requested_at <= 3)
        if getattr(self, '_auto_reset_slot', None) is not None and (not eligible or self._auto_reset_slot != slot):
            self._auto_reset_slot = None
            if self._confirm_dialog is not None:
                self._gtk.remove_dialog(self._confirm_dialog)
                self._confirm_dialog = None
        if not eligible:
            self._empty_sample = self._empty_notified = None
            return
        key = (self._generation, slot)
        previous = getattr(self, '_empty_sample', None)
        if not previous or previous[0] != key or now - previous[1] > 5:
            self._empty_sample = (key, now)
            return
        # A request issued before the second sample window cannot confirm it.
        if (self._requested_at >= previous[1] + .150
                and getattr(self, '_empty_notified', None) != key
                and self._confirm_dialog is None and self._popup_slot is None):
            self._auto_reset_slot = slot
            self._empty_notified = key
            self._offer_reset()

    def _offer_reset(self):
        if self._confirm_dialog is not None:
            return
        aux = 'heater_generic Toolhead'
        has_aux = bool(self._printer.get_config_section(aux) or
                       self._printer.get_config_section('temperature_toolhead_sensor toolhead_sensor'))
        target = self._status.get(aux, {}).get('target')
        blocked = has_aux and not (type(target) in (int, float) and target == 0)
        slot = self._status.get('gcode_macro TOOL_STATE', {}).get('active_tool')
        sensor = self._status.get('filament_switch_sensor toolhead_sensor', {})
        blocked = (blocked or type(slot) is not int or slot not in range(-1, 4)
                   or sensor.get('filament_detected') is not False
                   or (has_aux and (sensor.get('state') != 'disconnected'
                                    or sensor.get('sensor_connected') is not False
                                    or sensor.get('diagnostic_only') is not False)))
        title = _('Check tool mount status')
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, hexpand=True, vexpand=True)
        body.set_valign(Gtk.Align.CENTER)
        body.set_margin_start(12)
        body.set_margin_end(12)
        lines = [title, _('Check that the mount is empty and all tools are parked.'),
                 _('Resetting does not move the printer or change nozzle preheat.')]
        if has_aux:
            lines.append(_('If auxiliary heating is on, turn it off before resetting.'))
        for i, text in enumerate(lines):
            label = Gtk.Label(label=text, hexpand=True)
            wrap_label(label, 32, lines=-1)
            if i == 0:
                attrs = Pango.AttrList()
                attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
                attrs.insert(Pango.attr_scale_new(1.2))
                label.set_attributes(attrs)
            body.pack_start(label, False, True, 0)
        self._confirm_dialog = self._gtk.Dialog(
            title,
            [{'name': _('Reset state'), 'response': Gtk.ResponseType.YES},
             {'name': _('Cancel'), 'response': Gtk.ResponseType.NO}], body,
            self._reset_response, self._generation, self._screen._ws,
            slot)
        self._confirm_dialog.set_response_sensitive(Gtk.ResponseType.YES, not blocked)
        self._confirm_dialog.set_default_response(Gtk.ResponseType.NO)

    def _reset_response(self, dialog, response, generation, socket, slot=None):
        if dialog is None or dialog is not getattr(self, '_confirm_dialog', None):
            return
        self._auto_reset_slot = None
        self._confirm_dialog = None
        allowed = dialog.get_widget_for_response(Gtk.ResponseType.YES).get_sensitive()
        self._gtk.remove_dialog(dialog)
        if (type(slot) is not int or slot not in range(-1, 4)
                or not allowed or response != Gtk.ResponseType.YES or not self._active or generation != self._generation
                or self._action_pending or self._action_query is not None
                or socket is not self._screen._ws or not socket.connected):
            return
        self._action_pending = True
        self._sent_action = ('reset', None)
        try:
            script = 'LUGO_RESET_TOOL_STATE CONFIRM_EMPTY=1 EXPECTED_TOOL=%d' % slot
            if socket.send_method('printer.gcode.script', {'script': script},
                                  self._tracked_done()) is False:
                raise RuntimeError('Reset request not sent')
        except Exception:
            self._action_pending = False
            self._sent_action = self._completion_token = None
            self._notify(_('Failed to send command.'))

    def _manual_tool_confirm(self, action, tool, diameter):
        if self._confirm_dialog is not None:
            return
        socket, generation = self._screen._ws, self._generation
        key = ('Confirm that T{tool} is mounted before parking it.' if action == 'park'
               else 'Confirm that T{tool} is mounted before priming it.')
        label = Gtk.Label(label=_(key).format(tool=tool+1), hexpand=True, vexpand=True)
        wrap_label(label, 32, lines=-1)

        def answer(dialog, response):
            if dialog is not self._confirm_dialog:
                return
            self._confirm_dialog = None
            self._gtk.remove_dialog(dialog)
            if (response == Gtk.ResponseType.YES and self._active and generation == self._generation
                    and socket is self._screen._ws and socket.connected):
                self._action_clicked(None, action, tool, diameter, (action, tool))

        self._confirm_dialog = self._gtk.Dialog(
            _('Check mounted tool'),
            [{'name': _('Confirm'), 'response': Gtk.ResponseType.YES},
             {'name': _('Cancel'), 'response': Gtk.ResponseType.NO}], label, answer)

    def _confirm_transfer(self, action, tool, diameter, source):
        if self._confirm_dialog is not None:
            return
        label = Gtk.Label(label=(_('Move the T{v0} head to station T{v1}.\nCheck that the destination station is empty.\nAfter moving, the head uses the destination tool number.').format(v0=source + 1, v1=tool + 1)))
        wrap_label(label, 32, lines=-1)
        label.set_justify(Gtk.Justification.CENTER)
        label.set_xalign(0.5)
        label.set_yalign(0.5)
        label.set_hexpand(True)
        label.set_vexpand(True)
        label.set_halign(Gtk.Align.FILL)
        label.set_valign(Gtk.Align.FILL)
        self._confirm_dialog = self._gtk.Dialog(
            _('Confirm empty station'),
            [{'name': _('Confirm'), 'response': Gtk.ResponseType.YES},
             {'name': _('Cancel'), 'response': Gtk.ResponseType.NO}], label,
            self._transfer_response, action, tool, diameter, source)

    def _transfer_response(self, dialog, response, action, tool, diameter, source):
        if dialog is not self._confirm_dialog:
            return
        self._confirm_dialog = None
        self._gtk.remove_dialog(dialog)
        if response == Gtk.ResponseType.YES and self._active and self._socket is self._screen._ws:
            self._action_clicked(None, action, tool, diameter, source)

    def _action_clicked(self, widget, action, tool, diameter, confirmed_from=None):
        # Never decide a motion using the previous periodic sensor sample.
        if action == "motor_off":
            return self._execute_action(widget, action, tool, diameter, confirmed_from)
        if self._action_pending or self._action_query is not None:
            self._notify(_('Action in progress.\nPlease wait.'))
            return
        socket = getattr(self._screen, "_ws", None)
        if not self._active or not socket or not getattr(socket, "connected", False):
            self._notify(_('Status unavailable.\nCheck the connection.'))
            return
        token = object()
        self._action_query = token
        try:
            sent = socket.send_method("printer.objects.query", {"objects": {
                "webhooks": ["state"], "print_stats": ["state"],
                "idle_timeout": ["state"], "gcode_macro TOOL_STATE": None,
                "gcode_macro PREPARE_STATE": None,
                **({"heater_generic Toolhead": ["target"]}
                   if self._printer.get_config_section("heater_generic Toolhead") else {}),
                "filament_switch_sensor toolhead_sensor": None}},
                self._action_status_received, token, self._generation, socket,
                action, tool, diameter, confirmed_from)
            if sent is False:
                raise RuntimeError("Status query was not sent")
            GLib.timeout_add_seconds(8, self._action_query_expired, token)
        except Exception:
            self._action_query = None
            logging.exception("Preparation pre-action status query failed")
            self._notify(_('Status query failed'))

    def _action_query_expired(self, token):
        if self._action_query is token:
            self._action_query = None
            if self._active:
                self._notify(_('Response delayed; status unavailable'))
        return False

    def _action_status_received(self, response, method, params, token, generation,
                                socket, action, tool, diameter, confirmed_from):
        if self._action_query is not token:
            return False
        self._action_query = None
        if (not self._active or generation != self._generation
                or socket is not getattr(self._screen, "_ws", None)):
            return False
        status = response.get("result", {}).get("status", {})
        if "error" in response or not status:
            self._notify(_('Status query failed'))
            return False
        # Preserve server tool identity; a sensor disconnect is not a park.
        self._status = status
        self._status_time = time.monotonic()
        self._update_indicator()
        self._render_mount()
        self._execute_action(None, action, tool, diameter, confirmed_from)
        return False

    def _execute_action(self, widget, action, tool, diameter, confirmed_from=None):
        if self._action_pending and action != "motor_off":
            self._notify(_('Action in progress.\nPlease wait.'))
            return
        if not self._active or time.monotonic() - self._status_time > 5:
            self._notify(_('Status unavailable.\nCheck the connection.'))
            return
        mounted = self._status.get('gcode_macro TOOL_STATE', {}).get('active_tool')
        cross = action in ('park', 'prime') and mounted in range(4) and tool in range(4) and mounted != tool
        warning = self.action_warning(self._status, action, tool, allow_cross=cross)
        if warning:
            if action != 'motor_off' and self._reset_candidate(self._status):
                self._offer_reset()
                return
            self._notify(warning)
            return
        if not self._printer.get_config_section("gcode_macro PREPARE_ACTION"):
            self._notify(_('Install preparation macros,\nthen restart Klipper.'))
            return
        manual = (mounted == -1 and action in ('prime', 'park') and
                  self._status.get('filament_switch_sensor toolhead_sensor', {}).get('filament_detected') is True)
        if type(confirmed_from) is int and confirmed_from != mounted:
            self._notify(_('Mounted tool changed. Check again.'))
            return
        if isinstance(confirmed_from, tuple) and (not manual or confirmed_from != (action, tool)):
            self._notify(_('Mounted tool changed. Check again.'))
            return
        if manual and confirmed_from != (action, tool):
            if confirmed_from is not None or type(tool) is not int or tool not in range(4):
                self._notify(_('Mounted tool changed. Check again.'))
                return
            self._manual_tool_confirm(action, tool, diameter)
            return
        if cross and confirmed_from != mounted:
            self._confirm_transfer(action, tool, diameter, int(mounted))
            return
        command = "EXTRUDE" if action.startswith("extrude") else action.upper()
        script = f"PREPARE_ACTION ACTION={command} TOOL={tool if tool is not None else -1}"
        if manual:
            script += ' CONFIRM_TOOL=1'
        if diameter is not None:
            script += f" DIAMETER={diameter}"
        if cross:
            script += f" CONFIRM_EMPTY=1 FROM_TOOL={int(mounted)}"
        self._action_pending = True
        self._sent_action = (action, tool)
        try:
            sent = self._screen._ws.send_method("printer.gcode.script", {"script": script}, self._tracked_done())
            if sent is False:
                self._action_pending = False
                self._sent_action = self._completion_token = None
                self._unknown(_('Check the connection'))
                self._notify(_('Failed to send command.'))
            elif action in ("dock", "prime", "park"):
                self._display_pending_tool = tool
                self._indicate_tool(tool)
        except Exception:
            logging.exception("Preparation command send failed")
            self._action_pending = False
            self._sent_action = self._completion_token = None
            self._unknown(_('Check command result'))
            self._notify(_('Result unavailable.\nCheck the printer.'))

    def _tracked_done(self):
        token = self._completion_token = object()
        socket = self._screen._ws

        def finish(response=None, method=None, params=None):
            if self._completion_token is not token:
                return False
            self._completion_token = None
            if response is None or socket is not self._screen._ws or not socket.connected:
                self._action_pending = False
                self._sent_action = None
                self._generation += 1
                self._pending = False
                self._unknown(_('Check command result'))
                if self._active:
                    self._notify(_('Check command result'))
                    self._poll()
                return False
            return self._action_done(response, method, params)

        GLib.timeout_add_seconds(120, finish)
        return finish

    def _action_done(self, response, method, params):
        completed = self._sent_action
        self._sent_action = None
        self._action_pending = False
        self._generation += 1
        self._pending = False
        self._unknown(_('Waiting for status update'))
        if "error" in response:
            error = response["error"]
            text = error.get("message", str(error)) if isinstance(error, dict) else str(error)
            self._notify(text)
        elif completed and completed[0] == 'motor_off':
            self._empty_sample = self._empty_notified = None
        elif completed and completed[0] == 'reset':
            self._display_pending_tool = None
            self._notify(_('Tool state reset. Select an action again.'))
        elif completed and completed[0] in ("dock", "prime"):
            self._indicate_tool(completed[1])
        if self._active:
            self._poll()
        return False

    @staticmethod
    def extrusion_values(diameter):
        if diameter not in (1.75, 2.85):
            raise ValueError("Unsupported filament diameter")
        ratio = (1.75 / diameter) ** 2
        return 20 * ratio, 8 / (math.pi * (diameter / 2) ** 2)

    @staticmethod
    def action_warning(status, action, tool, allow_cross=False):
        if status.get("webhooks", {}).get("state") != "ready":
            return _('Check that the printer is ready.')
        if status.get("print_stats", {}).get("state") in ("printing", "paused"):
            return _('Unavailable while printing\nor paused.')
        if action == "motor_off":
            if status.get("idle_timeout", {}).get("state") not in ("Ready", "Idle"):
                return _('Wait for motion to stop\nbefore disabling motors.')
            return None
        state = status.get("gcode_macro TOOL_STATE", {})
        if state.get("changing"):
            return _('Tool is moving.\nPlease wait.')
        if status.get("gcode_macro PREPARE_STATE", {}).get("busy"):
            return _('Preparation incomplete.\nCheck the printer.')
        mounted = state.get("active_tool")
        detected = status.get("filament_switch_sensor toolhead_sensor", {}).get("filament_detected")
        manual = mounted == -1 and detected is True and action in ("park", "prime")
        if (type(mounted) not in (int, float) or mounted not in (-1, 0, 1, 2, 3)
                or (detected is not (mounted != -1) and not manual)):
            return _('Mount status unknown.\nCheck the tool and sensor.')
        if mounted != -1:
            if action in ("park", "prime") and (tool == mounted or (allow_cross and tool in range(4))):
                return None
            if action.startswith("extrude") and tool == mounted:
                return None
            return _('T{v0} is docked.\nPark T{v1} first.').format(v0=int(mounted) + 1, v1=int(mounted) + 1)
        if action == "park" and not manual:
            return _('No tool is docked.')
        return None

    def _render_mount(self):
        state = self._status.get("gcode_macro TOOL_STATE", {})
        sensor = self._status.get("filament_switch_sensor toolhead_sensor", {})
        if state.get("changing"):
            text = _('Changing tools')
        elif state.get("active_tool") == self.selected_tool and sensor.get("filament_detected") is True:
            text = _('Docked')
        elif state.get("is_parked") == 1 and state.get("parked_tool") == self.selected_tool and state.get("active_tool") != self.selected_tool:
            text = _('Parked')
        else:
            text = _('Unknown')
        self.labels["mount"].set_text(_('Mount status: {v0}').format(v0=text))

    def activate(self):
        self.deactivate()
        self._active = True
        self._unknown(_('Checking status'))
        self._poll()
        self._timer = GLib.timeout_add_seconds(2, self._poll)

    def deactivate(self):
        self._hide_tool_actions()
        self._auto_reset_slot = None
        if self._confirm_dialog is not None:
            self._gtk.remove_dialog(self._confirm_dialog)
            self._confirm_dialog = None
        self._active = False
        self._action_query = None
        self._generation += 1
        self._pending = False
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    def _unknown(self, message):
        self._manual_empty_notice({})
        self._switch_level = None
        self._status = {}
        self._status_time = 0
        self._display_pending_tool = None
        self._indicate_tool(None)
        self.labels["mount"].set_text(_('Mount status: {v0}').format(v0=message))
        self.labels["temperature"].set_text(_('Nozzle temperature: — / — ℃'))
        self.nozzle_button.set_label("— / — ℃")

    def process_update(self, action, data):
        if not self._active or action != 'notify_status_update' or not isinstance(data, dict):
            return
        stats = data.get('print_stats')
        if isinstance(stats, dict) and 'state' in stats:
            busy = stats['state'] not in ('standby', 'complete', 'cancelled')
            if busy != self._job_active:
                self._job_active = busy
                self._switch_revision += 1
                self._manual_empty_notice({})
        if self._job_active:
            return
        switch = data.get('filament_switch_sensor toolhead_sensor')
        if (not isinstance(switch, dict) or 'filament_detected' not in switch
                or self._printer.get_config_section('temperature_toolhead_sensor toolhead_sensor')
                or not self._printer.get_config_section('filament_switch_sensor toolhead_sensor')):
            return
        level = switch['filament_detected']
        if type(level) is bool and level is self._switch_level:
            return
        self._switch_level = level
        self._switch_revision += 1
        self._empty_sample = None
        if level is not False:
            self._manual_empty_notice({})
            return
        # Only request a fresh snapshot. Never infer an empty mount from an event.
        if not self._pending and not self._action_pending and self._action_query is None:
            self._poll()

    def _confirm_empty_sample(self, sample, socket):
        if (self._active and self._empty_sample is sample and sample[0][0] == self._generation
                and socket is self._screen._ws and not self._action_pending
                and self._action_query is None and not self._pending):
            self._poll()
        return False

    def _poll(self):
        if not self._active:
            return False
        socket = getattr(self._screen, "_ws", None)
        if socket is not self._socket or not getattr(socket, 'connected', False):
            self._completion_token = self._action_query = self._sent_action = None
            self._action_pending = False
        if socket is not self._socket:
            self._manual_empty_notice({})
            self._socket = socket
            self._generation += 1
            self._pending = False
        if not socket or not getattr(socket, "connected", False):
            self._generation += 1
            self._pending = False
            self._unknown(_('Waiting for printer connection'))
            return True
        if self._pending:
            if time.monotonic() - self._requested_at > 8:
                self._unknown(_('Response delayed; status unavailable'))
                self._pending = False
                self._generation += 1
            else:
                return True

        # Query rather than replacing KlipperScreen's shared subscription.
        # Macro variables are not subscribed on every KlipperScreen version.
        objects = {"webhooks": ["state"]}
        for name, fields in (
            ("gcode_macro PREPARE_STATE", ["busy", "error", "last_tool", "motor_released"]),
            ("idle_timeout", ["state"]),
            ("print_stats", ["state"]),
            ("gcode_macro TOOL_STATE", ["active_tool", "changing", "is_parked", "parked_tool"]),
            ("filament_switch_sensor toolhead_sensor", ["filament_detected", "enabled"]),
            ("extruder", ["temperature", "target"]),
            ("heater_generic Toolhead", ["temperature", "target"]),
        ):
            temperature_presence = (
                name == "filament_switch_sensor toolhead_sensor"
                and self._printer.get_config_section("temperature_toolhead_sensor toolhead_sensor")
            )
            if name in ("print_stats", "idle_timeout") or self._printer.get_config_section(name) or temperature_presence:
                objects[name] = None if temperature_presence else fields
        self._pending = True
        self._requested_at = time.monotonic()
        if 'filament_switch_sensor toolhead_sensor' in objects:
            objects['pause_resume'] = ['is_paused']
            objects['fast_cancel'] = ['requested', 'cleaning', 'phase']
        try:
            sent = socket.send_method(
                "printer.objects.query", {"objects": objects},
                self._status_received, self._generation, socket, self._switch_revision,
            )
            if sent is False:
                self._pending = False
                self._unknown(_('Status query failed'))
        except Exception:
            logging.exception("Preparation status query failed")
            self._pending = False
            self._unknown(_('Status query failed'))
        return True

    def _status_received(self, response, method, params, generation, socket, revision):
        if not self._active or generation != self._generation:
            return False
        self._pending = False
        if socket is not self._screen._ws or revision != self._switch_revision:
            if not self._action_pending:
                self._poll()
            return False
        status = response.get("result", {}).get("status", {})
        if "error" in response or status.get("webhooks", {}).get("state") != "ready":
            self._unknown(_('Check printer readiness'))
            return False
        self._status = status
        self._status_time = time.monotonic()
        self._update_indicator()
        self._render_mount()
        heater = status.get("extruder", {})
        current = self._temperature(heater.get("temperature"))
        target = self._temperature(heater.get("target"))
        self.labels["temperature"].set_text(_('Nozzle temperature: {v0} / {v1} ℃').format(v0=current, v1=target))
        self.nozzle_button.set_label(f"{current} / {target} ℃")
        prep = status.get("gcode_macro PREPARE_STATE", {})
        error = bool(prep.get("error"))
        if error and not self._reported_error:
            self._notify(_('No nozzle detected.\nCheck the toolhead.'))
        self._reported_error = error
        self._job_active = status.get('print_stats', {}).get('state') not in ('standby', 'complete', 'cancelled')
        if 'filament_switch_sensor toolhead_sensor' in status or getattr(self, '_auto_reset_slot', None) is not None:
            self._switch_level = status.get('filament_switch_sensor toolhead_sensor', {}).get('filament_detected')
            previous = getattr(self, '_empty_sample', None)
            self._manual_empty_notice(status)
            sample = self._empty_sample
            if sample and getattr(self, '_empty_notified', None) != sample[0] and self._confirm_dialog is None:
                if sample is not previous or self._requested_at < sample[1] + .150:
                    wait = max(1, math.ceil((sample[1] + .150 - time.monotonic()) * 1000))
                    GLib.timeout_add(wait, self._confirm_empty_sample, sample, socket)
        return False

    @staticmethod
    def _temperature(value, digits=1):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            return f"{value:.{digits}f}"
        return "—"
