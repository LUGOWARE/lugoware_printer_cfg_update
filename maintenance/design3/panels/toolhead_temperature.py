"""Dedicated auxiliary hotend page, independent of live heater enumeration."""
from math import isfinite

from gi.repository import Gtk
from ks_includes.screen_panel import ScreenPanel
from ks_includes.widgets.heatergraph import HeaterGraph
from ks_includes.widgets.keypad import Keypad
from panels.heater_temperature import Panel as SingleHeater


DEVICE = "heater_generic Toolhead"
SENSOR = "filament_switch_sensor toolhead_sensor"


class ToolheadHistory:
    """Keep graph axes visible before the first sample. Never invent a reading."""
    tempstore = True

    def __init__(self, printer):
        self.printer = printer
        self.config = printer.config
        self.get_config_section = printer.get_config_section

    def get_tempstore_size(self):
        return self.printer.get_tempstore_size() or 1800

    def get_temp_store(self, device, field, count):
        if field not in ("temperatures", "targets") or not self.printer.tempstore:
            return None
        if DEVICE not in self.printer.tempstore:
            return None
        samples = self.printer.get_temp_store(DEVICE, field, count)
        if samples:
            clean = [v if type(v) in (float, int) and isfinite(v) else None for v in samples]
            if any(v is not None for v in clean):
                return clean
        return None


class Panel(ScreenPanel):
    def __init__(self, screen, title=None, **kwargs):
        super().__init__(screen, _("Hotend temperature"))
        self.only_device = self.active_heater = DEVICE
        self.numpad_visible = True
        self._available = False
        self.content.get_style_context().add_class("design3-heater_temperature")
        self.devices = {DEVICE: {"temp": self._gtk.Button(label="", lines=1)}}
        graph = HeaterGraph(screen, ToolheadHistory(self._printer), self._gtk.font_size)
        self._gtk.reset_temp_color()
        color = self._gtk.get_temp_color("sensor")
        graph.add_object(DEVICE, "temperatures", color)
        graph.add_object(DEVICE, "targets", color, False, True)
        self.labels["da"] = graph
        self.labels["keypad"] = Keypad(screen, self.change_target_temp, self.hide_numpad,
                                      error_msg=_("Invalid temperature"))
        SingleHeater.arrange_design3(self)
        self._refresh()

    def hide_numpad(self, widget=None):
        self.labels["keypad"].clear()

    def activate(self):
        self.hide_numpad()
        self._refresh()

    def process_update(self, action, data):
        if action == "notify_status_update":
            self._refresh()

    def _refresh(self):
        data = self._printer.get_stat(DEVICE) or {}
        sensor = self._printer.get_stat(SENSOR) or {}
        mounted = sensor.get("filament_detected") is True and sensor.get("state") == "connected"
        values = (data.get("temperature"), data.get("target"))
        valid = all(type(v) in (int, float) and isfinite(v) for v in values)
        available = mounted and valid and bool((self._printer.get_config_section(DEVICE) or {}).get("max_temp"))
        if self._available != available:
            self.hide_numpad()
        self._available = available
        text = "— / — °C"
        if not mounted:
            text = _("Not mounted") + " / 0°C"
        elif valid:
            text = f"{values[0]:.0f}°C / {values[1]:.0f}°C"
        self.devices[DEVICE]["temp"].set_label(text)
        keypad = self.labels["keypad"]
        keypad.set_sensitive(available)
        keypad.entry.set_sensitive(available)
        self.labels["da"].queue_draw()

    _target_available = SingleHeater._target_available
    verify_max_temp = SingleHeater.verify_max_temp

    def change_target_temp(self, temp):
        was_available = self._available
        self._refresh()
        if was_available and self._available and self.active_heater == DEVICE:
            SingleHeater.change_target_temp(self, temp)
