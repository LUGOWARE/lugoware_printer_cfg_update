import time
from ks_includes.update_progress_i18n import caption as update_progress_caption
from ks_includes.lugoware_update_progress import Progress
# -*- coding: utf-8 -*-
import logging
import re
import os
import pathlib
import json
import subprocess
import gi

gi.require_version("Gtk", "3.0")
from datetime import datetime
from math import log

from gi.repository import GdkPixbuf, Gio, GLib, Gtk, Pango
from jinja2 import Environment

from ks_includes.screen_panel import ScreenPanel
from ks_includes.svg_gradient import apply_filament_gradient, filament_colors_from_dict

try:
    import psutil

    psutil_available = True
except ImportError:
    psutil_available = False
    logging.debug("psutil is not installed. Unable to do battery check.")

def get_printer_ip():
    try:
        result = subprocess.check_output(
            ["ip", "-j", "route", "get", "1.1.1.1"],
            text=True,
            timeout=1,
        )
        route = json.loads(result)[0]
        address = route.get("prefsrc") or route.get("src")
        if address:
            return address
    except Exception:
        pass

    return "IP —"

class BasePanel(ScreenPanel):
    def __init__(self, screen, title=None):
        super().__init__(screen, title)
        self.current_panel = None
        self.print_return_timer = None
        self.print_return_controllers = (
            (Gtk.GestureMultiPress.new(screen), ("pressed", "released")),
            (Gtk.GestureDrag.new(screen), ("drag-update", "drag-end")),
            (Gtk.EventControllerScroll.new(screen, Gtk.EventControllerScrollFlags.BOTH_AXES), ("scroll",)),
            (Gtk.EventControllerKey.new(screen), ("key-pressed", "key-released")),
        )
        for controller, signals in self.print_return_controllers:
            controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            for name in signals:
                controller.connect(name, self.reset_print_return)
        self.time_min = -1
        self.time_format = self._config.get_main_config().getboolean("24htime", True)
        self.time_update = None
        self.battery_update = None
        self.spoolman_update = None
        self.titlebar_items = []
        self.titlebar_name_type = None
        self.titlebar_labels = {}
        self.titlebar_populated = False
        self.spoolman_low_limit = 20
        self.spoolman_current_colors = None
        self.current_extruder = None
        self.last_usage_report = datetime.now()
        self.usage_report = 0
        # Action bar buttons
        self.abscale = self.bts * 1.1
        self.control["back"] = self._gtk.Button("back", scale=self.abscale)
        self.control["back"].connect("clicked", self.back)
        self.control["home"] = self._gtk.Button("main", scale=self.abscale)
        self.control["home"].connect("clicked", self.home)
        for control in self.control:
            self.set_control_sensitive(False, control)
        self.control["estop"] = self._gtk.Button("emergency", scale=self.abscale)
        self.control["estop"].connect("clicked", self.emergency_stop)
        self.control["estop"].set_no_show_all(True)
        self.shutdown = {
            "panel": "shutdown",
        }
        self.control["shutdown"] = self._gtk.Button("shutdown", scale=self.abscale)
        self.control["shutdown"].connect("clicked", self.menu_item_clicked, self.shutdown)
        self.control["shutdown"].set_no_show_all(True)
        self.control["printer_select"] = self._gtk.Button("shuffle", scale=self.abscale)
        self.control["printer_select"].connect("clicked", self._screen.show_printer_select)
        self.control["printer_select"].set_no_show_all(True)

        self.shortcut = {}
        self.shortcut["panel"] = self._config.get_main_config().get(
            "side_shortcut_target", fallback="notifications"
        )
        self.shortcut["icon"] = self._get_shortcut_icon(self.shortcut["panel"])
        self.control["shortcut"] = self._gtk.Button(self.shortcut["icon"], scale=self.abscale)
        self.control["shortcut"].connect("clicked", self._shortcut_clicked, self.shortcut)

        # Any action bar button should close the keyboard
        for item in self.control:
            self.control[item].connect("clicked", self._screen.remove_keyboard)

        # Action bar
        self.action_bar = Gtk.Box(spacing=5)
        self.action_bar.get_style_context().add_class("action_bar")
        self.action_bar.add(self.control["back"])
        self.action_bar.add(self.control["home"])
        self.action_bar.add(self.control["printer_select"])
        self.action_bar.add(self.control["shortcut"])
        self.action_bar.add(self.control["estop"])
        self.action_bar.add(self.control["shutdown"])
        self.show_printer_select(len(self._config.get_printers()) > 1)

        # Titlebar

        # This box will be populated with titlebar_items
        self.control["item_box"] = Gtk.Box(spacing=10)

        self.titlelbl = Gtk.Label(
            hexpand=True, halign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.END
        )

        from ks_includes.lugo_layout import fit_title
        fit_title(self.titlelbl)

        # LUGOWARE version label style
        from gi.repository import Pango as VersionPango
        self.control["time"] = Gtk.Label(label="V—")
        version_style = VersionPango.AttrList()
        version_style.insert(VersionPango.attr_scale_new(0.8))
        self.control["time"].set_attributes(version_style)
        version_style = VersionPango.AttrList()
        version_style.insert(VersionPango.attr_scale_new(0.8))
        self.control["time"].set_attributes(version_style)
        self.control["time_box"] = Gtk.Box(halign=Gtk.Align.END)
        self.control["time_box"].pack_end(self.control["time"], True, True, 10)

        self.battery_icons = self.load_battery_icons()
        self.labels["battery"] = Gtk.Label()
        self.labels["battery_icon"] = self._gtk.Image()
        self.labels["battery_icon"].set_from_pixbuf(self.battery_icons["unknown"])
        self.control["battery_box"] = Gtk.Box(halign=Gtk.Align.END)
        self.control["battery_box"].set_no_show_all(True)
        self.control["battery_box"].add(self.labels["battery"])
        self.control["battery_box"].add(self.labels["battery_icon"])
        for widget in self.control["battery_box"]:
            widget.show()

        self.labels["spoolman_icon"] = Gtk.Image()
        self.labels["spoolman_icon"].set_from_pixbuf(self.get_spoolman_icon_pixbuf())
        self.labels["spoolman_weight"] = Gtk.Label(label="?")
        spoolman_box = Gtk.Box()
        spoolman_box.pack_start(self.labels["spoolman_icon"], False, False, 7)
        spoolman_box.pack_start(self.labels["spoolman_weight"], False, False, 0)
        self.control["spoolman_box"] = Gtk.EventBox()
        self.control["spoolman_box"].add(spoolman_box)
        self.control["spoolman_box"].connect("button-press-event", self.open_spool_panel)

        self.titlebar = Gtk.Box(spacing=5, valign=Gtk.Align.CENTER)
        self.titlebar.get_style_context().add_class("title_bar")
        self.titlebar.add(self.control["item_box"])
        self.titlebar.add(self.titlelbl)
        self.titlebar.add(self.control["time_box"])
        self.titlebar.add(self.control["battery_box"])
        self.set_title(title)

        # Main layout
        self.main_grid = Gtk.Grid()
        self._build_main_grid()

        from ks_includes.design3_native import install
        install(self)
        from ks_includes.tool_observer import TestObserver
        self.tool_observer = TestObserver(self)
        self.update_time()

    def _reconfigure_main_grid(self):
        self.main_grid.remove(self.titlebar)
        self.main_grid.remove(self.content)
        self.main_grid.remove(self.action_bar)
        self._build_main_grid()

    def _build_main_grid(self):
        self.action_bar.set_size_request(62, -1)
        self.main_grid.attach(self.titlebar, 0, 0, 2, 1)
        self.main_grid.attach(self.action_bar, 0, 1, 1, 1)
        self.main_grid.attach(self.content, 1, 1, 1, 1)
        self.action_bar.set_orientation(Gtk.Orientation.VERTICAL)
        self.action_bar.set_hexpand(False)
        self.action_bar.set_vexpand(True)

    def load_battery_icons(self):
        img_size = self._gtk.img_scale * self.bts
        return {
            "charging": self._gtk.PixbufFromIcon("battery-charging", img_size, img_size),
            "100": self._gtk.PixbufFromIcon("battery-100", img_size, img_size),
            "75": self._gtk.PixbufFromIcon("battery-75", img_size, img_size),
            "50": self._gtk.PixbufFromIcon("battery-50", img_size, img_size),
            "25": self._gtk.PixbufFromIcon("battery-25", img_size, img_size),
            "0": self._gtk.PixbufFromIcon("battery-0", img_size, img_size),
            "unknown": self._gtk.PixbufFromIcon("battery-unknown", img_size, img_size),
        }

    def reload_icons(self):
        button: Gtk.Button
        for button in self.action_bar.get_children():
            if not isinstance(button, Gtk.Button):
                continue
            img = button.get_image()
            name = button.get_name()
            pixbuf = img.get_pixbuf()
            if pixbuf is not None:
                size = pixbuf.get_width()
            else:
                logging.error(f"Couldn't get pixbuf for {name},a custom theme may have caused this")
                size = self._gtk.img_scale * self.abscale * 1.4
            button.set_image(self._gtk.Image(name, size, size))
            from ks_includes.design3_native import center_nav_icon
            center_nav_icon(button)

        self.battery_icons = self.load_battery_icons()
        self.battery_percentage()

    def get_spoolman_icon_pixbuf(self, colors=None):
        if not colors:
            colors = self.get_active_spoolman_colors()
        klipperscreendir = pathlib.Path(__file__).parent.resolve().parent
        icon_path = os.path.join(
            klipperscreendir, "styles", self._screen.theme, "images", "spool.svg"
        )
        icon_size = self._gtk.img_scale * self.bts * 0.9
        if not os.path.isfile(icon_path):
            icon_path = os.path.join(klipperscreendir, "styles", "spool.svg")
        try:
            svg = pathlib.Path(icon_path).read_text(encoding="utf-8")
            svg = apply_filament_gradient(svg, colors)
            stream = Gio.MemoryInputStream.new_from_data(svg.encode(), None)
            pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(
                stream,
                -1,
                icon_size,
                True,
                None,
            )
            stream.close_async(2)
            return pixbuf
        except Exception as e:
            logging.error(f"Couldn't load spoolman icon: {e}")
            return self._gtk.PixbufFromIcon("spool", icon_size, icon_size)

    def get_active_spoolman_colors(self):
        if (
            self._printer is None
            or not self._printer.active_spool
            or "filament" not in self._printer.active_spool
            or not self._printer.active_spool["filament"]
        ):
            return filament_colors_from_dict(None)
        return filament_colors_from_dict(self._printer.active_spool["filament"])

    def show_titlebar_items(self):
        if self.titlebar_populated:
            return
        if self._printer is None:
            logging.warning("Cannot load Titlebar items, printer not initialized")
            return
        try:
            devices = self._printer.get_temp_devices()
            if not devices:
                return
            img_size = 12
            for device in devices:
                self.titlebar_labels[device] = Gtk.Label(ellipsize=Pango.EllipsizeMode.START)
                self.titlebar_labels[f"{device}_box"] = Gtk.Box()
                icon = self._gtk.Image("d3-bed", img_size, img_size) if device == "heater_bed" else self.get_icon(device, img_size)
                if icon is not None:
                    self.titlebar_labels[f"{device}_box"].pack_start(icon, False, False, 3)
                self.titlebar_labels[f"{device}_box"].pack_start(
                    self.titlebar_labels[device], False, False, 0
                )
                self.titlebar_labels[f"{device}_eventbox"] = Gtk.EventBox()
                self.titlebar_labels[f"{device}_eventbox"].add(
                    self.titlebar_labels[f"{device}_box"]
                )
                self.titlebar_labels[f"{device}_eventbox"].connect(
                    "button-press-event", self.open_temp_panel, device
                )

            # Limit the number of items according to resolution
            nlimit = int(round(log(self._screen.width, 10) * 5 - 10.5))
            n = 0
            if len(self._printer.get_tools()) > (nlimit - 1):
                self.current_extruder = self._printer.get_stat("toolhead", "extruder")
                if self.current_extruder and f"{self.current_extruder}_box" in self.titlebar_labels:
                    self.control["item_box"].add(
                        self.titlebar_labels[f"{self.current_extruder}_eventbox"]
                    )
            else:
                self.current_extruder = False
            for device in devices:
                if n >= nlimit:
                    break
                if device.startswith("extruder") and self.current_extruder is False:
                    self.control["item_box"].add(self.titlebar_labels[f"{device}_eventbox"])
                    n += 1
                elif device.startswith("heater"):
                    self.control["item_box"].add(self.titlebar_labels[f"{device}_eventbox"])
                    n += 1
            for item in self.titlebar_items:
                # Users can fill the bar if they want
                if n >= nlimit + 1:
                    break
                if item == "spool" and self._printer.spoolman:
                    self.add_spoolman_box()
                    n += 1
                    continue
                for device in devices:
                    name = device.split()[1] if len(device.split()) > 1 else device
                    if (
                        name == item
                        and self.titlebar_labels[f"{device}_eventbox"].get_parent() is None
                    ):
                        self.control["item_box"].add(self.titlebar_labels[f"{device}_eventbox"])
                        n += 1
                        break
            if (
                n < nlimit
                and self._printer.spoolman
                and self.control["spoolman_box"].get_parent() != self.control["item_box"]
            ):
                self.add_spoolman_box()
                n += 1

            self.control["item_box"].show_all()
            self.titlebar_populated = True
        except Exception as e:
            logging.debug(f"Couldn't create heaters box: {e}")

    def clear_titlebar_items(self):
        from ks_includes.design3_native import preserve_header_space
        preserve_header_space(self)
        if self.spoolman_update is not None:
            GLib.source_remove(self.spoolman_update)
            self.spoolman_update = None
        for child in list(self.control["item_box"].get_children()):
            self.control["item_box"].remove(child)
        self.titlebar_labels.clear()
        self.titlebar_populated = False

    def add_spoolman_box(self):
        self.control["item_box"].add(self.control["spoolman_box"])
        self.set_spoolman_refresh()

    def open_spool_panel(self, widget=None, event=None):
        self._screen.show_panel("spoolman")
        return True

    def open_temp_panel(self, widget=None, event=None, device=None):
        if device == 'heater_generic Toolhead':
            self._screen.show_panel('toolhead_temperature',title=_('Hotend temperature'))
            return True
        self._screen.show_panel("temperature", extra=device)
        return True

    def get_icon(self, device, img_size):
        if device.startswith("extruder"):
            if self._printer.extrudercount > 1:
                if device == "extruder":
                    device = "extruder0"
                return self._gtk.Image(f"extruder-{device[8:]}", img_size, img_size)
            return self._gtk.Image("extruder", img_size, img_size)
        elif device.startswith("heater_bed"):
            return self._gtk.Image("bed", img_size, img_size)
        # Extra items
        elif self.titlebar_name_type is not None:
            # The item has a name, do not use an icon
            return None
        elif device.startswith("temperature_fan"):
            return self._gtk.Image("fan", img_size, img_size)
        elif device.startswith("heater_generic"):
            return self._gtk.Image("heater", img_size, img_size)
        else:
            return self._gtk.Image("heat-up", img_size, img_size)

    def activate(self):
        if self.time_update is None:
            self.time_update = GLib.timeout_add_seconds(1, self.update_time)
        if self.battery_update is None:
            self.battery_update = GLib.timeout_add_seconds(60, self.battery_percentage)

    def set_spoolman_refresh(self):
        if self.spoolman_update is None:
            rate = self._config.get_config().getfloat("spoolman", "sync_rate", fallback=20)
            self.spoolman_update = GLib.timeout_add_seconds(int(rate), self.fetch_spoolman)

    def get_printer_state(self):
        printing = self._printer and self._printer.state in {"printing", "paused"}
        connected = self._printer and self._printer.state not in {
            "disconnected",
            "startup",
            "shutdown",
            "error",
        }
        printer_select = "printer_select" in self._screen._cur_panels
        return printing, connected, printer_select

    def update_action_bar(self):
        from ks_includes.design3_native import refresh_language
        refresh_language(self)
        printing, connected, printer_select = self.get_printer_state()
        printing = printing or getattr(getattr(self, 'tool_observer', None), 'busy', False)
        self.control["estop"].set_visible(printing)
        self.control["shutdown"].set_visible(not printing)
        self.show_shortcut(self.shortcut["panel"])
        self.show_printer_select(len(self._config.get_printers()) > 1)
        for control in ("back", "home"):
            self.set_control_sensitive(len(self._screen._cur_panels) > 1, control=control)
        is_home=bool(self._screen._cur_panels and self._screen._cur_panels[-1]=='main_menu')
        job=hasattr(self.current_panel,'d3_readouts')
        can_back=(self.current_panel.state in ('cancelled','complete','error')) if job else (not is_home and len(self._screen._cur_panels)>1)
        self.control['back'].set_no_show_all(job and not can_back)
        self.control['back'].set_visible(can_back)
        if job and can_back:self.set_control_sensitive(True,control='back')
        self.set_control_sensitive(True,control='home')
        context=self.control['home'].get_style_context()
        context.add_class('d3-nav-active') if is_home else context.remove_class('d3-nav-active')
        current=self._screen._cur_panels[-1] if self._screen._cur_panels else ''
        for target,button in getattr(self,'design3_nav',{}).items():
            selected=current==target
            if target=='design3_hub':
                selected=target in self._screen._cur_panels and current not in ('main_menu','network')
            ctx=button.get_style_context()
            ctx.add_class('d3-nav-active') if selected else ctx.remove_class('d3-nav-active')
        ctx=self.control['shortcut'].get_style_context()
        ctx.add_class('d3-nav-active') if current=='notifications' else ctx.remove_class('d3-nav-active')
        power_context = self.control['shutdown'].get_style_context()
        power_context.add_class('d3-nav-active') if current == 'shutdown' else power_context.remove_class('d3-nav-active')

    def add_content(self, panel):
        from ks_includes.design3_details import install
        install(panel)
        self.current_panel = panel
        self.update_action_bar()
        self.set_title(panel.title)
        self.content.add(panel.content)
        self.tool_observer.enter()
        self.reset_print_return()

    def can_return_to_print(self):
        screen = self._screen
        return (screen.printer is not None and screen.printer.state == "printing"
                and bool(screen._cur_panels)
                and screen._cur_panels[-1] not in ("job_status", "splash_screen", "printer_select"))

    def reset_print_return(self, *args):
        if self.print_return_timer is not None:
            GLib.source_remove(self.print_return_timer)
            self.print_return_timer = None
        if self.can_return_to_print():
            self.print_return_timer = GLib.timeout_add(30000, self.return_to_print)
        return False

    def return_to_print(self):
        self.print_return_timer = None
        if self.can_return_to_print():
            screen = self._screen
            if (screen.dialogs or screen.keyboard is not None or screen.lock_screen.lock_box is not None
                    or screen.screensaver.is_showing or Gtk.grab_get_current() is not None):
                self.reset_print_return()
            else:
                screen.show_panel("job_status", remove_all=True)
        return False

    def update_spoolman_alert_visuals(self, alert):
        if alert:
            self.labels["spoolman_weight"].get_style_context().add_class("spoolman_low")
        else:
            self.labels["spoolman_weight"].get_style_context().remove_class("spoolman_low")

    def update_spoolman_weight_label(self):
        if self._printer is None:
            return
        if (
            not self._printer.spoolman
            or not self._printer.active_spool
            or "remaining_weight" not in self._printer.active_spool
            or self._printer.active_spool["remaining_weight"] is None
        ):
            self.update_spoolman_alert_visuals(False)
            self.labels["spoolman_weight"].set_label("?")
            return
        remaining_weight = self._printer.active_spool["remaining_weight"]
        self.labels["spoolman_weight"].set_label(f"{round(remaining_weight):.0f} g")
        self.update_spoolman_alert_visuals(remaining_weight <= self.spoolman_low_limit)
        colors = self.get_active_spoolman_colors()
        if colors != self.spoolman_current_colors:
            self.labels["spoolman_icon"].set_from_pixbuf(self.get_spoolman_icon_pixbuf(colors))
            self.spoolman_current_colors = colors

    def fetch_spoolman(self):
        if (
            not self._printer
            or "printer_select" in self._screen._cur_panels
            or self.control["spoolman_box"].get_parent() != self.control["item_box"]
        ):
            logging.debug("Stopping Spoolman updates")
            if self.spoolman_update is not None:
                GLib.source_remove(self.spoolman_update)
                self.spoolman_update = None
            return False
        self._screen.get_active_spool()
        return True

    def _leave_finished_job(self):
        panel = self.current_panel
        if (self._screen._cur_panels[-1:] == ["job_status"]
                and getattr(panel, "can_close", False)
                and panel.state in ("complete", "cancelled", "error")):
            panel.close_panel()
            return True
        return False

    def home(self, widget=None):
        if not self._leave_finished_job():
            self._screen._menu_go_back(widget, True)

    def back(self, widget=None):
        if self._leave_finished_job():
            return
        if self.current_panel is None:
            return
        self._screen.remove_keyboard()
        if (
            hasattr(self.current_panel, "back")
            and not self.current_panel.back()
            or not hasattr(self.current_panel, "back")
        ):
            self._screen._menu_go_back()

    def process_update(self, action, data):
        if action == 'notify_status_update' and hasattr(self, 'design3_led_feedback'):
            self.design3_led_feedback.sync()
        if action == "notify_active_spool_set":
            self.update_spoolman_weight_label()
            return
        if action == "notify_spoolman_status_changed":
            connected = data.get("spoolman_connected", False)
            self._printer.spoolman = connected
            self.update_spoolman_weight_label()
            if not connected:
                if self.spoolman_update is not None:
                    GLib.source_remove(self.spoolman_update)
                    self.spoolman_update = None
            elif self.spoolman_update is None and self._printer.active_spool:
                if self.control["spoolman_box"].get_parent() == self.control["item_box"]:
                    self.set_spoolman_refresh()
            return
        if action == "notify_proc_stat_update":
            cpu = data["system_cpu_usage"]["cpu"]
            memory = (data["system_memory"]["used"] / data["system_memory"]["total"]) * 100
            error = "message_popup_error"
            ctx = self.titlebar.get_style_context()
            msg = f"CPU: {cpu:2.0f}%    RAM: {memory:2.0f}%"
            if cpu > 80 or memory > 85:
                if self.usage_report < 3:
                    self.usage_report += 1
                    return
                self.last_usage_report = datetime.now()
                if not ctx.has_class(error):
                    ctx.add_class(error)
                self._screen.log_notification(f"{self._screen.state.printer_name}: {msg}", 2)
                self.titlelbl.set_label(msg)
            elif ctx.has_class(error):
                if (datetime.now() - self.last_usage_report).seconds < 5:
                    self.titlelbl.set_label(msg)
                    return
                self.usage_report = 0
                ctx.remove_class(error)
                self.titlelbl.set_label(f"{self._screen.state.printer_name}")
            return

        if action == "notify_update_response":
            if self.update_dialog is None:
                self.show_update_dialog()
            logging.info("Update progress: %s", data.get("message", ""))
            terminal = self.render_update_progress(data)
            if terminal:
                logging.info("Update complete")
                if self.update_dialog is not None:
                    try:
                        self.update_dialog.set_response_sensitive(Gtk.ResponseType.OK, True)
                        self.update_dialog.get_widget_for_response(Gtk.ResponseType.OK).show()
                    except AttributeError:
                        logging.error(
                            "error trying to show the updater button the dialog might be closed"
                        )
                        self._screen.state.updating = False
                        if self.update_dialog is not None:
                            self._gtk.remove_dialog(self.update_dialog)
            return
        if action != "notify_status_update" or self._printer is None:
            return
        devices = self._printer.get_temp_devices()
        if not devices:
            return
        for device in devices:
            temp = self._printer.get_stat(device, "temperature")
            if temp and device in self.titlebar_labels:
                name = ""
                if not (device.startswith("extruder") or device.startswith("heater_bed")):
                    if self.titlebar_name_type == "full":
                        name = device.split()[1] if len(device.split()) > 1 else device
                        name = f"{self.prettify(name)}: "
                    elif self.titlebar_name_type == "short":
                        name = device.split()[1] if len(device.split()) > 1 else device
                        name = f"{name[:1].upper()}: "
                self.titlebar_labels[device].set_label(f"{name}{temp:.0f}°")

        if (
            self.current_extruder
            and "toolhead" in data
            and "extruder" in data["toolhead"]
            and data["toolhead"]["extruder"] != self.current_extruder
        ):
            current_key = f"{self.current_extruder}_eventbox"
            new_key = f"{data['toolhead']['extruder']}_eventbox"
            if current_key in self.titlebar_labels and new_key in self.titlebar_labels:
                self.control["item_box"].remove(
                    self.titlebar_labels[f"{self.current_extruder}_eventbox"]
                )
                self.current_extruder = data["toolhead"]["extruder"]
                self.control["item_box"].pack_start(
                    self.titlebar_labels[f"{self.current_extruder}_eventbox"], True, True, 3
                )
                self.control["item_box"].reorder_child(
                    self.titlebar_labels[f"{self.current_extruder}_eventbox"], 0
                )
                self.control["item_box"].show_all()

        return False

    def remove(self, widget):
        self.content.remove(widget)

    def set_control_sensitive(self, value=True, control="shortcut"):
        self.control[control].set_sensitive(value)

    def _get_shortcut_icon(self, panel):
        icons = {
            "notifications": "notifications",
            "lock_screen": "lock",
            "gcode_macros": "custom-script",
            "camera": "camera",
            "led": "light",
        }
        return icons.get(panel, panel)

    def _shortcut_clicked(self, widget, item):
        if self.shortcut["panel"] == "notifications":
            self.update_shortcut_icon(level=0)
        self.menu_item_clicked(widget, item)

    def update_shortcut(self, target):
        self.shortcut["panel"] = target
        self.shortcut["icon"] = self._get_shortcut_icon(target)
        image = self.control["shortcut"].get_image()
        pixbuf = image.get_pixbuf() if image is not None else None
        if pixbuf is None:
            return
        self.control["shortcut"].set_image(
            self._gtk.Image(self.shortcut["icon"], pixbuf.get_width(), pixbuf.get_height())
        )
        self.show_shortcut(target)

    def show_shortcut(self, target=None):
        current_panel = self._screen._cur_panels[-1] if self._screen._cur_panels else None
        onTarget = current_panel == target
        if onTarget and target != 'notifications':
            self.set_control_sensitive(False, control="shortcut")
            return
        if target in ("lock_screen", "notifications"):
            self.set_control_sensitive(True, control="shortcut")
            return
        if (
            self._printer is None
            or not self._screen.state.connected
            or self._screen._cur_panels[-1] == "printer_select"
        ):
            self.set_control_sensitive(False, control="shortcut")
            return
        status = self._printer.get_printer_status_data() or {}
        paths = {
            "gcode_macros": ("printer", "gcode_macros"),
            "camera": ("moonraker", "cameras"),
            "led": ("printer", "leds"),
        }
        available = True
        if target in paths:
            section, key = paths[target]
            count = status.get(section, {}).get(key, {}).get("count", 0)
            available = count > 0

        self.set_control_sensitive(available, control="shortcut")

    def update_shortcut_icon(self, level=None):
        if self.shortcut["panel"] != "notifications":
            return
        if level > 0:
            # Do not downgrade levels unless resetting
            if self.shortcut["icon"] == "notifications_important":
                level = 3
            if self.shortcut["icon"] == "notifications_active":
                level = 2
        if level == 3:
            icon = "notifications_important"
        elif level in (1, 2):
            icon = "notifications_active"
        else:
            icon = "notifications"
        self.shortcut["icon"] = icon
        image = self.control["shortcut"].get_image()
        pixbuf = image.get_pixbuf() if image is not None else None
        if pixbuf is None:
            return
        self.control["shortcut"].set_image(
            self._gtk.Image(icon, pixbuf.get_width(), pixbuf.get_height())
        )
        from ks_includes.lugo_layout import format_button
        format_button(self.control['shortcut'],2)

    def show_printer_select(self, show=True):
        self.control["printer_select"].set_visible(show)
        self.control["printer_select"].set_sensitive(
            "printer_select" not in self._screen._cur_panels
        )

    def _show_address(self):
        import threading
        self.titlelbl.set_label(getattr(self, '_cached_ip', 'IP —'))
        if getattr(self, '_ip_busy', False) or time.monotonic() < getattr(self, '_ip_next', 0):
            return
        self._ip_busy = True

        def display(address):
            self._ip_busy = False
            if self.titlelbl.get_text() == getattr(self, '_cached_ip', 'IP —'):
                self.titlelbl.set_label(address)
            self._cached_ip = address
            self._ip_next = time.monotonic()+5
            return False

        def lookup():
            GLib.idle_add(display, _lugoware_network_address())

        threading.Thread(target=lookup, daemon=True).start()

    def set_title(self, title):
        self.titlebar.get_style_context().remove_class("message_popup_error")
        if (
            self._screen.state.printer_name != "Printer"
            and "printer_select" not in self._screen._cur_panels
        ):
            printer = self._screen.state.printer_name
        else:
            printer = ""
        if not title:
            if hasattr(self,'d3_subheader'):self.d3_subheader.hide()
            # LUGOWARE main IP title
            self._show_address()
            return
        try:
            env = Environment(extensions=["jinja2.ext.i18n"], autoescape=True)
            env.install_gettext_translations(self._config.get_lang())
            j2_temp = env.from_string(title)
            title = j2_temp.render()
        except Exception as e:
            logging.debug(f"Error parsing jinja for title: {title}\n{e}")

        if hasattr(self,'d3_subtitle'):
            self.d3_subtitle.set_text(title)
            self.d3_subheader.show()
            self.d3_subtitle.show()
            self._show_address()
            from ks_includes.design3_print_header import update
            update(self,self.current_panel)
        else:
            self.titlelbl.set_label(f"{printer} {title}")

    def update_time(self):
        # LUGOWARE config version in the former clock position.
        import pathlib
        import re
        path = pathlib.Path.home() / "printer_data/config/printer_base.cfg"
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            if stamp != getattr(self, "_config_version_stamp", None):
                with path.open(encoding="utf-8-sig") as source:
                    header = source.read(8192)
                match = re.search(r"(?mi)^\s*#\s*FLEX4_[^\r\n]*?_(V\d+(?:\.\d+)+)(?=[-\s]|$)", header)
                version = match.group(1).upper() if match else "V—"
                self._config_version_stamp = stamp
                self.control["time"].set_text(version)
        except (OSError, UnicodeError):
            self._config_version_stamp = None
            if self.control["time"].get_text() != "V—":
                self.control["time"].set_text("V—")
        return True

    def get_battery_icon(self, charge: float, plugged: bool):
        if plugged:
            return self.battery_icons["charging"]
        elif charge > 75:
            return self.battery_icons["100"]
        elif charge > 50:
            return self.battery_icons["75"]
        elif charge > 25:
            return self.battery_icons["50"]
        elif charge > 10:
            return self.battery_icons["25"]
        elif charge >= 0:
            return self.battery_icons["0"]
        else:
            return self.battery_icons["unknown"]

    def battery_percentage(self):
        if not psutil_available:
            return False
        battery = psutil.sensors_battery()
        if battery and battery.percent:
            self.labels["battery_icon"].set_from_pixbuf(
                self.get_battery_icon(battery.percent, battery.power_plugged)
            )
            self.labels["battery"].set_text(f"{battery.percent:.0f}%")
            self.control["battery_box"].show()
            return True
        else:
            logging.debug("Battery information not available.")
            self.control["battery_box"].hide()
            return False

    def set_ks_printer_cfg(self, printer):
        ScreenPanel.ks_printer_cfg = self._config.get_printer_config(printer)
        if self.ks_printer_cfg is not None:
            self.titlebar_name_type = self.ks_printer_cfg.get("titlebar_name_type", None)
            titlebar_items = self.ks_printer_cfg.get("titlebar_items", None)
            if titlebar_items is not None:
                self.titlebar_items = [str(i.strip()) for i in titlebar_items.split(",")]
                logging.info(
                    f"Titlebar name type: {self.titlebar_name_type} items: {self.titlebar_items}"
                )
            else:
                self.titlebar_items = []
            hidden_sensors = self.ks_printer_cfg.get("hidden_sensors", None)
            if hidden_sensors is not None:
                ScreenPanel.hidden_sensors = [
                    str(i.strip()).lower() for i in hidden_sensors.split(",")
                ]
                logging.info(f"Hidden sensors: {self.hidden_sensors}")
            else:
                ScreenPanel.hidden_sensors = []
            low_limit = self.ks_printer_cfg.getfloat("spool_low_limit", fallback=None)
            if low_limit is None:
                low_limit = self._config.get_config().getfloat(
                    "spoolman", "spool_low_limit", fallback=20.0
                )
            self.spoolman_low_limit = low_limit
        else:
            self.titlebar_items = []
            ScreenPanel.hidden_sensors = []
            self.spoolman_low_limit = 20

    def show_update_dialog(self):
        if self.update_dialog is not None:
            return
        button = [{"name": _("Finish"), "response": Gtk.ResponseType.OK}]
        self.update_meter = Progress(cache_path=True)
        self.update_dot_step = 0
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       valign=Gtk.Align.CENTER, hexpand=True, vexpand=True)
        body.set_margin_start(24)
        body.set_margin_end(24)
        self.labels["update_progress"] = Gtk.Label(label=self.update_caption('running'),
                                                   wrap=True, justify=Gtk.Justification.CENTER)
        self.labels["update_gauge"] = Gtk.ProgressBar(show_text=True, hexpand=True)
        self.labels["update_gauge"].set_text('0%')
        body.pack_start(self.labels["update_progress"], False, False, 0)
        body.pack_start(self.labels["update_gauge"], False, False, 0)
        notice = Gtk.Label(label=self.update_caption('notice'), wrap=True,
                           justify=Gtk.Justification.CENTER)
        notice.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        notice.set_max_width_chars(36)
        body.pack_start(notice, False, False, 0)
        self.update_log_text = ''
        self.labels['update_details'] = Gtk.Expander(label=self.update_caption('details'))
        self.labels['update_details'].set_expanded(True)
        details_scroll = Gtk.ScrolledWindow()
        details_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        details_scroll.set_size_request(-1, 190)
        self.labels["update_log_scroll"] = details_scroll
        adjustment = details_scroll.get_vadjustment()
        if adjustment is not None:
            adjustment.connect("changed", self.scroll_update_details)
        self.labels['update_log'] = Gtk.TextView(editable=False, cursor_visible=False,
                                                   wrap_mode=Gtk.WrapMode.WORD_CHAR)
        details_scroll.add(self.labels['update_log'])
        self.labels['update_details'].add(details_scroll)
        self.labels['update_details'].connect('notify::expanded', self.refresh_update_details)
        body.pack_start(self.labels['update_details'], False, False, 0)
        dialog = self._gtk.Dialog(_("Updating"), button, body, self.finish_updating)
        finish = dialog.get_widget_for_response(Gtk.ResponseType.OK)
        finish.get_style_context().add_class('lugoware-update-finish')
        css = Gtk.CssProvider()
        css.load_from_data(b"""
        .lugoware-update-finish { background-image:none; background-color:#252525;
          border:0; border-bottom:0; box-shadow:none; border-radius:.25em; }
        .lugoware-update-finish:active { background-color:#424242; }
        progressbar trough { min-height:30px; background-color:#1c1c1c; border-radius:5px; }
        progressbar progress { min-height:30px; background-color:#2f5631; border-radius:5px; }
        """)
        finish.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+50)
        self.labels["update_gauge"].get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+50)
        dialog.connect("delete-event", self.close_update_dialog)
        dialog.set_response_sensitive(Gtk.ResponseType.OK, False)
        dialog.get_widget_for_response(Gtk.ResponseType.OK).hide()
        dialog.close_blocked = True
        self.update_dialog = dialog
        dialog.connect("destroy", self.release_update_dialog)
        dialog.connect("destroy", self.stop_update_animation)
        dialog.connect("destroy", self.stop_update_gauge)
        self.stop_update_animation()
        self.update_animation_timer = GLib.timeout_add(500, self.animate_update_progress)
        self._screen.state.updating = True
        self._screen.base_panel.close_update_timer = GLib.timeout_add_seconds(
            300, self.unblock_update_dialog
        )

    def update_caption(self, state):
        return update_progress_caption(self._config.get_main_config().get('language','en'), state)

    def refresh_update_details(self, widget=None, param=None):
        if self.labels['update_details'].get_expanded():
            self.labels['update_log'].get_buffer().set_text(self.update_log_text)
            self.scroll_update_details()

    def render_update_progress(self, data):
        message=str(data.get('message','')).strip()
        if message:
            # Bounded UI cache; the complete record remains in the existing log.
            self.update_log_text=(self.update_log_text+'\n'+message)[-32768:].lstrip('\n')
            self.refresh_update_details()
        state=self.update_meter.update(data)
        if state != 'running':
            self.labels['update_progress'].set_text(self.update_caption(state))
            self.stop_update_animation()
        self.ease_update_gauge(self.update_meter.percent/100)
        if state=='failed':
            # Keep detailed failure evidence in the existing screen/update logs.
            self.labels['update_progress'].set_tooltip_text(self.update_meter.error)
        if state!='running':
            self.update_dialog.close_blocked=False
        return state!='running'

    def ease_update_gauge(self, target):
        old = getattr(self, 'update_gauge_timer', None)
        if old is not None:
            GLib.source_remove(old)
        start = self.labels['update_gauge'].get_fraction()
        started = time.monotonic()
        def frame():
            if self.update_dialog is None:
                self.update_gauge_timer = None
                return False
            t = min(1., (time.monotonic()-started)/.75)
            value = start+(target-start)*(1.-(1.-t)**3)
            self.labels['update_gauge'].set_fraction(value)
            self.labels['update_gauge'].set_text('%d%%' % round(value*100))
            if t >= 1.:
                self.update_gauge_timer = None
                return False
            return True
        self.update_gauge_timer = GLib.timeout_add(33, frame)

    def stop_update_gauge(self, *args):
        timer = getattr(self, 'update_gauge_timer', None)
        if timer is not None:
            GLib.source_remove(timer)
            self.update_gauge_timer = None

    def release_update_dialog(self, dialog):
        if self.update_dialog is not dialog:
            return
        self.update_dialog = None
        self._screen.state.updating = False
        if self.close_update_timer is not None:
            GLib.source_remove(self.close_update_timer)
            self.close_update_timer = None

    def scroll_update_details(self, adjustment=None):
        if self.labels['update_details'].get_expanded():
            adjustment = self.labels['update_log_scroll'].get_vadjustment()
            if adjustment is not None:
                adjustment.set_value(max(adjustment.get_lower(), adjustment.get_upper() - adjustment.get_page_size()))

    def animate_update_progress(self):
        if self.update_dialog is None or self.update_meter.state != 'running' or not self._screen.state.updating:
            self.update_animation_timer = None
            return False
        dots = (1, 2, 3, 2)[self.update_dot_step % 4]
        self.update_dot_step += 1
        self.labels['update_progress'].set_text(self.update_caption('running').rstrip('.… ') + ' ' + '.' * dots)
        return True

    def stop_update_animation(self, *args):
        timer = getattr(self, 'update_animation_timer', None)
        if timer is not None:
            GLib.source_remove(timer)
            self.update_animation_timer = None

    def finish_updating(self, dialog, response_id):
        if (response_id != Gtk.ResponseType.OK or dialog is not self.update_dialog
                or dialog.close_blocked):
            return
        logging.info("Finishing update")
        if self.close_update_timer is not None:
            GLib.source_remove(self.close_update_timer)
            self.close_update_timer = None
        self._screen.state.updating = False
        self._gtk.remove_dialog(dialog)
        self._screen._menu_go_back(home=True)

    def unblock_update_dialog(self):
        if self.update_dialog is not None:
            self.update_dialog.close_blocked = False
            self.update_dialog.set_response_sensitive(Gtk.ResponseType.OK, True)
            self.update_dialog.get_widget_for_response(Gtk.ResponseType.OK).show()
            if self.update_meter.state == 'running':
                self.stop_update_animation()
                self.labels['update_progress'].set_text(_('Update still unconfirmed. Closing this window does not stop the update.'))
        if self.close_update_timer is not None:
            GLib.source_remove(self.close_update_timer)
            self.close_update_timer = None
        return False

    def close_update_dialog(self, *args):
        if self.update_dialog is None or (args and args[0] is not self.update_dialog):
            return False
        if self.update_dialog.close_blocked:
            return True
        logging.info("Closing update dialog")
        if self.update_dialog in self._screen.dialogs:
            self._screen.dialogs.remove(self.update_dialog)
        self._screen.state.updating = False
        self.release_update_dialog(self.update_dialog)
        self._screen._menu_go_back(home=True)
        return False


def _lugoware_network_address():
    import ipaddress
    import json
    import subprocess
    try:
        # Route lookup sends no network packets, and selects the active interface.
        routes = json.loads(subprocess.check_output(
            ['ip', '-j', 'route', 'get', '1.1.1.1'], timeout=1, text=True))
        address = routes[0].get('prefsrc') or routes[0].get('src')
        if address and not ipaddress.ip_address(address).is_loopback:
            return address
    except Exception:
        pass
    try:
        addresses = subprocess.check_output(['hostname', '-I'], timeout=1, text=True).split()
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if ip.version == 4 and not ip.is_loopback and not ip.is_link_local:
                return address
    except Exception:
        pass
    return 'IP —'

