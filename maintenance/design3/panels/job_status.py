# -*- coding: utf-8 -*-
import logging
import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from math import pi, sqrt, trunc
from statistics import median
from time import time, monotonic

from gi.repository import GLib, Gtk, Pango, PangoCairo

from ks_includes.KlippyGtk import find_widget
from ks_includes.screen_panel import ScreenPanel


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        title = title or _("Job Status")
        super().__init__(screen, title)
        self.thumb_dialog = None
        self.grid = Gtk.Grid(column_homogeneous=True)
        self.pos_z = 0.0
        self.extrusion = 100
        self.speed_factor = 1.0
        self.speed = 100
        self.req_speed = 0
        self.oheight = 0.0
        self.current_extruder = None
        self.fila_section = pi * ((1.75 / 2) ** 2)
        self.filename_label = {"complete": "Filename"}
        self.filename = ""
        self.prev_pos = None
        self.prev_gpos = None
        self.can_close = False
        self.remaining_scroll_timeout = None
        self.remaining_show_end = False
        self.remaining_offset = 0.0
        self.remaining_direction = 1
        self.remaining_wait_until = monotonic() + 2
        self.remaining_last_tick = monotonic()
        self.flow_timeout = None
        self.animation_timeout = None
        self.state_timeout = None
        self.file_metadata = self.fans = {}
        self.state = "standby"
        self.timeleft_type = "auto"
        self.progress = 0.0
        self.zoffset = 0.0
        self.flowrate = 0.0
        self.vel = 0.0
        self.flowstore = []
        self.mm = _("mm")
        self.mms = _("mm/s")
        self.mms2 = _("mm/s²")
        self.mms3 = _("mm³/s")
        self.status_grid = None
        self.move_grid = None
        self.time_grid = None
        self.extrusion_grid = None
        self.idex = False

        data = [
            "pos_x",
            "pos_y",
            "pos_z",
            "time_left",
            "duration",
            "slicer_time",
            "file_time",
            "filament_time",
            "est_time",
            "speed_factor",
            "req_speed",
            "max_accel",
            "extrude_factor",
            "zoffset",
            "zoffset",
            "filament_used",
            "filament_total",
            "advance",
            "layer",
            "total_layers",
            "height",
            "flowrate",
        ]

        for item in data:
            self.labels[item] = Gtk.Label(label="-", hexpand=True, vexpand=True)

        self.labels["left"] = Gtk.Label(_("Left:"))
        self.labels["elapsed"] = Gtk.Label(_("Elapsed:"))
        self.labels["total"] = Gtk.Label(_("Total:"))
        self.labels["slicer"] = Gtk.Label(_("Slicer:"))
        self.labels["file_tlbl"] = Gtk.Label(_("File:"))
        self.labels["fila_tlbl"] = Gtk.Label(_("Filament:"))
        self.labels["speed_lbl"] = Gtk.Label(_("Speed:"))
        self.labels["accel_lbl"] = Gtk.Label(_("Acceleration:"))
        self.labels["flow"] = Gtk.Label(_("Flow:"))
        self.labels["zoffset_lbl"] = Gtk.Label(_("Z offset:"))
        self.labels["fila_used_lbl"] = Gtk.Label(_("Filament used:"))
        self.labels["fila_total_lbl"] = Gtk.Label(_("Filament total:"))
        self.labels["pa_lbl"] = Gtk.Label(_("Pressure Advance:"))
        self.labels["flowrate_lbl"] = Gtk.Label(_("Flowrate:"))
        self.labels["height_lbl"] = Gtk.Label(_("Height:"))
        self.labels["layer_lbl"] = Gtk.Label(_("Layer:"))

        for fan in self._printer.get_fans():
            # fan_types = ["controller_fan", "fan_generic", "heater_fan"]
            if fan == "fan":
                name = " "
            elif fan.startswith("fan_generic"):
                name = " ".join(fan.split(" ")[1:])[:1].upper() + ":"
                if name.startswith("_"):
                    continue
            else:
                continue
            self.fans[fan] = {"name": name, "speed": "-"}

        self.labels["file"] = Gtk.Label(label="Filename", hexpand=True)
        self.labels["file"].get_style_context().add_class("printing-filename")
        self.labels["lcdmessage"] = Gtk.Label(no_show_all=True)
        self.labels["lcdmessage"].get_style_context().add_class("printing-status")

        for label in self.labels:
            self.labels[label].set_halign(Gtk.Align.START)
            self.labels[label].set_ellipsize(Pango.EllipsizeMode.END)

        fi_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER)
        fi_box.add(self.labels["file"])
        fi_box.add(self.labels["lcdmessage"])
        self.grid.attach(fi_box, 1, 0, 3, 1)

        self.labels["darea"] = Gtk.DrawingArea()
        self.labels["darea"].connect("draw", self.on_draw)

        box = Gtk.Box(halign=Gtk.Align.CENTER)
        self.labels["progress_text"] = Gtk.Label(label="0%")
        self.labels["progress_text"].get_style_context().add_class("printing-progress-text")
        box.add(self.labels["progress_text"])

        overlay = Gtk.Overlay(hexpand=True)
        overlay.set_size_request(*(self._gtk.font_size * 5,) * 2)
        overlay.add(self.labels["darea"])
        overlay.add_overlay(box)
        self.grid.attach(overlay, 0, 0, 1, 1)

        self.labels["thumbnail"] = self._gtk.Button("file")
        self.labels["thumbnail"].set_hexpand(False)
        self.labels["thumbnail"].get_style_context().add_class("printing-thumbnail")
        self.labels["thumbnail"].connect("clicked", self.show_fullscreen_thumbnail)
        self.labels["info_grid"] = Gtk.Grid()
        self.labels["info_grid"].attach(self.labels["thumbnail"], 0, 0, 1, 1)
        self.current_extruder = self._printer.get_stat("toolhead", "extruder")
        if self.current_extruder:
            diameter = float(
                self._printer.get_config_section(self.current_extruder)["filament_diameter"]
            )
            self.fila_section = pi * ((diameter / 2) ** 2)

        self.buttons = {}
        self.create_buttons()
        self.buttons["button_grid"] = Gtk.Grid(
            row_homogeneous=True, column_homogeneous=True, vexpand=False
        )
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.restart_mesh_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.restart_mesh_row.get_style_context().add_class("trial-sensor-pill")
        self.restart_mesh_row.get_style_context().add_class("d3-print-band")
        self.restart_mesh_row.set_margin_top(2)
        self.restart_mesh_row.set_size_request(-1, 38)
        language = self._config.get_main_config().get("language", "en")
        mesh_label = Gtk.Label(label="베드 메쉬" if language.startswith("ko") else _("Bed Mesh"), xalign=0)
        self.restart_mesh_switch = Gtk.Switch(active=True, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.restart_mesh_row.pack_start(mesh_label, True, True, 0)
        self.restart_mesh_row.pack_end(self.restart_mesh_switch, False, False, 0)
        self.restart_mesh_row.show_all()
        self.restart_mesh_row.set_no_show_all(True)
        self.restart_mesh_row.hide()
        bottom.pack_start(self.restart_mesh_row, False, False, 0)
        bottom.pack_start(self.buttons["button_grid"], False, False, 0)
        self.grid.attach(bottom, 0, 3, 4, 1)

        self.create_status_grid()
        self.create_extrusion_grid()
        self.create_time_grid()
        self.create_move_grid()
        self.grid.attach(self.labels["info_grid"], 0, 1, 4, 2)
        self.switch_info(info=self.status_grid)
        from ks_includes.print_controls import mount_controls
        mount_controls(self)
        from ks_includes.design3_job import install
        install(self)

    def create_status_grid(self, widget=None):
        buttons = {
            "speed": self._gtk.Button("speed+", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
            "z": self._gtk.Button("home-z", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
            "extrusion": self._gtk.Button("extrude", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
            "fan": self._gtk.Button("fan", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
            "elapsed": self._gtk.Button("clock", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
            "left": self._gtk.Button("hourglass", "-", None, self.bts, Gtk.PositionType.LEFT, 1),
        }
        for button in buttons:
            buttons[button].set_halign(Gtk.Align.START)
        buttons["fan"].connect("clicked", self.menu_item_clicked, {"panel": "fan"})
        self.buttons.update(buttons)
        find_widget(self.buttons["left"], Gtk.Label).connect("draw", self.draw_remaining)

        self.buttons["extruder"] = {}
        for i, extruder in enumerate(self._printer.get_tools()):
            self.labels[extruder] = Gtk.Label(label="-")
            self.buttons["extruder"][extruder] = self._gtk.Button(
                f"extruder-{i}", "", None, self.bts, Gtk.PositionType.LEFT, 1
            )
            self.buttons["extruder"][extruder].set_label(self.labels[extruder].get_text())
            self.buttons["extruder"][extruder].connect(
                "clicked", self.menu_item_clicked, {"panel": "temperature", "extra": extruder}
            )
            self.buttons["extruder"][extruder].set_halign(Gtk.Align.START)

        self.labels["temp_grid"] = Gtk.Grid(column_homogeneous=True)
        nlimit = 3 if self._printer.get_config_section("heater_generic Toolhead") else (2 if self._screen.width <= 500 else 3)
        n = 0
        if nlimit > 2 and len(self._printer.get_tools()) == 2:
            self.idex = True
            for extruder in self.buttons["extruder"]:
                self.labels["temp_grid"].attach(self.buttons["extruder"][extruder], n, 0, 1, 1)
                n += 1
        else:
            self.current_extruder = self._printer.get_stat("toolhead", "extruder")
            if self.current_extruder:
                self.labels["temp_grid"].attach(
                    self.buttons["extruder"][self.current_extruder], n, 0, 1, 1
                )
                n += 1
        self.buttons["heater"] = {}
        for dev in self._printer.get_heaters():
            if n >= nlimit:
                break
            if dev == "heater_bed":
                self.buttons["heater"][dev] = self._gtk.Button(
                    "bed", "", None, self.bts, Gtk.PositionType.LEFT, 1
                )
            else:
                self.buttons["heater"][dev] = self._gtk.Button(
                    "heater", "", None, self.bts, Gtk.PositionType.LEFT, 1
                )
            self.labels[dev] = Gtk.Label(label="-")

            self.buttons["heater"][dev].set_label(self.labels[dev].get_text())
            self.buttons["heater"][dev].connect(
                "clicked", self.menu_item_clicked,
                {"panel": "toolhead_temperature"} if dev == "heater_generic Toolhead"
                else {"panel": "temperature", "extra": dev}
            )
            self.buttons["heater"][dev].set_halign(Gtk.Align.START)
            self.labels["temp_grid"].attach(self.buttons["heater"][dev], n, 0, 1, 1)
            n += 1
        extra_item = not self._show_heater_power
        if self.ks_printer_cfg is not None:
            titlebar_items = self.ks_printer_cfg.get("titlebar_items", "")
            if titlebar_items is not None:
                titlebar_items = [str(i.strip()) for i in titlebar_items.split(",")]
                logging.info(f"Titlebar items: {titlebar_items}")
                for device in self._printer.get_temp_sensors():
                    name = " ".join(device.split(" ")[1:])
                    for item in titlebar_items:
                        if name == item:
                            if extra_item:
                                extra_item = False
                                nlimit += 1
                            if n >= nlimit:
                                break
                            self.buttons["heater"][device] = self._gtk.Button(
                                "heat-up", "", None, self.bts, Gtk.PositionType.LEFT, 1
                            )
                            self.labels[device] = Gtk.Label(label="-")
                            self.buttons["heater"][device].set_label(self.labels[device].get_text())
                            self.buttons["heater"][device].connect(
                                "clicked", self.menu_item_clicked, {"panel": "temperature"}
                            )
                            self.buttons["heater"][device].set_halign(Gtk.Align.START)
                            self.labels["temp_grid"].attach(
                                self.buttons["heater"][device], n, 0, 1, 1
                            )
                            n += 1
                            break

        szfe = Gtk.Grid(column_homogeneous=True)
        has_fans = bool(self._printer.get_fans())
        szfe.attach(self.buttons["speed"], 0, 0, 2 if has_fans else 4, 1)
        if has_fans:
            szfe.attach(self.buttons["fan"], 2, 0, 2, 1)

        info = Gtk.Grid(row_homogeneous=True, column_homogeneous=True)
        info.get_style_context().add_class("printing-info")
        info.attach(self.labels["temp_grid"], 0, 0, 2, 1)
        info.attach(szfe, 0, 1, 2, 1)
        info.attach(self.buttons["z"], 0, 2, 1, 1)
        info.attach(self.buttons["elapsed"], 0, 3, 1, 1)
        info.attach(self.buttons["left"], 0, 4, 1, 1)
        from ks_includes.print_controls import add_controls
        add_controls(self, info)
        self.status_grid = info

    def create_extrusion_grid(self, widget=None):
        goback = self._gtk.Button("back", None, "color1", self.bts, Gtk.PositionType.TOP, False)
        goback.connect("clicked", self.switch_info, self.status_grid)
        goback.set_hexpand(False)
        goback.get_style_context().add_class("printing-info")

        info = Gtk.Grid(hexpand=True, vexpand=True, halign=Gtk.Align.START)
        info.get_style_context().add_class("printing-info-secondary")
        info.attach(goback, 0, 0, 1, 6)
        info.attach(self.labels["flow"], 1, 0, 1, 1)
        info.attach(self.labels["extrude_factor"], 2, 0, 1, 1)
        info.attach(self.labels["flowrate_lbl"], 1, 1, 1, 1)
        info.attach(self.labels["flowrate"], 2, 1, 1, 1)
        info.attach(self.labels["pa_lbl"], 1, 2, 1, 1)
        info.attach(self.labels["advance"], 2, 2, 1, 1)
        info.attach(self.labels["fila_used_lbl"], 1, 3, 1, 1)
        info.attach(self.labels["filament_used"], 2, 3, 1, 1)
        info.attach(self.labels["fila_total_lbl"], 1, 4, 1, 1)
        info.attach(self.labels["filament_total"], 2, 4, 1, 1)
        self.extrusion_grid = info
        self.buttons["extrusion"].connect("clicked", self.switch_info, self.extrusion_grid)

    def create_move_grid(self, widget=None):
        goback = self._gtk.Button("back", None, "color2", self.bts, Gtk.PositionType.TOP, False)
        goback.connect("clicked", self.switch_info, self.status_grid)
        goback.set_hexpand(False)
        goback.get_style_context().add_class("printing-info")

        pos_box = Gtk.Box(spacing=5)
        pos_box.add(self.labels["pos_x"])
        pos_box.add(self.labels["pos_y"])
        pos_box.add(self.labels["pos_z"])

        info = Gtk.Grid(hexpand=True, vexpand=True, halign=Gtk.Align.START)
        info.get_style_context().add_class("printing-info-secondary")
        info.attach(goback, 0, 0, 1, 6)
        info.attach(self.labels["speed_lbl"], 1, 0, 1, 1)
        info.attach(self.labels["req_speed"], 2, 0, 1, 1)
        info.attach(self.labels["accel_lbl"], 1, 1, 1, 1)
        info.attach(self.labels["max_accel"], 2, 1, 1, 1)
        info.attach(pos_box, 1, 2, 2, 1)
        info.attach(self.labels["zoffset_lbl"], 1, 3, 1, 1)
        info.attach(self.labels["zoffset"], 2, 3, 1, 1)
        info.attach(self.labels["height_lbl"], 1, 4, 1, 1)
        info.attach(self.labels["height"], 2, 4, 1, 1)
        info.attach(self.labels["layer_lbl"], 1, 5, 1, 1)
        info.attach(self.labels["layer"], 2, 5, 1, 1)
        self.move_grid = info
        self.buttons["z"].connect("clicked", self.switch_info, self.move_grid)
        self.buttons["speed"].connect("clicked", self.switch_info, self.move_grid)

    def create_time_grid(self, widget=None):
        goback = self._gtk.Button("back", None, "color3", self.bts, Gtk.PositionType.TOP, False)
        goback.connect("clicked", self.switch_info, self.status_grid)
        goback.set_hexpand(False)

        info = Gtk.Grid()
        info.get_style_context().add_class("printing-info-secondary")
        info.attach(goback, 0, 0, 1, 6)
        info.attach(self.labels["elapsed"], 1, 0, 1, 1)
        info.attach(self.labels["duration"], 2, 0, 1, 1)
        info.attach(self.labels["left"], 1, 1, 1, 1)
        info.attach(self.labels["time_left"], 2, 1, 1, 1)
        info.attach(self.labels["total"], 1, 2, 1, 1)
        info.attach(self.labels["est_time"], 2, 2, 1, 1)
        info.attach(self.labels["slicer"], 1, 3, 1, 1)
        info.attach(self.labels["slicer_time"], 2, 3, 1, 1)
        info.attach(self.labels["file_tlbl"], 1, 4, 1, 1)
        info.attach(self.labels["file_time"], 2, 4, 1, 1)
        info.attach(self.labels["fila_tlbl"], 1, 5, 1, 1)
        info.attach(self.labels["filament_time"], 2, 5, 1, 1)
        self.time_grid = info
        self.buttons["elapsed"].connect("clicked", self.switch_info, self.time_grid)
        self.buttons["left"].connect("clicked", self.switch_info, self.time_grid)

    def switch_info(self, widget=None, info=None):
        if not info:
            logging.debug("No info to attach")
            return
        if self._screen.vertical_mode:
            self.labels["info_grid"].remove_row(3)
            self.labels["info_grid"].attach(info, 0, 3, 1, 1)
        else:
            self.labels["info_grid"].remove_column(1)
            self.labels["info_grid"].attach(info, 1, 0, 1, 1)
        self.labels["info_grid"].show_all()

    def on_draw(self, da, ctx):
        w = da.get_allocated_width()
        h = da.get_allocated_height()
        r = min(w, h) * 0.42

        ctx.set_source_rgb(0.13, 0.13, 0.13)
        ctx.set_line_width(self._gtk.font_size * 0.75)
        ctx.translate(w / 2, h / 2)
        ctx.arc(0, 0, r, 0, 2 * pi)
        ctx.stroke()
        ctx.set_source_rgb(0.718, 0.110, 0.110)
        ctx.arc(0, 0, r, 3 / 2 * pi, 3 / 2 * pi + (self.progress * 2 * pi))
        ctx.stroke()

    def activate(self):
        if self.remaining_scroll_timeout is None:
            self.remaining_scroll_timeout = GLib.timeout_add(40, self.scroll_remaining)
        if self.flow_timeout is None:
            self.flow_timeout = GLib.timeout_add_seconds(2, self.update_flow)
        if self.animation_timeout is None:
            self.animation_timeout = GLib.timeout_add(500, self.animate_label)
        self.show_buttons_for_state()

    def _clear_resume(self):
        self._resume_request = None
        dialog = getattr(self, "_resume_dock_dialog", None)
        self._resume_dock_dialog = None
        if dialog is not None and dialog in self._screen.dialogs:
            self._gtk.remove_dialog(dialog)

    def deactivate(self):
        self._restart_token = None
        self._clear_resume()
        if self.remaining_scroll_timeout is not None:
            GLib.source_remove(self.remaining_scroll_timeout)
            self.remaining_scroll_timeout = None
        if self.flow_timeout is not None:
            GLib.source_remove(self.flow_timeout)
            self.flow_timeout = None
        if self.animation_timeout is not None:
            GLib.source_remove(self.animation_timeout)
            self.animation_timeout = None
        if self.state_timeout is not None:
            GLib.source_remove(self.state_timeout)
            self.state_timeout = None

    def remaining_layout(self, label):
        prefix = self.labels["left"].get_text() + " "
        value = label.get_text()
        body = value[len(prefix):] if value.startswith(prefix) else value
        prefix_layout = label.create_pango_layout(prefix)
        body_layout = label.create_pango_layout(body)
        prefix_width, _ = prefix_layout.get_pixel_size()
        available = min(label.get_allocated_width(), max(40, self._screen.width // 2 - 44))
        return prefix_layout, body_layout, prefix_width, max(1, available - prefix_width)

    def draw_remaining(self, label, cr):
        if hasattr(self,'d3_readouts'):return False
        prefix, body, prefix_width, available = self.remaining_layout(label)
        width, height = body.get_pixel_size()
        self.remaining_offset = min(self.remaining_offset, max(0, width - available))
        color = label.get_style_context().get_color(label.get_state_flags())
        cr.save()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        y = (label.get_allocated_height() - height) / 2
        cr.move_to(0, y)
        PangoCairo.show_layout(cr, prefix)
        cr.rectangle(prefix_width, 0, available, label.get_allocated_height())
        cr.clip()
        cr.move_to(prefix_width - self.remaining_offset, y)
        PangoCairo.show_layout(cr, body)
        cr.restore()
        return True

    def scroll_remaining(self):
        # Design 3 uses bounded static labels; legacy marquee minimum widths
        # assume a full-width page without the sidebar and overflow this layout.
        if hasattr(self,'d3_readouts'):return True
        from ks_includes.info_marquee import tick
        tick(self)
        label = find_widget(self.buttons["left"], Gtk.Label)
        now = monotonic()
        delta = min(now - self.remaining_last_tick, 0.1)
        self.remaining_last_tick = now
        _, body, _, available = self.remaining_layout(label)
        width, _ = body.get_pixel_size()
        maximum = max(0, width - available)
        if maximum == 0:
            self.remaining_offset = 0.0
        elif now >= self.remaining_wait_until:
            if self.remaining_offset >= maximum:
                self.remaining_offset = 0.0
                self.remaining_wait_until = now + 2
            else:
                self.remaining_offset = min(maximum, self.remaining_offset + delta * 35)
                if self.remaining_offset >= maximum:
                    self.remaining_wait_until = now + 2
        label.queue_draw()
        return True

    def lower_bed(self, widget):
        if self.state in ("complete", "cancelled", "error", "standby"):
            self._screen._ws.api.gcode_script("SCREEN_LOWER_BED_10")

    def create_buttons(self):
        self.buttons = {
            "cancel": self._gtk.Button("stop", _("Cancel"), "color2"),
            "control": self._gtk.Button("settings", _("Settings"), "color3"),
            "fine_tune": self._gtk.Button("fine-tune", _("Fine Tuning"), "color4"),
            "menu": self._gtk.Button("complete", _("Main Menu"), "color4"),
            "pause": self._gtk.Button("pause", _("Pause"), "color1"),
            "lower_bed": self._gtk.Button("arrow-down", _("Lower Z"), "color1"),
            "restart": self._gtk.Button("refresh", _("Restart"), "color3"),
            "resume": self._gtk.Button("resume", _("Resume"), "color1"),
            "save_offset_probe": self._gtk.Button("home-z", _("Save Z") + "\n" + "Probe", "color1"),
            "save_offset_endstop": self._gtk.Button(
                "home-z", _("Save Z") + "\n" + "Endstop", "color2"
            ),
        }
        self.buttons["cancel"].connect("clicked", self.cancel)
        self.buttons["control"].connect("clicked", self._screen._go_to_submenu, "")
        self.buttons["fine_tune"].connect("clicked", self.menu_item_clicked, {"panel": "fine_tune"})
        self.buttons["menu"].connect("clicked", self.close_panel)
        self.buttons["pause"].connect("clicked", self.pause)
        self.buttons["lower_bed"].connect("clicked", self.lower_bed)
        self.buttons["restart"].connect("clicked", self.restart)
        self.buttons["resume"].connect("clicked", self.resume)
        self.buttons["save_offset_probe"].connect("clicked", self.save_offset, "probe")
        self.buttons["save_offset_endstop"].connect("clicked", self.save_offset, "endstop")

    def save_offset(self, widget, device):
        sign = "+" if self.zoffset > 0 else "-"
        label = Gtk.Label(hexpand=True, vexpand=True, wrap=True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        saved_z_offset = None
        msg = f"Apply {sign}{abs(self.zoffset)} offset to {device}?"
        if device == "probe":
            msg = _("Apply {sign}{offset:.3f} offset to Probe?").format(
                sign=sign, offset=abs(self.zoffset)
            )
            if probe := self._printer.get_probe():
                saved_z_offset = probe["z_offset"]
        elif device == "endstop":
            msg = _("Apply {sign}{offset:.3f} offset to Endstop?").format(
                sign=sign, offset=abs(self.zoffset)
            )
            if "stepper_z" in self._printer.get_config_section_list():
                saved_z_offset = self._printer.get_config_section("stepper_z")["position_endstop"]
            elif "stepper_a" in self._printer.get_config_section_list():
                saved_z_offset = self._printer.get_config_section("stepper_a")["position_endstop"]
        if saved_z_offset:
            msg += "\n\n" + _("Saved offset: %s") % saved_z_offset
        label.set_label(msg)
        buttons = [
            {"name": _("Apply"), "response": Gtk.ResponseType.APPLY, "style": "dialog-default"},
            {"name": _("Cancel"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-error"},
        ]
        self._gtk.Dialog(_("Save Z"), buttons, label, self.save_confirm, device)

    def save_confirm(self, dialog, response_id, device):
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.APPLY:
            if device == "probe":
                self._screen._ws.api.gcode_script("Z_OFFSET_APPLY_PROBE")
            if device == "endstop":
                self._screen._ws.api.gcode_script("Z_OFFSET_APPLY_ENDSTOP")
            self._screen._ws.api.gcode_script("SAVE_CONFIG")

    def restart(self, widget):
        if self.state == "cancelled" and "SCREEN_MESH_SELECT" in self._printer.available_commands:
            self.restart_cancelled()
            return
        buttons = [
            {
                "name": _("Restart Print"),
                "response": Gtk.ResponseType.OK,
                "style": "dialog-default",
            },
            {"name": _("Go Back"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-info"},
        ]
        label = Gtk.Label(hexpand=True, vexpand=True, wrap=True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_markup(_("Are you sure you wish to restart this print?"))
        self._gtk.Dialog(_("Restart"), buttons, label, self.restart_confirm)

    def restart_cancelled(self):
        if not self.filename or not self.buttons["restart"].get_sensitive():
            return
        from ks_includes.print_controls import set_policy

        filename = self.filename
        socket = self._screen._ws
        enabled = int(self.restart_mesh_switch.get_active())
        self.disable_button("restart")
        self.restart_mesh_switch.set_sensitive(False)

        token = self._restart_token = object()

        def current():
            return (self._restart_token is token and self.state == "cancelled"
                    and self.filename == filename and self._screen._ws is socket and socket.connected)

        def failed(message=None):
            if self._restart_token is not token:
                return False
            self._restart_token = None
            self.restart_mesh_switch.set_sensitive(True)
            if self.state == "cancelled" and self.filename == filename:
                self.enable_button("restart")
            if message:
                self._screen.show_popup_message(str(message))

        def mesh_selected(result, *args):
            if not current() or not isinstance(result, dict) or "error" in result or result.get('result') != 'ok':
                failed(_('Print start not confirmed. Check printer status before retrying.'))
                return
            self._restart_token = None
            self.restart_print()

        def select_mesh():
            if not current():
                failed()
                return
            if not socket.send_method("printer.gcode.script",
                                      {"script": f"SCREEN_MESH_SELECT ENABLE={enabled}" + mesh_language(self._screen, enabled)}, mesh_selected):
                failed(_("Printer connection unavailable"))

        def policy_finished(result=None):
            if not result or "error" in result:
                failed()

        GLib.timeout_add_seconds(30, failed, _('Print start not confirmed. Check printer status before retrying.'))
        set_policy(self._screen, False, select_mesh, finished=policy_finished)

    def restart_print(self):
        if self.filename:
            self.disable_button("restart")
            if self.state == "error":
                self._screen._ws.api.gcode_script("SDCARD_RESET_FILE")
            self._screen._ws.api.print_start(self.filename)
            logging.info(f"Starting print: {self.filename}")
            self.new_print()
        else:
            logging.info(f"Could not restart {self.filename}")

    def restart_confirm(self, dialog, response_id):
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.OK:
            from ks_includes.print_controls import set_policy
            socket, filename, state = self._screen._ws, self.filename, self.state
            token = self._restart_token = object()

            def restart():
                if self._restart_token is token:
                    self._restart_token = None
                    if (socket is self._screen._ws and socket.connected
                            and self.filename == filename and self.state == state):
                        self.restart_print()

            def expire():
                if self._restart_token is token:
                    self._restart_token = None
                    self._screen.show_popup_message(_('Print start not confirmed. Check printer status before retrying.'))
                return False

            GLib.timeout_add_seconds(30, expire)
            set_policy(self._screen, False, restart)

    def _dock_hold(self):
        status = self._printer.get_stat("fast_cancel") or {}
        return bool(status.get("aux_inspection")) or status.get("phase") == "dock_sensor_hold"

    def resume(self, widget):
        dialog = getattr(self, "_resume_dock_dialog", None)
        if dialog is not None and dialog in self._screen.dialogs:
            dialog.present()
            return
        self._query_resume(widget, None)

    def _query_resume(self, widget, confirmed):
        if self.state != "paused" or getattr(self._screen, "_lugo_cancel_pending", False):
            return
        socket, filename = self._screen._ws, self.filename
        held = self._dock_hold()
        token = self._resume_request = object()

        def checked(response, *args):
            if self._resume_request is not token:
                return False
            self._resume_request = None
            if (self.state != "paused" or socket is not self._screen._ws or filename != self.filename
                    or getattr(self._screen, "_lugo_cancel_pending", False)):
                return False
            result = response.get("result") if isinstance(response, dict) and "error" not in response else None
            status = result.get("status") if isinstance(result, dict) else None
            if not isinstance(status, dict):
                self._screen.show_popup_message(_("Unable to confirm printer state"))
                return False
            self._resume_status(status, widget, confirmed, held)
            return False

        GLib.timeout_add_seconds(5, checked, None)
        if not socket.send_method("printer.objects.query", {"objects": {
                "fast_cancel": None, "pause_resume": ["is_paused"],
                "filament_switch_sensor toolhead_sensor": None}}, checked):
            checked(None)

    def _resume_status(self, status, widget, confirmed, held):
        cancel = status.get("fast_cancel")
        pause = status.get("pause_resume")
        if (not isinstance(cancel, dict) or not isinstance(pause, dict)
                or pause.get("is_paused") is not True or cancel.get("requested") is not False
                or cancel.get("cleaning") is not False or not isinstance(cancel.get("phase"), str)
                or not cancel["phase"].strip()):
            self._screen.show_popup_message(_("Unable to confirm printer state"))
            return
        inspection = cancel.get("aux_inspection")
        if inspection == "inspect":
            self._screen.show_popup_message(_("Park all tools before pressing Resume"))
            return
        if inspection == "waiting":
            self._screen.show_popup_message(_("Checking the tool sensor. Wait and press Resume again."))
            return
        if inspection and (inspection != "confirm" or cancel["phase"] != "dock_sensor_hold"):
            self._screen.show_popup_message(_("Dock recovery is unavailable. Inspect the tool and cancel the held print."))
            return
        if cancel["phase"] != "dock_sensor_hold":
            if held or confirmed is not None or self._dock_hold():
                self._screen.show_popup_message(_("Unable to confirm printer state"))
                return
            self._screen._send_action(widget, "printer.print.resume", {})
            self._screen.show_all()
            return
        rid = cancel.get("dock_recovery_id")
        if (type(rid) is not int or rid <= 0 or cancel.get("dock_recovery_ready") is not True
                or (confirmed is not None and rid != confirmed)):
            self._screen.show_popup_message(_("Dock recovery is unavailable. Inspect the tool and cancel the held print."))
            return
        sensor = status.get("filament_switch_sensor toolhead_sensor")
        sensor = sensor if isinstance(sensor, dict) else {}
        empty = sensor.get("state") == "disconnected" and sensor.get("filament_detected") is False
        if confirmed == rid and empty:
            self._screen._send_action(None, "printer.gcode.script",
                                      {"script": f"TOOLHEAD_RESUME_DOCK CONFIRMED={rid:d}"})
            return
        if sensor.get("state") == "connected" or sensor.get("filament_detected") is True:
            message = _("A toolhead is on the mount. Return it to its dock.")
        elif not empty:
            message = _("Sensor unstable. Check the mount and retry.")
        else:
            message = ""
        question = _("Confirm all tools are in their docks and the mount is empty.")
        if inspection == "confirm":
            question = _("Check contacts and nozzle. Confirm every tool is in its own dock, the mount is empty and the path is clear. Confirmation starts motion and reheating.")
        label = Gtk.Label(hexpand=True, vexpand=True, wrap=True, justify=Gtk.Justification.CENTER)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_width_chars(1)
        label.set_text((message + "\n\n" if message else "") + question)
        buttons = [
            {"name": _("All docked"), "response": Gtk.ResponseType.YES, "style": "dialog-info"},
            {"name": _("Go Back"), "response": Gtk.ResponseType.NO, "style": "dialog-error"},
        ]
        self._dock_identity = (self._screen._ws, self.filename, rid)
        self._resume_dock_dialog = self._gtk.Dialog(
            _("Check tool docks"), buttons, label, self.resume_dock_confirm, rid)

    def resume_dock_confirm(self, dialog, response_id, recovery_id):
        if dialog is None or dialog is not getattr(self, "_resume_dock_dialog", None):
            return
        self._resume_dock_dialog = None
        self._gtk.remove_dialog(dialog)
        if self._dock_identity != (self._screen._ws, self.filename, recovery_id):
            self._screen.show_popup_message(_("Unable to confirm printer state"))
            return
        if response_id == Gtk.ResponseType.YES:
            self._query_resume(None, recovery_id)

    def pause(self, widget):
        self.disable_button("pause", "resume")
        self._screen._send_action(widget, "printer.print.pause", {})
        self._screen.show_all()

    def cancel(self, widget):
        self._clear_resume()
        buttons = [
            {"name": _("Cancel Print"), "response": Gtk.ResponseType.OK, "style": "dialog-error"},
            {"name": _("Go Back"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-info"},
        ]
        if not self._dock_hold() and len(self._printer.get_stat("exclude_object", "objects") or []) > 1:
            buttons.insert(0, {"name": _("Exclude Object"), "response": Gtk.ResponseType.APPLY})
        label = Gtk.Label(hexpand=True, vexpand=True, wrap=True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_markup(_("Are you sure you wish to cancel this print?"))
        self._gtk.Dialog(_("Cancel"), buttons, label, self.cancel_confirm)

    def cancel_confirm(self, dialog, response_id):
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.APPLY:
            self.menu_item_clicked(None, {"panel": "exclude"})
            return
        if response_id != Gtk.ResponseType.OK:
            self.enable_button("pause", "cancel")
            return
        logging.debug("Canceling print")
        self.set_state("cancelling")
        self.disable_button("pause", "resume", "cancel")
        self._screen._lugo_cancel_pending = True
        socket = self._screen._ws
        token = self._screen._cancel_token = object()

        def reconcile(response=None, *args):
            if self._screen._cancel_token is not token:
                return False
            self._screen._cancel_token = None
            if not self._screen._lugo_cancel_pending:
                return False
            self._screen._lugo_cancel_pending = False
            if socket is self._screen._ws and socket.connected:
                self.set_state(self._printer.get_stat('print_stats', 'state') or self.state)
            if not response or "error" in response:
                self._screen.show_popup_message(_('Cancel not confirmed. Check printer status.'))
            return False

        def received(response, *args):
            if not response or 'error' in response:
                return reconcile(response)
            return False

        GLib.timeout_add_seconds(12, reconcile)
        try:
            if not socket.send_method("printer.fast_cancel.request", {}, received):
                reconcile()
        except Exception:
            reconcile()

    def close_panel(self, widget=None):
        if self.can_close:
            logging.debug("Closing job_status panel")
            self._screen.state_ready(wait=False)

    def enable_button(self, *args):
        for arg in args:
            self.buttons[arg].set_sensitive(True)

    def disable_button(self, *args):
        for arg in args:
            self.buttons[arg].set_sensitive(False)

    def new_print(self):
        self.restart_mesh_switch.set_active(True)
        self.restart_mesh_switch.set_sensitive(True)
        self._screen.screensaver.close()
        if "virtual_sdcard" in self._printer.data:
            logging.info("resetting progress")
            self._printer.data["virtual_sdcard"]["progress"] = 0
        self._screen.screensaver.print_percent = 0
        self.update_progress(0.0)
        self.set_state("printing")

    def process_update(self, action, data):
        if hasattr(self,"design3_progress"):
            self.design3_progress.set_fraction(max(0,min(1,self.progress)))
        from ks_includes.print_controls import update_controls
        update_controls(self)
        if action == "notify_gcode_response":
            if "action:cancel" in data:
                self.set_state("cancelled")
            elif "action:paused" in data:
                self.set_state("paused")
            elif "action:resumed" in data:
                self.set_state("printing")
            return
        elif action == "notify_metadata_update" and data["filename"] == self.filename:
            self._gtk.clear_file_image_cache()
            self.get_file_metadata(response=True)
        elif action != "notify_status_update":
            return

        if 'fast_cancel' in data:
            self.set_state(self._printer.get_stat('print_stats', 'state') or self.state)

        for x in self._printer.get_temp_devices():
            if x in data:
                self.update_temp(
                    x,
                    self._printer.get_stat(x, "temperature"),
                    self._printer.get_stat(x, "target"),
                    self._printer.get_stat(x, "power"),
                    digits=0,
                )
                if x in self.buttons["extruder"]:
                    self.buttons["extruder"][x].set_label(self.labels[x].get_text())
                elif x in self.buttons["heater"]:
                    self.buttons["heater"][x].set_label(self.labels[x].get_text())

        if "display_status" in data and "message" in data["display_status"]:
            if data["display_status"]["message"]:
                from ks_includes.lugo_i18n import translate_text
                self.labels["lcdmessage"].set_label(_lugo_print_message(str(data["display_status"]["message"]), self.state, self.progress, translate_text))
                self.labels["lcdmessage"].show()
            else:
                if self.state not in ('paused', 'cancelled', 'cancelling', 'complete'):
                    self.labels["lcdmessage"].hide()

        if "toolhead" in data:
            if (
                "extruder" in data["toolhead"]
                and data["toolhead"]["extruder"] != self.current_extruder
            ):
                self.current_extruder = data["toolhead"]["extruder"]
                if not self.idex:
                    self.labels["temp_grid"].remove_column(0)
                    self.labels["temp_grid"].insert_column(0)
                    self.labels["temp_grid"].attach(
                        self.buttons["extruder"][self.current_extruder], 0, 0, 1, 1
                    )
                self._screen.show_all()
            if "max_accel" in data["toolhead"]:
                self.labels["max_accel"].set_label(
                    f"{data['toolhead']['max_accel']:.0f} {self.mms2}"
                )
        if "extruder" in data and "pressure_advance" in data["extruder"]:
            self.labels["advance"].set_label(f"{data['extruder']['pressure_advance']:.3f}")

        if "gcode_move" in data:
            if "gcode_position" in data["gcode_move"]:
                self.pos_z = round(float(data["gcode_move"]["gcode_position"][2]), 2)
                self.buttons["z"].set_label(
                    f"Z: {self.pos_z:.2f}{f'/{self.oheight}' if self.oheight > 0 else ''}"
                    f"{f'{self.mm}' if self._screen.width > 500 else ''}"
                )
            if "extrude_factor" in data["gcode_move"]:
                self.extrusion = round(float(data["gcode_move"]["extrude_factor"]) * 100)
                self.labels["extrude_factor"].set_label(f"{self.extrusion:3}%")
            if "speed_factor" in data["gcode_move"]:
                self.speed = round(float(data["gcode_move"]["speed_factor"]) * 100)
                self.speed_factor = float(data["gcode_move"]["speed_factor"])
                self.labels["speed_factor"].set_label(f"{self.speed:3}%")
            if "speed" in data["gcode_move"]:
                self.req_speed = round(float(data["gcode_move"]["speed"]) / 60 * self.speed_factor)
                mms_unit = (
                    f"{self.mms}"
                    if self.vel < 1000 and self.req_speed < 1000 and self._screen.width > 500
                    else ""
                )
                self.labels["req_speed"].set_label(
                    f"{self.speed}% {self.vel:3.0f}/{self.req_speed:3.0f} {mms_unit}"
                )
                self.buttons["speed"].set_label(self.labels["req_speed"].get_label())
            if "homing_origin" in data["gcode_move"]:
                self.zoffset = float(data["gcode_move"]["homing_origin"][2])
                self.labels["zoffset"].set_label(f"{self.zoffset:.3f} {self.mm}")
        if "motion_report" in data:
            if "live_position" in data["motion_report"]:
                self.labels["pos_x"].set_label(
                    f"X: {data['motion_report']['live_position'][0]:6.2f}"
                )
                self.labels["pos_y"].set_label(
                    f"Y: {data['motion_report']['live_position'][1]:6.2f}"
                )
                self.labels["pos_z"].set_label(
                    f"Z: {data['motion_report']['live_position'][2]:.2f}"
                )
                pos = data["motion_report"]["live_position"]
                now = time()
                if self.prev_pos is not None:
                    interval = now - self.prev_pos[1]
                    # Calculate Flowrate
                    evelocity = (pos[3] - self.prev_pos[0][3]) / interval
                    self.flowstore.append(self.fila_section * evelocity)
                self.prev_pos = [pos, now]
            if "live_velocity" in data["motion_report"]:
                self.vel = float(data["motion_report"]["live_velocity"])
                mms_unit = (
                    f"{self.mms}"
                    if self.vel < 1000 and self.req_speed < 1000 and self._screen.width > 500
                    else ""
                )
                self.labels["req_speed"].set_label(
                    f"{self.speed}% {self.vel:3.0f}/{self.req_speed:3.0f} {mms_unit}"
                )
                self.buttons["speed"].set_label(self.labels["req_speed"].get_label())
            if "live_extruder_velocity" in data["motion_report"]:
                self.flowstore.append(
                    self.fila_section * float(data["motion_report"]["live_extruder_velocity"])
                )
        fan_label = ""
        for fan in self.fans:
            self.fans[fan]["speed"] = f"{self._printer.get_fan_speed(fan) * 100:.0f}%"
            fan_label += f" {self.fans[fan]['name']}{self.fans[fan]['speed']}"
        if fan_label:
            self.buttons["fan"].set_label(fan_label.strip()[:12])
        if "print_stats" in data:
            if "state" in data["print_stats"]:
                self.set_state(
                    data["print_stats"]["state"],
                    msg=data["print_stats"].get("message", ""),
                )
            if "filename" in data["print_stats"]:
                self.update_filename(data["print_stats"]["filename"])
            if "filament_used" in data["print_stats"]:
                self.labels["filament_used"].set_label(
                    f"{float(data['print_stats']['filament_used']) / 1000:.1f} m"
                )
            if "info" in data["print_stats"]:
                if (
                    "total_layer" in data["print_stats"]["info"]
                    and data["print_stats"]["info"]["total_layer"] is not None
                ):
                    self.labels["total_layers"].set_label(
                        f"{data['print_stats']['info']['total_layer']}"
                    )
                if (
                    "current_layer" in data["print_stats"]["info"]
                    and data["print_stats"]["info"]["current_layer"] is not None
                ):
                    self.labels["layer"].set_label(
                        f"{data['print_stats']['info']['current_layer']} / "
                        f"{self.labels['total_layers'].get_text()}"
                    )
            if "total_duration" in data["print_stats"]:
                self.labels["duration"].set_label(
                    _elapsed_clock(data["print_stats"]["total_duration"])
                )
            if self.state in ["printing", "paused"]:
                self.update_time_left()

    def update_flow(self):
        if not self.flowstore:
            self.flowstore.append(0)
        self.flowrate = median(self.flowstore)
        self.flowstore = []
        self.labels["flowrate"].set_label(f"{self.flowrate:.1f} {self.mms3}")
        self.buttons["extrusion"].set_label(f"{self.extrusion:3}% {self.flowrate:5.1f} {self.mms3}")
        return True

    def update_time_left(self):
        progress = (
            (
                max(
                    self._printer.get_stat("virtual_sdcard", "file_position")
                    - self.file_metadata["gcode_start_byte"],
                    0,
                )
                / (self.file_metadata["gcode_end_byte"] - self.file_metadata["gcode_start_byte"])
            )
            if "gcode_start_byte" in self.file_metadata
            else self._printer.get_stat("virtual_sdcard", "progress")
        )

        elapsed_label = f"{self.labels['elapsed'].get_text()} {self.labels['duration'].get_text()}"
        find_widget(self.buttons["elapsed"], Gtk.Label).set_label(elapsed_label)
        find_widget(self.buttons["elapsed"], Gtk.Label).set_ellipsize(Pango.EllipsizeMode.END)

        # Moonraker last_time does not identify excluded objects. Keep it for
        # history display, but never use an unverified run as an ETA baseline.
        last_time = 0
        slicer_time = (
            self.file_metadata["estimated_time"] if "estimated_time" in self.file_metadata else 0
        )
        print_duration = float(self._printer.get_stat("print_stats", "print_duration"))
        if print_duration < 1:  # No-extrusion
            if last_time:
                print_duration = last_time * progress
            elif slicer_time:
                print_duration = slicer_time * progress
            else:
                print_duration = float(self._printer.get_stat("print_stats", "total_duration"))

        fila_used = float(self._printer.get_stat("print_stats", "filament_used"))
        if (
            "filament_total" in self.file_metadata
            and self.file_metadata["filament_total"] >= fila_used > 0
        ):
            filament_time = print_duration / (fila_used / self.file_metadata["filament_total"])
            self.labels["filament_time"].set_label(self.format_time(filament_time))
        else:
            filament_time = 0
        if progress > 0:
            file_time = print_duration / progress
            self.labels["file_time"].set_label(self.format_time(file_time))
        else:
            file_time = 0

        estimated = 0
        timeleft_type = self._config.get_config()["main"].get("print_estimate_method", "auto")
        if timeleft_type == "file":
            estimated = file_time
        elif timeleft_type == "filament":
            estimated = filament_time
        elif timeleft_type == "slicer":
            estimated = slicer_time
        else:
            estimated = self.estimate_time(
                progress, print_duration, file_time, filament_time, slicer_time, last_time
            )
        from ks_includes.exclusion_eta import adjusted_total
        estimated = adjusted_total(self, estimated, print_duration)
        from ks_includes.recovery_eta_ui import adjusted_total as recovery_total
        estimated = recovery_total(self, estimated, print_duration)
        if estimated > 1:
            progress = min(max(print_duration / estimated, 0), 1)
            self.labels["est_time"].set_label(self.format_time(estimated))
            self.labels["time_left"].set_label(self.format_eta(estimated, print_duration))
            remaining_label = (
                f"{self.labels['left'].get_text()} {self.labels['time_left'].get_text()}"
            )
            find_widget(self.buttons["left"], Gtk.Label).set_label(remaining_label)
            find_widget(self.buttons["left"], Gtk.Label).set_ellipsize(
                Pango.EllipsizeMode.START if self.remaining_show_end else Pango.EllipsizeMode.END)
        else:
            self.labels["est_time"].set_label("-")
            self.labels["time_left"].set_label("-")
            find_widget(self.buttons["left"], Gtk.Label).set_label(self.labels['left'].get_text() + " " + _("Calculating print time"))
        self.update_progress(progress)

    def estimate_time(
        self, progress, print_duration, file_time, filament_time, slicer_time, last_time
    ):
        estimate_above = 0.3
        slicer_time /= sqrt(self.speed_factor)
        if progress <= estimate_above:
            return last_time or slicer_time or filament_time or file_time
        objects = self._printer.get_stat("exclude_object", "objects")
        excluded_objects = self._printer.get_stat("exclude_object", "excluded_objects")
        exclude_compensation = 3 * (len(excluded_objects) / len(objects)) if len(objects) > 0 else 0
        weight_last = 4.0 - exclude_compensation if print_duration < last_time else 0
        weight_slicer = (
            1.0 + estimate_above - progress - exclude_compensation
            if print_duration < slicer_time
            else 0
        )
        weight_filament = (
            min(progress - estimate_above, 0.33) if print_duration < filament_time else 0
        )
        weight_file = progress - estimate_above
        total_weight = weight_last + weight_slicer + weight_filament + weight_file
        if total_weight == 0:
            return 0
        return (
            last_time * weight_last
            + slicer_time * weight_slicer
            + filament_time * weight_filament
            + file_time * weight_file
        ) / total_weight

    def update_progress(self, progress: float):
        self.progress = progress
        if self.state == "printing" and 0 <= progress <= 1:
            self._screen.screensaver.print_percent = trunc(progress * 100)
        self.labels["progress_text"].set_label(f"{trunc(progress * 100)}%")
        from ks_includes.lugo_i18n import translate_text
        message = str(self._printer.get_stat('display_status', 'message') or '')
        self.labels['lcdmessage'].set_label(_lugo_print_message(message, self.state, progress, translate_text))
        self.labels["darea"].queue_draw()

    def set_state(self, state, msg=""):
        cancel = self._printer.get_stat('fast_cancel') or {}
        pending = bool(cancel.get('requested') or cancel.get('cleaning'))
        local_pending = getattr(self._screen, '_lugo_cancel_pending', False)
        if cancel.get("phase") == "dock_sensor_hold" and state == "printing":
            state = "paused"
        if pending or (local_pending and state in ('printing', 'paused')):
            state = 'cancelling'
        elif state in ('cancelled', 'complete', 'error', 'standby'):
            self._screen._lugo_cancel_pending = False
        if state in ("paused", "cancelling", "cancelled", "error") and self.state == "printing":
            self._screen.screensaver.print_percent = trunc(self.progress * 100)
        elif state == "complete" or (state == "printing" and self.state not in ("printing", "paused")):
            self._screen.screensaver.print_percent = None
        if state == "printing":
            self._screen.set_panel_title(
                _("Printing") if self._printer.extrudercount > 0 else _("Working")
            )
        elif state == "complete":
            self.update_progress(1)
            self._screen.set_panel_title(_("Complete"))
            self.buttons["left"].set_label("-")
            self._add_timeout(self._config.get_main_config().getint("job_complete_timeout", 0))
        elif state == "error":
            self._screen.set_panel_title(_("Error"))
            self._screen.show_popup_message(msg)
            self._add_timeout(self._config.get_main_config().getint("job_error_timeout", 0))
        elif state == "cancelling":
            from ks_includes.lugo_i18n import translate_text
            self._screen.set_panel_title(translate_text('Cancelling'))
        elif state == "cancelled" or (state == "standby" and self.state == "cancelled"):
            self._screen.set_panel_title(_("Cancelled"))
            self._add_timeout(self._config.get_main_config().getint("job_cancelled_timeout", 0))
        elif state == "paused":
            if (cancel.get("aux_inspection") == "inspect" or
                    (cancel.get("phase") == "dock_sensor_hold" and cancel.get("dock_recovery_ready"))):
                self._screen.set_panel_title(_("Park all tools before pressing Resume"))
            else:
                self._screen.set_panel_title(_("Paused"))
        elif state == "standby":
            self._screen.set_panel_title(_("Standby"))
        from ks_includes.lugo_i18n import translate_text
        text = _lugo_print_message(str(self._printer.get_stat('display_status', 'message') or ''),
                                   state, self.progress, translate_text)
        self.labels['lcdmessage'].set_label(text)
        self.labels['lcdmessage'].set_visible(bool(text))
        hold = state == "paused" and self._dock_hold()
        if self.state != state or hold != getattr(self, "_showing_hold", False):
            self._clear_resume()
            self._showing_hold = hold
            logging.debug(f"Changing job_status state from '{self.state}' to '{state}'")
            self.state = state
            if self.thumb_dialog:
                self.close_dialog(self.thumb_dialog)
            self.show_buttons_for_state()
            from ks_includes.print_controls import update_controls
            update_controls(self)

    def _add_timeout(self, timeout):
        self._screen.screensaver.close()
        if self.state_timeout is not None:
            GLib.source_remove(self.state_timeout)
            self.state_timeout = None
        if timeout != 0:
            self.state_timeout = GLib.timeout_add_seconds(timeout, self.close_panel)

    def show_buttons_for_state(self):
        self.restart_mesh_row.set_visible(
            self.state == "cancelled" and "SCREEN_MESH_SELECT" in self._printer.available_commands
        )
        self.buttons["button_grid"].remove_row(0)
        self.buttons["button_grid"].insert_row(0)
        if self.state == "printing":
            # A cancelled job's detached button can retain its disabled rendering.
            old_pause = self.buttons["pause"]
            self.buttons["pause"] = self._gtk.Button("pause", _("Pause"), "color1")
            self.buttons["pause"].connect("clicked", self.pause)
            old_pause.destroy()
            self.buttons["button_grid"].attach(self.buttons["pause"], 0, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["cancel"], 1, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["fine_tune"], 2, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["control"], 3, 0, 1, 1)
            self.enable_button("pause", "cancel")
            self._gtk.Button_busy(self.buttons["cancel"], False)
            self._gtk.Button_busy(self.buttons["pause"], False)
            self.buttons["pause"].set_opacity(1.0)
            self.can_close = False
        elif self.state == "paused":
            self.buttons["button_grid"].attach(self.buttons["resume"], 0, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["cancel"], 1, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["fine_tune"], 2, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["control"], 3, 0, 1, 1)
            self.enable_button("resume", "cancel")
            self._gtk.Button_busy(self.buttons["cancel"], False)
            self._gtk.Button_busy(self.buttons["resume"], False)
            self.buttons["resume"].set_opacity(1.0)
            self.can_close = False
        elif self.state == "cancelling":
            self.buttons["button_grid"].attach(self.buttons["resume"], 0, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["cancel"], 1, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["restart"], 2, 0, 1, 1)
            self.buttons["button_grid"].attach(self.buttons["menu"], 3, 0, 1, 1)
            self._gtk.Button_busy(self.buttons["cancel"], True)
            self.disable_button("resume", "restart", "menu")
            self.can_close = False
        else:
            offset = self._printer.get_stat("gcode_move", "homing_origin")
            self.zoffset = float(offset[2]) if offset else 0
            # Keep each available action in its own column, including both Z targets.
            actions = []
            if self.zoffset != 0:
                for target in ("endstop", "probe"):
                    if "Z_OFFSET_APPLY_" + target.upper() in self._printer.available_commands:
                        actions.append("save_offset_" + target)
            actions.append("lower_bed")
            if self.filename:
                actions.append("restart")
                self.enable_button("restart")
            else:
                self.disable_button("restart")
            actions.append("menu")
            for col, key in enumerate(actions):
                self.buttons["button_grid"].attach(self.buttons[key], col, 0, 1, 1)
            self.enable_button("menu")
            self.can_close = True
        from ks_includes.design3_job import footer
        footer(self)
        self.fit_job_thumbnail()
        self.content.show_all()

    def show_file_thumbnail(self):
        if self._screen.vertical_mode:
            max_width = self._gtk.content_width - 32
            max_height = 264
        else:
            max_width = self._screen.width * 0.25
            max_height = self._gtk.content_height * 0.47
        width = min(self.labels["thumbnail"].get_allocated_height(), max_width)
        height = min(self.labels["thumbnail"].get_allocated_height(), max_height)
        if width <= 1 or height <= 1:
            width = max_width
            height = max_height
        self.load_image_async(
            self.filename, width, height, callback=lambda p: self._set_thumbnail(p)
        )

    def _set_thumbnail(self, pixbuf):
        if not self.content.get_parent():
            return
        if image := find_widget(self.labels["thumbnail"], Gtk.Image):
            self._job_thumbnail = pixbuf
            self.fit_job_thumbnail()

    def fit_job_thumbnail(self):
        from gi.repository import GdkPixbuf
        thumb = self.labels["thumbnail"]
        mesh = self.restart_mesh_row.get_visible()
        thumb.set_size_request(-1, 202 if mesh else 250)
        pixbuf = getattr(self, "_job_thumbnail", None)
        image = find_widget(thumb, Gtk.Image)
        if image is None or pixbuf is None:
            return
        height = 188 if mesh else 248
        if pixbuf.get_height() > height:
            width = max(1, round(pixbuf.get_width() * height / pixbuf.get_height()))
            pixbuf = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
        image.set_from_pixbuf(pixbuf)

    def show_fullscreen_thumbnail(self, widget):
        width = self._screen.width * 0.9
        height = self._screen.height * 0.75
        self.load_image_async(
            self.filename,
            width,
            height,
            callback=lambda p: self._show_fullscreen_dialog(p, width, height),
        )

    def _show_fullscreen_dialog(self, pixbuf, width, height):
        if not self.content.get_parent():
            return
        if pixbuf is None:
            return
        image = Gtk.Image.new_from_pixbuf(pixbuf)
        image.set_vexpand(True)
        self.thumb_dialog = self._gtk.Dialog(self.filename, None, image, self.close_dialog)

    def close_dialog(self, dialog=None, response_id=None):
        self._gtk.remove_dialog(dialog)
        self.thumb_dialog = None

    def update_filename(self, filename):
        if not filename or filename == self.filename:
            return

        self.filename = filename
        logging.debug(f"Updating filename to {filename}")
        self.labels["file"].set_label(os.path.splitext(self.filename)[0])
        self.filename_label = {
            "complete": self.labels["file"].get_label(),
            "current": self.labels["file"].get_label(),
        }
        self.get_file_metadata()

    def animate_label(self):
        if self.labels["file"].get_layout().is_ellipsized():
            self.filename_label["current"] = self.filename_label["current"][1:]
            self.labels["file"].set_label(self.filename_label["current"] + " " * 6)
        else:
            self.filename_label["current"] = self.filename_label["complete"]
            self.labels["file"].set_label(self.filename_label["complete"])
        return True

    def get_file_metadata(self, response=False):
        if self._files.file_metadata_exists(self.filename):
            self._update_file_metadata()
        elif not response:
            logging.debug("Cannot find file metadata. Listening for updated metadata")
            self._files.request_metadata(self.filename)
        else:
            logging.debug("Cannot load file metadata")
        self.show_file_thumbnail()

    def _update_file_metadata(self):
        self.file_metadata = self._files.get_file_info(self.filename)
        logging.info(f"Update Metadata. File: {self.filename} Size: {self.file_metadata['size']}")
        if "estimated_time" in self.file_metadata:
            if self.timeleft_type == "slicer":
                self.labels["est_time"].set_label(
                    self.format_time(self.file_metadata["estimated_time"])
                )
            self.labels["slicer_time"].set_label(
                self.format_time(self.file_metadata["estimated_time"])
            )
        if "object_height" in self.file_metadata:
            self.oheight = float(self.file_metadata["object_height"])
            self.labels["height"].set_label(f"{self.oheight:.2f} {self.mm}")
        if "filament_total" in self.file_metadata:
            self.labels["filament_total"].set_label(
                f"{float(self.file_metadata['filament_total']) / 1000:.1f} m"
            )
        if "job_id" in self.file_metadata and self.file_metadata["job_id"]:
            self._screen._ws.api.get_single_job_history(
                self.file_metadata["job_id"], self.set_last_time
            )

    def set_last_time(self, data, method, params):
        if "error" in data or "result" not in data:
            return
        job = data["result"].get("job")
        if job and job.get("status") == "completed" and job.get("print_duration"):
            self.file_metadata["last_time"] = job["print_duration"]
            if self.state in ["printing", "paused"]:
                self.update_time_left()


def _lugo_print_message(message, state, progress, translate):
    import re
    terminal = {'paused': 'Print paused', 'cancelled': 'Print cancelled',
                'cancelling': 'Cancelling', 'complete': 'Print completed'}
    if state in terminal:
        return translate(terminal[state])
    value = re.sub(r'\s+TC\s+\d+(?:/\d+)?', '', message).strip()
    if state == 'printing' and (re.fullmatch(r'\d{1,3}%', value) or
                                value in ('PRINTING...', 'RESUME PRINTING...')):
        percent = max(0, min(100, int(progress * 100)))
        return translate('PRINTING...') + f' {percent}%'
    return translate(value)


def _elapsed_clock(seconds):
    seconds=max(0,int(seconds or 0))
    hours,rem=divmod(seconds,3600)
    minutes,seconds=divmod(rem,60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def mesh_language(screen, enabled):
    if enabled:
        return ''
    try:
        lang = screen._config.get_main_config().get('language', 'en')
        if lang.isascii() and lang.replace('_', '').replace('-', '').isalpha():
            return ' LANG=' + lang
    except Exception:
        pass
    return ''
