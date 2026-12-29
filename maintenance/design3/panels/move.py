import logging
import re

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from ks_includes.KlippyGcodes import KlippyGcodes
from ks_includes.screen_panel import ScreenPanel


class Panel(ScreenPanel):
    distances = [".1", ".5", "1", "5", "10", "25", "50", "100"]
    distance = distances[-2]

    def show_position_keypad(self, widget, axis):
        logging.info('Opening position keypad: %s', axis)
        from ks_includes.widgets.keypad import Keypad
        self._position_session = object()
        self.numpad_target = axis
        if not hasattr(self, '_position_keypad'):
            self._position_keypad = Keypad(self._screen, self.submit_position, self.hide_numpad,
                                           entry_max=8, error_msg=_("Invalid position"))
            self._position_title = Gtk.Label(xalign=0)
            self._position_value = Gtk.Label(xalign=0)
            self._position_value.get_style_context().add_class('d3-position-value')
            info=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
            info.get_style_context().add_class('d3-group')
            info.set_size_request(-1,106)
            info.pack_start(self._position_title,False,True,0)
            info.pack_start(self._position_value,False,True,0)
            self._position_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12,valign=Gtk.Align.START)
            self._position_box.get_style_context().add_class('d3-position-keypad')
            self._position_keypad.set_vexpand(False)
            self._position_keypad.entry.set_width_chars(8)
            self._position_keypad.entry.set_hexpand(True)
            self._position_box.pack_start(info,False,True,0)
            self._position_box.pack_start(self._position_keypad,False,True,0)
        self._position_title.set_text(_('Position (mm)')+' · '+axis)
        position=self._printer.get_stat('gcode_move','gcode_position')
        homed=self._printer.get_stat('toolhead','homed_axes') or ''
        value=position['XYZ'.index(axis)] if position and axis.lower() in homed else None
        self._position_value.set_text(f'{axis}  {value:.2f} mm' if value is not None else f'{axis}  — mm')
        self._position_keypad.clear()
        for child in self.content.get_children():self.content.remove(child)
        self.content.add(self._position_box);self.content.show_all()

    def hide_numpad(self, widget=None):
        if self.numpad_target is None:
            return
        self._position_session = None
        self.numpad_target = None
        self._position_keypad.clear()
        self.content.remove(self._position_box)
        self.content.add(self.labels['move_menu'])
        self.content.show_all()

    def back(self):
        if self.numpad_target is None:
            return super().back()
        self.hide_numpad()
        return True

    def deactivate(self):
        # The screen caches this panel, including its visible child.
        self.hide_numpad()

    def submit_position(self, value):
        # Reuse the original homing check, configured speed and absolute-move command.
        from panels.move_advanced import Panel as AdvancedMove
        AdvancedMove.submit_position(self, value)

    def __init__(self, screen, title):
        title = title or _("Move")
        super().__init__(screen, title)
        self.numpad_target = None
        self._position_session = None

        if self.ks_printer_cfg is not None:
            dis = self.ks_printer_cfg.get("move_distances", "")
            if re.match(r"^[0-9,\.\s]+$", dis):
                dis = [str(i.strip()) for i in dis.split(",")]
                if 1 < len(dis) <= 7:
                    self.distances = dis
                    self.distance = self.distances[-2]

        self.settings = {}
        self.menu.append("move_menu")
        self.buttons = {
            "x+": self._gtk.Button("arrow-right", "X+", "color1"),
            "x-": self._gtk.Button("arrow-left", "X-", "color1"),
            "y+": self._gtk.Button("arrow-up", "Y+", "color2"),
            "y-": self._gtk.Button("arrow-down", "Y-", "color2"),
            "z+": self._gtk.Button("z-farther", "Z+", "color3"),
            "z-": self._gtk.Button("z-closer", "Z-", "color3"),
            "home": self._gtk.Button("home", _("Home"), "color4"),
            "motors_off": self._gtk.Button("motor-off", _("Disable Motors"), "color4"),
            "switch_toolhead": self._gtk.Button("toolchanger", "", "color4"),
        }
        self.buttons["x+"].connect("clicked", self.move, "X", "+")
        self.buttons["x-"].connect("clicked", self.move, "X", "-")
        self.buttons["y+"].connect("clicked", self.move, "Y", "+")
        self.buttons["y-"].connect("clicked", self.move, "Y", "-")
        self.buttons["z+"].connect("clicked", self.move, "Z", "+")
        self.buttons["z-"].connect("clicked", self.move, "Z", "-")
        self.buttons["home"].connect("clicked", self.home)
        script = {"script": "M18"}
        self.buttons["motors_off"].connect(
            "clicked",
            self._screen._confirm_send_action,
            _("Are you sure you wish to disable motors?"),
            "printer.gcode.script",
            script,
        )
        self.buttons["switch_toolhead"].connect("clicked", self.switch_toolhead)

        xm = "x-"
        xp = "x+"
        ym = "y-"
        yp = "y+"
        zm = "z-"
        zp = "z+"

        rotation = (
            0 if self.ks_printer_cfg is None else self.ks_printer_cfg.getint("screw_rotation", 0)
        )
        if rotation == 90:
            xm, yp, xp, ym = ym, xm, yp, xp
        elif rotation == 180:
            xm, yp, xp, ym = xp, ym, xm, yp
        elif rotation == 270:
            xm, yp, xp, ym = yp, xp, ym, xm

        if self._config.get_config()["main"].getboolean("invert_z", False):
            zm, zp = zp, zm

        scale = self._gtk.img_scale * self._gtk.button_image_scale
        self.buttons[xm].set_image(self._gtk.Image("arrow-left", scale, scale))
        self.buttons[yp].set_image(self._gtk.Image("arrow-up", scale, scale))
        self.buttons[xp].set_image(self._gtk.Image("arrow-right", scale, scale))
        self.buttons[ym].set_image(self._gtk.Image("arrow-down", scale, scale))

        grid = Gtk.Grid(row_homogeneous=True, column_homogeneous=True)
        if self._screen.vertical_mode:
            grid.attach(self.buttons[xm], 0, 1, 1, 1)
            grid.attach(self.buttons[xp], 2, 1, 1, 1)
            grid.attach(self.buttons[ym], 1, 1, 1, 1)
            grid.attach(self.buttons[yp], 1, 0, 1, 1)
            grid.attach(self.buttons[zm], 0, 2, 1, 1)
            grid.attach(self.buttons[zp], 2, 2, 1, 1)
        else:
            grid.attach(self.buttons[xm], 0, 1, 1, 1)
            grid.attach(self.buttons[xp], 2, 1, 1, 1)
            grid.attach(self.buttons[ym], 1, 1, 1, 1)
            grid.attach(self.buttons[yp], 1, 0, 1, 1)
            grid.attach(self.buttons[zm], 3, 1, 1, 1)
            grid.attach(self.buttons[zp], 3, 0, 1, 1)

        grid.attach(self.buttons["home"], 0, 0, 1, 1)

        has_dual_carriage = "dual_carriage" in self._printer.get_config_section_list()
        has_t1 = "T1" in self._printer.available_commands
        extra_button = self.buttons["motors_off"]
        if has_dual_carriage and has_t1:
            extra_button = self.buttons["switch_toolhead"]
            self.set_toolhead_label()
        grid.attach(extra_button, 2, 0, 1, 1)

        distgrid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, column_spacing=5, row_spacing=5)
        for j, i in enumerate(self.distances):
            self.labels[i] = self._gtk.Button(label=i)
            self.labels[i].set_direction(Gtk.TextDirection.LTR)
            self.labels[i].connect("clicked", self.change_distance, i)
            ctx = self.labels[i].get_style_context()
            ctx.add_class("horizontal_togglebuttons")
            if i == self.distance:
                ctx.add_class("horizontal_togglebuttons_active")
            distgrid.attach(self.labels[i], j % 4, j // 4, 1, 1)

        for p in ("pos_x", "pos_y", "pos_z"):
            self.labels[p] = self._gtk.Button(label=p[-1].upper()+': ?')
            self.labels[p].set_hexpand(False)
            self.labels[p].set_vexpand(True)
            self.labels[p].connect("clicked", self.show_position_keypad, p[-1].upper())
            self.labels[p].get_style_context().add_class("no-margin")
        self.labels["move_dist"] = Gtk.Label(label=_("Move Distance (mm)"))

        bottomgrid = Gtk.Grid(column_homogeneous=True)
        bottomgrid.set_row_spacing(0)
        bottomgrid.get_style_context().add_class("no-margin")
        bottomgrid.get_style_context().add_class("no-padding")
        bottomgrid.attach(self.labels["pos_x"], 0, 0, 1, 1)
        bottomgrid.attach(self.labels["pos_y"], 1, 0, 1, 1)
        bottomgrid.attach(self.labels["pos_z"], 2, 0, 1, 1)
        bottomgrid.attach(self.labels["move_dist"], 0, 1, 3, 1)

        self.labels["move_menu"] = Gtk.Grid(row_homogeneous=True, column_homogeneous=True)
        self.labels["move_menu"].attach(grid, 0, 0, 1, 3)
        self.labels["move_menu"].attach(bottomgrid, 0, 3, 1, 1)
        self.labels["move_menu"].attach(distgrid, 0, 4, 1, 1)

        self.content.add(self.labels["move_menu"])

        printer_cfg = self._printer.get_config_section("printer")
        # The max_velocity parameter is not optional in klipper config.
        # The minimum is 1, but least 2 values are needed to create a scale
        max_velocity = max(int(float(printer_cfg["max_velocity"])), 2)
        if "max_z_velocity" in printer_cfg:
            self.max_z_velocity = max(int(float(printer_cfg["max_z_velocity"])), 2)
        else:
            self.max_z_velocity = max_velocity

        configurable_options = [
            {
                "invert_x": {
                    "section": "main",
                    "name": _("Invert X"),
                    "type": "binary",
                    "tooltip": _("This will affect screw positions and mesh graph"),
                    "value": "False",
                    "callback": self.reinit_panels,
                }
            },
            {
                "invert_y": {
                    "section": "main",
                    "name": _("Invert Y"),
                    "type": "binary",
                    "tooltip": _("This will affect screw positions and mesh graph"),
                    "value": "False",
                    "callback": self.reinit_panels,
                }
            },
            {
                "invert_z": {
                    "section": "main",
                    "name": _("Invert Z"),
                    "tooltip": _(
                        "Swaps buttons if they are on top of each other, affects other panels"
                    ),
                    "type": "binary",
                    "value": "False",
                    "callback": self.reinit_move,
                }
            },
            {
                "move_speed_xy": {
                    "section": "main",
                    "name": _("XY Speed (mm/s)"),
                    "type": "scale",
                    "tooltip": _("Only for the move panel"),
                    "value": "50",
                    "range": [1, max_velocity],
                    "step": 1,
                }
            },
            {
                "move_speed_z": {
                    "section": "main",
                    "name": _("Z Speed (mm/s)"),
                    "type": "scale",
                    "tooltip": _("Only for the move panel"),
                    "value": "10",
                    "range": [1, self.max_z_velocity],
                    "step": 1,
                }
            },
        ]

        self.labels["options_menu"] = self._gtk.ScrolledWindow()
        self.labels["options"] = Gtk.Grid()
        self.labels["options_menu"].add(self.labels["options"])
        self.options = {}
        for option in configurable_options:
            name = list(option)[0]
            self.options.update(self.add_option("options", self.settings, name, option[name]))

    def reinit_panels(self, value):
        self._screen.panels_reinit.append("bed_level")
        self._screen.panels_reinit.append("bed_mesh")

    def reinit_move(self, widget):
        self._screen.panels_reinit.append("move")
        self._screen.panels_reinit.append("zcalibrate")
        self.menu.clear()

    def set_toolhead_label(self):
        if "switch_toolhead" not in self.buttons:
            return
        current = self._printer.get_stat("toolhead", "extruder")
        if current and current.startswith("extruder"):
            t_num = current[8:] or "0"
            self.buttons["switch_toolhead"].set_label(f"T{t_num}")

    def process_update(self, action, data):
        if action != "notify_status_update":
            return
        if (
            "toolhead" in data
            and "extruder" in data["toolhead"]
            and "switch_toolhead" in self.buttons
        ):
            self.set_toolhead_label()
        if "toolhead" in data and "max_velocity" in data["toolhead"]:
            max_vel = max(int(float(data["toolhead"]["max_velocity"])), 2)
            adj = self.options["move_speed_xy"].get_adjustment()
            adj.set_upper(max_vel)
        if "gcode_move" in data or "toolhead" in data and "homed_axes" in data["toolhead"]:
            homed_axes = self._printer.get_stat("toolhead", "homed_axes")
            for i, axis in enumerate(("x", "y", "z")):
                if axis not in homed_axes:
                    self.labels[f"pos_{axis}"].set_label(f"{axis.upper()}: ?")
                elif "gcode_move" in data and "gcode_position" in data["gcode_move"]:
                    self.labels[f"pos_{axis}"].set_label(
                        f"{axis.upper()}: {data['gcode_move']['gcode_position'][i]:.2f}"
                    )

    def change_distance(self, widget, distance):
        logging.info(f"### Distance {distance}")
        self.labels[f"{self.distance}"].get_style_context().remove_class(
            "horizontal_togglebuttons_active"
        )
        self.labels[f"{distance}"].get_style_context().add_class("horizontal_togglebuttons_active")
        self.distance = distance

    def move(self, widget, axis, direction):
        from ks_includes.lugo_layout import identified_motion
        distance = self.distance
        identified_motion(self._screen, widget, lambda: self.distance == distance and
                          self._move_checked(widget, axis, direction))

    def _move_checked(self, widget, axis, direction):
        axis = axis.lower()
        if self._config.get_config()["main"].getboolean(f"invert_{axis}", False) and axis != "z":
            direction = "-" if direction == "+" else "+"

        dist = f"{direction}{self.distance}"
        config_key = "move_speed_z" if axis == "z" else "move_speed_xy"
        speed = (
            None if self.ks_printer_cfg is None else self.ks_printer_cfg.getint(config_key, None)
        )
        if speed is None:
            speed = self._config.get_config()["main"].getint(config_key, self.max_z_velocity)
        speed = 60 * max(1, speed)
        script = f"{KlippyGcodes.MOVE_RELATIVE}\nG0 {axis}{dist} F{speed}"
        self._screen._send_action(widget, "printer.gcode.script", {"script": script})
        if self._printer.get_stat("gcode_move", "absolute_coordinates"):
            self._screen._ws.api.gcode_script("G90")

    def home(self, widget):
        if "delta" in self._printer.get_config_section("printer")["kinematics"]:
            from ks_includes.lugo_layout import identified_motion
            identified_motion(self._screen, widget, lambda: self._screen._send_action(
                widget, "printer.gcode.script", {"script": "G28"}))
            return
        name = "homing"
        disname = self._screen._config.get_menu_name("move", name)
        menuitems = self._screen._config.get_menu_items("move", name)
        self._screen.show_panel("menu", disname, items=menuitems)

    def switch_toolhead(self, widget):
        current = self._printer.get_stat("toolhead", "extruder")
        is_t1 = current and current.startswith("extruder1")
        script = {"script": "T0" if is_t1 else "T1"}
        self._screen._send_action(widget, "printer.gcode.script", script)
