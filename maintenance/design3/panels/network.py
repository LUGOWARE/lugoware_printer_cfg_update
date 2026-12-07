import logging
import os

import gi

gi.require_version("Gtk", "3.0")
from datetime import datetime

from gi.repository import GLib, Gtk, Pango
from sdbus_block.networkmanager import enums

from ks_includes.screen_panel import ScreenPanel
from ks_includes.sdbus_nm import SdbusNm


class Panel(ScreenPanel):
    _lugo_provider = None
    def __init__(self, screen, title):
        title = title or _("Network")
        super().__init__(screen, title)
        self.content.get_style_context().add_class("lugo-theme")
        if Panel._lugo_provider is None:
            provider = Gtk.CssProvider()
            provider.load_from_data(b'\n            .lugo-theme button {\n                background-image: none; background-color: #252525;\n                 \n                box-shadow: none; text-shadow: none;\n              border-radius: .25em;  border: 1px solid #252525; }\n            .lugo-theme button:active, .lugo-theme button:checked,\n            .lugo-theme button.button_active {\n                background-color: #424242; \n              border-radius: .25em;  border-color: #424242; }\n            .lugo-theme button:disabled { background-color: #252525;    border-radius: .25em;  border-color: #252525; }\n            .lugo-theme .frame-item, .lugo-theme .tz-current {\n                background-color: #252525; \n                \n             border: 0; border-radius: .25em; }\n            .lugo-theme .timezone-panel button.tz-apply {     border-radius: .25em;  border: 1px solid #252525; }\n            .lugo-theme entry {\n                background-image: none; background-color: #121212;\n                border: 1px solid #252525; border-radius: 7px; color: #e2e2e2;\n            }\n            .lugo-theme entry:focus { border-color: #424242; }\n            .lugo-theme textview, .lugo-theme textview text { background-color: #121212; }\n            .lugo-theme switch { background-image: none; background-color: #1c1c1c; border: 1px solid #282828; border-radius: 20px; }\n            .lugo-theme switch:checked { background-color: #2f5631; }\n            .lugo-theme switch slider { background-image: none; background-color: #e2e2e2; border-radius: 20px; }\n\n.lugo-theme button, .lugo-theme button:active, .lugo-theme button:disabled,\n.lugo-theme button.button_active, .lugo-theme button.lugo-diameter,\n.lugo-theme button.lugo-selected, .lugo-theme button.lugo-diameter.lugo-selected { border: 0; }\n.lugo-theme .frame-item button, .lugo-theme .tz-current button { border: 1px solid #252525; }\n\n.fan_controls button,\n.fine-card button,\n.lugo-temperature-control button,\n.lugo-diagnostics .diagnostic-card button,\n.lugo-theme .frame-item button,\n.lugo-theme .tz-current button,\n.lugo-settings .frame-item button { background-color: #1f1f1f; }\n.fan_controls button:active,\n.fan_controls button:checked,\n.fan_controls button.selected,\n.fan_controls button.lugo-selected,\n.fan_controls button.button_active,\n.fan_controls button.lugo-tapped,\n.fine-card button:active,\n.fine-card button:checked,\n.fine-card button.selected,\n.fine-card button.lugo-selected,\n.fine-card button.button_active,\n.fine-card button.lugo-tapped,\n.lugo-temperature-control button:active,\n.lugo-temperature-control button:checked,\n.lugo-temperature-control button.selected,\n.lugo-temperature-control button.lugo-selected,\n.lugo-temperature-control button.button_active,\n.lugo-temperature-control button.lugo-tapped,\n.lugo-diagnostics .diagnostic-card button:active,\n.lugo-diagnostics .diagnostic-card button:checked,\n.lugo-diagnostics .diagnostic-card button.selected,\n.lugo-diagnostics .diagnostic-card button.lugo-selected,\n.lugo-diagnostics .diagnostic-card button.button_active,\n.lugo-diagnostics .diagnostic-card button.lugo-tapped,\n.lugo-theme .frame-item button:active,\n.lugo-theme .frame-item button:checked,\n.lugo-theme .frame-item button.selected,\n.lugo-theme .frame-item button.lugo-selected,\n.lugo-theme .frame-item button.button_active,\n.lugo-theme .frame-item button.lugo-tapped,\n.lugo-theme .tz-current button:active,\n.lugo-theme .tz-current button:checked,\n.lugo-theme .tz-current button.selected,\n.lugo-theme .tz-current button.lugo-selected,\n.lugo-theme .tz-current button.button_active,\n.lugo-theme .tz-current button.lugo-tapped,\n.lugo-settings .frame-item button:active,\n.lugo-settings .frame-item button:checked,\n.lugo-settings .frame-item button.selected,\n.lugo-settings .frame-item button.lugo-selected,\n.lugo-settings .frame-item button.button_active,\n.lugo-settings .frame-item button.lugo-tapped,\n.lugo-extrusion button.lugo-inner-control:active,\n.lugo-extrusion button.lugo-inner-control:checked,\n.lugo-extrusion button.lugo-inner-control.selected,\n.lugo-extrusion button.lugo-inner-control.lugo-selected,\n.lugo-extrusion button.lugo-inner-control.button_active,\n.lugo-extrusion button.lugo-inner-control.lugo-tapped { background-color: #424242; }\n')
            Gtk.StyleContext.add_provider_for_screen(self.content.get_screen(), provider,
                                                     Gtk.STYLE_PROVIDER_PRIORITY_USER + 3)
            Panel._lugo_provider = provider

        self.last_drop_time = datetime.now()
        self.show_add = False
        try:
            self.sdbus_nm = SdbusNm(self.popup_callback)
        except Exception as e:
            logging.exception("Failed to initialize")
            self.sdbus_nm = None
            self.error_box = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True
            )
            message = (
                _("Failed to initialize")
                + "\n"
                + "This panel needs NetworkManager installed into the system\n"
                + "And the appropriate permissions, without them it will not function.\n"
                + f"\n{e}\n"
            )
            self.error_box.add(
                Gtk.Label(
                    label=message,
                    wrap=True,
                    wrap_mode=Pango.WrapMode.WORD_CHAR,
                )
            )
            self.error_box.set_valign(Gtk.Align.CENTER)
            self.content.add(self.error_box)
            self._screen.panels_reinit.append(self._screen._cur_panels[-1])
            return
        self.update_timeout = None
        self.network_list = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True
        )
        self.network_rows = {}
        self.networks = {}
        self.wifi_signal_icons = {
            "excellent": self._gtk.PixbufFromIcon("wifi_excellent"),
            "good": self._gtk.PixbufFromIcon("wifi_good"),
            "fair": self._gtk.PixbufFromIcon("wifi_fair"),
            "weak": self._gtk.PixbufFromIcon("wifi_weak"),
        }

        self.network_interfaces = self.sdbus_nm.get_interfaces()
        logging.info(f"Network interfaces: {self.network_interfaces}")

        self.network_devices = self.sdbus_nm.get_all_network_devices()
        logging.info(f"Network devices: {self.network_devices}")

        self.interface = self.sdbus_nm.get_primary_interface()
        logging.info(f"Primary interface: {self.interface}")

        iface_label = Gtk.Label(_("Interface") + ": ")
        if len(self.network_devices) <= 1:
            self.labels["interface"] = Gtk.Label(hexpand=True, halign=Gtk.Align.START)
            if self.interface is not None:
                self.labels["interface"].set_text(f"{self.interface}")
        else:
            from ks_includes.lugo_interface_selector import InterfaceSelector
            self.labels["interface"] = InterfaceSelector()
            for dev in self.network_devices:
                self.labels["interface"].append(dev["interface"], dev["interface"])
            if self.interface is not None:
                self.labels["interface"].set_active_id(self.interface)
            self.labels["interface"].connect("changed", self.iface_changed)

        self.labels["ip"] = Gtk.Label(hexpand=True)
        if self.interface is not None:
            self.update_ip_label(self.interface)

        self.reload_button = self._gtk.Button("refresh", None, "color1", self.bts)
        self.reload_button.set_no_show_all(True)
        self.reload_button.hide()
        self.reload_button.connect("clicked", self.reload_networks)
        self.reload_button.set_hexpand(False)

        self.wifi_toggle_switch = Gtk.Switch(
            width_request=round(self._gtk.font_size * 2),
            height_request=round(self._gtk.font_size),
            active=self.sdbus_nm.is_wifi_enabled(),
        )
        self.wifi_toggle_switch.set_no_show_all(True)
        self.wifi_toggle_switch.connect("notify::active", self.toggle_wifi)
        self.wifi_toggle_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.wifi_toggle_box.add(self.wifi_toggle_switch)

        sbox = Gtk.Box(hexpand=True, vexpand=False)
        if not self._screen.vertical_mode:
            sbox.add(iface_label)
        sbox.add(self.labels["interface"])
        sbox.add(self.labels["ip"])
        sbox.add(self.reload_button)
        # Wi-Fi state remains managed by NetworkManager; omit redundant toggle.
        self.wifi_toggle_box.set_no_show_all(True)

        self.scroll = self._gtk.ScrolledWindow()
        self.labels["main_box"] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)

        has_selector = len(self.network_devices) > 1
        primary_is_wifi = self.interface and any(
            d["interface"] == self.interface and d["type"] == enums.DeviceType.WIFI
            for d in self.network_devices
        )

        self.labels["networkinfo"] = Gtk.Label()

        self.labels["main_box"].pack_start(sbox, False, False, 5)

        # Keep auxiliary network information out of the access-point list.
        details_button = self._gtk.Button("info", None)
        details_button.set_size_request(44, 42)
        details_button.set_hexpand(False)
        details_button.set_image(self._gtk.Image("info", 22, 22))
        sbox.pack_start(details_button, False, False, 0)
        details = Gtk.Popover(relative_to=details_button)
        details.get_style_context().add_class('lugo-theme')
        details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        details_box.set_size_request(320, -1)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(details_box, 'set_margin_' + side)(12)
        details.add(details_box)
        details_button.connect('clicked', lambda _button: (details.show_all(), details.popup()))
        self._network_details = details
        # LOOM network identity information.
        import json
        from pathlib import Path

        notice_language = self._config.get_main_config().get("language", "en")
        notice_texts = {
            "ko": ("유선 MAC 주소", "Wi-Fi MAC 주소", "LOOM 서버 주소가 변경되었습니다", "LOOM Link 업데이트가 필요합니다"),
            "en": ("Ethernet MAC", "Wi-Fi MAC", "LOOM server address changed", "LOOM Link update required"),
            "jp": ("有線 MAC アドレス", "Wi-Fi MAC アドレス", "LOOM サーバーアドレスが変更されました", "LOOM Link の更新が必要です"),
            "zh_CN": ("有线 MAC 地址", "Wi-Fi MAC 地址", "LOOM 服务器地址已更改", "需要更新 LOOM Link"),
            "es": ("MAC Ethernet", "MAC Wi-Fi", "La dirección del servidor LOOM ha cambiado", "Se requiere actualizar LOOM Link"),
        }
        ethernet_text, wifi_text, changed_text, update_text = notice_texts.get(notice_language, notice_texts["en"])
        names = {"ethernet": [], "wifi": []}
        for device in self.network_devices:
            if device["type"] == enums.DeviceType.ETHERNET:
                names["ethernet"].append(device["interface"])
            elif device["type"] == enums.DeviceType.WIFI:
                names["wifi"].append(device["interface"])
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for kind, title in (("ethernet", ethernet_text), ("wifi", wifi_text)):
            for name in names[kind] or [None]:
                address = "—"
                if name is not None:
                    try:
                        address = (Path("/sys/class/net") / name / "address").read_text().strip()
                    except OSError:
                        pass
                info.pack_start(Gtk.Label(label=f"{title}  {address}", xalign=0), False, False, 0)
        try:
            notice = json.loads((Path.home() / ".loom-link" / "notice.json").read_text(encoding="utf-8"))
            if notice.get("state") == "server_changed" and isinstance(notice.get("server"), str):
                message = notice["server"]
            elif notice.get("state") == "upgrade_required":
                message = update_text
            else:
                message = ""
            if message:
                label = Gtk.Label(label=message, xalign=0)
                label.set_line_wrap(True)
                label.set_max_width_chars(34)
                label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                info.pack_start(label, False, False, 0)
        except (OSError, ValueError, AttributeError):
            pass
        details_box.pack_start(info, False, False, 0)

        # LOOM remote Mainsail control.
        import subprocess

        loom_cli = Path.home() / ".local/share/lugoware/loom-link/loom-link"
        if not loom_cli.is_file():
            loom_cli = Path("/usr/local/bin/loom-link")
        if loom_cli.is_file():
            local_text = {
                "ko": ("원격 Mainsail", "켜기", "끄기", "연결됨", "연결 중", "꺼짐", "서버 미제공", "오류"),
                "zh_CN": ("远程 Mainsail", "开启", "关闭", "已连接", "连接中", "已关闭", "服务器未提供", "错误"),
                "jp": ("リモート Mainsail", "オン", "オフ", "接続済み", "接続中", "オフ", "未提供", "エラー"),
                "es": ("Mainsail remoto", "Activar", "Desactivar", "Conectado", "Conectando", "Desactivado", "No disponible", "Error"),
                "en": ("Remote Mainsail", "On", "Off", "Connected", "Connecting", "Disabled", "Not offered", "Error"),
            }
            lang = self._config.get_main_config().get("language", "en")
            title, on_text, off_text, connected, connecting, disabled, missing, fault = local_text.get(lang, local_text["en"])
            labels = {"connected": connected, "connecting": connecting, "off": disabled,
                      "not_offered": missing, "error": fault}
            loom_home = Path.home() / ".loom-link"
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            status = Gtk.Label(xalign=0)
            status.set_line_wrap(True)
            toggle = Gtk.Button()
            row.pack_start(status, True, True, 0)
            row.pack_start(toggle, False, False, 0)

            def tunnel_on():
                try:
                    return json.loads((loom_home / "tunnel-pref.json").read_text())["tunnel"] is True
                except FileNotFoundError:
                    return True
                except (OSError, ValueError, KeyError, TypeError):
                    return False

            def refresh_tunnel():
                if not row.get_mapped():
                    return False
                is_on = tunnel_on()
                state = "not_offered" if is_on else "off"
                saved = loom_home / "tunnel-state.json"
                try:
                    import time
                    if is_on and time.time() - saved.stat().st_mtime < 6:
                        state = json.loads(saved.read_text()).get("state", state)
                except (OSError, ValueError, AttributeError):
                    pass
                status.set_text(f"{title} · {labels.get(state, fault)}")
                toggle.set_label(off_text if is_on else on_text)
                return True

            def toggle_tunnel(_widget):
                action = "off" if tunnel_on() else "on"
                try:
                    subprocess.Popen([str(loom_cli), "tunnel", action], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                except OSError:
                    status.set_text(f"{title} · {fault}")

            def watch_tunnel(_widget):
                if refresh_tunnel():
                    GLib.timeout_add_seconds(1, refresh_tunnel)

            toggle.connect("clicked", toggle_tunnel)
            row.connect("map", watch_tunnel)
            details_box.pack_start(row, False, False, 0)

        if self.sdbus_nm.wifi and primary_is_wifi:
            GLib.idle_add(self.load_networks)
            self.scroll.add(self.network_list)
            self.wifi_toggle_switch.set_sensitive(True)
            self.wifi_toggle_switch.show()
            self.wifi_toggle_box.show()
            self.reload_button.show()
            self.sdbus_nm.set_connection_monitoring(True)
            self.conn_status = GLib.timeout_add_seconds(1, self.sdbus_nm.monitor_connection_status)
        elif has_selector or len(self.network_devices) > 0:
            self.scroll.add(self.labels["networkinfo"])
            self.update_wired_network_info()
        else:
            self._screen.show_popup_message(_("No network devices have been found"), level=2)
            self.scroll.add(self.labels["networkinfo"])
            self.labels["networkinfo"].set_markup(_("No network devices available"))
            self.labels["networkinfo"].show_all()

        self.labels["main_box"].pack_start(self.scroll, True, True, 0)
        self.content.add(self.labels["main_box"])

    def popup_callback(self, msg, level=3):
        self._screen.show_popup_message(msg, level)

    def load_networks(self):
        self._connected_snapshot = self.sdbus_nm.get_connected_bssid()
        for net in self.sdbus_nm.get_networks():
            if "BSSID" not in net:
                continue
            self.add_network(net["BSSID"], net)
        GLib.timeout_add_seconds(10, self._gtk.Button_busy, self.reload_button, False)
        self.content.show_all()
        return False

    def add_network(self, bssid, net=None):
        if bssid in self.network_rows:
            return

        if net is None:
            net = next((item for item in self.sdbus_nm.get_networks() if bssid == item["BSSID"]), None)
        if net is None:
            return
        ssid = net["SSID"]

        connect = self._gtk.Button("load", None, "color3", self.bts)
        connect.connect("clicked", self.connect_network, ssid)
        connect.set_hexpand(False)
        connect.set_halign(Gtk.Align.END)

        delete = self._gtk.Button("delete", None, "color3", self.bts)
        delete.connect("clicked", self.remove_confirm_dialog, ssid, bssid)
        delete.set_hexpand(False)
        delete.set_halign(Gtk.Align.END)

        buttons = Gtk.Box(spacing=5)

        name = Gtk.Label(
            hexpand=True, halign=Gtk.Align.START, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR
        )
        name.get_style_context().add_class('d3-network-name')
        name.set_width_chars(1);name.set_max_width_chars(24)
        name.set_ellipsize(Pango.EllipsizeMode.END);name.set_lines(2)
        if bssid == getattr(self, "_connected_snapshot", None):
            ssid += " (" + _("Connected") + ")"
            name.set_markup(f"<b>{ssid}</b>")
        else:
            name.set_markup(f"<b>{ssid}</b>")
        if net["known"]:
            buttons.add(delete)
        buttons.add(connect)

        info = Gtk.Label(halign=Gtk.Align.START)
        info.get_style_context().add_class('d3-network-info')
        for control in (connect,delete):
            control.set_size_request(48,50)
            control.set_image(self._gtk.Image('arrow-right' if control is connect else 'delete',22,22))
        labels = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            vexpand=True,
            halign=Gtk.Align.START,
            valign=Gtk.Align.CENTER,
        )
        labels.add(name)
        labels.add(info)
        icon = self._gtk.Image()

        self.network_rows[bssid] = Gtk.Box(spacing=5, hexpand=True, vexpand=False)
        self.network_rows[bssid].get_style_context().add_class("frame-item")
        self.network_rows[bssid].set_margin_bottom(8)
        self.network_rows[bssid].set_size_request(-1,104)
        self.network_rows[bssid].add(icon)
        self.network_rows[bssid].add(labels)
        self.network_rows[bssid].add(buttons)

        icon.set_from_pixbuf(self.get_signal_strength_icon(net["signal_level"]))
        chan = _("Channel") + f" {net['channel']}"
        info.set_markup(
            "<small>"
            f"{net['frequency']} Ghz  {chan}  {net['signal_level']} %\n"
            f"{net['security']}\n"
            f"{net['BSSID']}"
            "</small>"
        )

        self.networks[bssid] = {
            "connect": connect,
            "delete": delete,
            "icon": icon,
            "info": info,
            "name": name,
            "row": self.network_rows[bssid],
        }

        self.network_list.add(self.network_rows[bssid])

    def update_ip_label(self, iface):
        if self._screen.vertical_mode:
            self.labels["ip"].set_text(f"{self.sdbus_nm.get_ip_for_interface(iface)}")
        else:
            self.labels["ip"].set_text(f"IP: {self.sdbus_nm.get_ip_for_interface(iface)}")

    def iface_changed(self, combo):
        selected_iface = combo.get_active_id()
        logging.info(f"Selected interface: {selected_iface}")
        old_iface = self.interface
        self.interface = selected_iface
        accepted = self.sdbus_nm.set_selected_interface(selected_iface)
        if not accepted:
            combo.set_active_id(old_iface)
            self.interface = old_iface
            return
        self.update_ip_label(selected_iface)
        selected_dev = next(
            (d for d in self.network_devices if d["interface"] == selected_iface), None
        )
        is_wifi = selected_dev and selected_dev["type"] == enums.DeviceType.WIFI
        if is_wifi:
            self.wifi_toggle_switch.set_sensitive(True)
            self.wifi_toggle_switch.show()
            self.wifi_toggle_box.show()
            self.reload_button.show()
            self.sdbus_nm.set_connection_monitoring(True)
            self.conn_status = GLib.timeout_add_seconds(1, self.sdbus_nm.monitor_connection_status)
            for child in self.scroll.get_children():
                self.scroll.remove(child)
            self.scroll.add(self.network_list)
            self.network_list.show_all()
            self.sdbus_nm.rescan()
            GLib.idle_add(self.load_networks)
        else:
            self.wifi_toggle_switch.set_sensitive(False)
            self.wifi_toggle_box.hide()
            self.reload_button.hide()
            self.sdbus_nm.set_connection_monitoring(False)
            for child in self.scroll.get_children():
                self.scroll.remove(child)
            for child in self.network_list.get_children():
                self.network_list.remove(child)
            self.network_rows.clear()
            self.networks.clear()
            self.scroll.add(self.labels["networkinfo"])
            self.update_wired_network_info()

    def remove_confirm_dialog(self, widget, ssid, bssid):
        label = Gtk.Label(wrap=True, vexpand=True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_markup(_("Do you want to forget or disconnect %s?") % ssid)
        buttons = [
            {"name": _("Forget"), "response": Gtk.ResponseType.OK, "style": "dialog-warning"},
            {"name": _("Cancel"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-error"},
        ]
        if bssid == self.sdbus_nm.get_connected_bssid():
            buttons.insert(
                0,
                {
                    "name": _("Disconnect"),
                    "response": Gtk.ResponseType.APPLY,
                    "style": "dialog-info",
                },
            )
        self._gtk.Dialog(_("Remove network"), buttons, label, self.confirm_removal, ssid)

    def confirm_removal(self, dialog, response_id, ssid):
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.CANCEL:
            return
        bssid = self.sdbus_nm.get_bssid_from_ssid(ssid)
        if bssid is not None:
            self.remove_network_from_list(bssid)
        if response_id == Gtk.ResponseType.OK:
            logging.info(f"Deleting {ssid}")
            self.sdbus_nm.delete_network(ssid)
        if response_id == Gtk.ResponseType.APPLY:
            logging.info(f"Disconnecting {ssid}")
            self.sdbus_nm.disconnect_network()

    def add_new_network(self, widget, ssid):
        self._screen.remove_keyboard()
        psk = self.labels["network_psk"].get_text()
        identity = self.labels["network_identity"].get_text()
        eap_method = self.get_dropdown_value(self.labels["network_eap_method"])
        phase2 = self.get_dropdown_value(self.labels["network_phase2"])
        logging.debug(f"{phase2=}")
        logging.debug(f"{eap_method=}")
        result = self.sdbus_nm.add_network(ssid, psk, eap_method, identity, phase2)
        if "error" in result:
            self._screen.show_popup_message(result["message"])
            if result["error"] == "psk_invalid":
                return
        else:
            self.connect_network(widget, ssid, showadd=False)
        self.close_add_network()

    def get_dropdown_value(self, dropdown, default=None):
        tree_iter = dropdown.get_active_iter()
        model = dropdown.get_model()
        result = model[tree_iter][0]
        return result if result != "disabled" else None

    def back(self):
        if self.show_add:
            self.close_add_network()
            return True
        return False

    def close_add_network(self):
        if not self.show_add:
            return

        for child in self.content.get_children():
            self.content.remove(child)
        self.content.add(self.labels["main_box"])
        self.content.show()
        for i in ["add_network", "network_psk", "network_identity"]:
            if i in self.labels:
                del self.labels[i]
        self.show_add = False

    def connect_network(self, widget, ssid, showadd=True):
        self.deactivate()
        if showadd and not self.sdbus_nm.is_known(ssid):
            sec_type = self.sdbus_nm.get_security_type(ssid)
            if sec_type == "Open" or "OWE" in sec_type:
                logging.debug("Network is Open do not show psk")
                result = self.sdbus_nm.add_network(ssid, "")
                if "error" in result:
                    self._screen.show_popup_message(result["message"])
                    self.activate()
                    return
            else:
                self.show_add_network(widget, ssid)
                self.activate()
                return
        bssid = self.sdbus_nm.get_bssid_from_ssid(ssid)
        if bssid and bssid in self.network_rows:
            self.remove_network_from_list(bssid)
        self.sdbus_nm.connect(ssid)
        self.activate(scan=False)

    def remove_network_from_list(self, bssid):
        if bssid not in self.network_rows:
            logging.error(f"{bssid} not in rows")
            return
        self.network_list.remove(self.network_rows[bssid])
        del self.network_rows[bssid]
        del self.networks[bssid]
        return

    def on_popup_shown(self, combo_box, params):
        if combo_box.get_property("popup-shown"):
            logging.debug("Dropdown popup show")
            self.last_drop_time = datetime.now()
        else:
            elapsed = (datetime.now() - self.last_drop_time).total_seconds()
            if elapsed < 0.2:
                logging.debug(f"Dropdown closed too fast ({elapsed}s)")
                GLib.timeout_add(50, combo_box.popup)
                return
            logging.debug("Dropdown popup close")

    def show_add_network(self, widget, ssid):
        if self.show_add:
            return

        for child in self.content.get_children():
            self.content.remove(child)

        if "add_network" in self.labels:
            del self.labels["add_network"]

        eap_method = Gtk.ComboBoxText(hexpand=True)
        eap_method.connect("notify::popup-shown", self.on_popup_shown)
        for method in ("peap", "ttls", "pwd", "leap", "md5"):
            eap_method.append(method, method.upper())
        self.labels["network_eap_method"] = eap_method
        eap_method.set_active(0)

        phase2 = Gtk.ComboBoxText(hexpand=True)
        phase2.connect("notify::popup-shown", self.on_popup_shown)
        for method in ("mschapv2", "gtc", "pap", "chap", "mschap", "disabled"):
            phase2.append(method, method.upper())
        self.labels["network_phase2"] = phase2
        phase2.set_active(0)

        auth_selection_box = Gtk.Box(no_show_all=True)
        auth_selection_box.add(self.labels["network_eap_method"])
        auth_selection_box.add(self.labels["network_phase2"])

        self.labels["network_identity"] = Gtk.Entry(hexpand=True, no_show_all=True)
        self.labels["network_identity"].connect("touch-event", self._screen.show_keyboard)
        self.labels["network_identity"].connect("button-press-event", self._screen.show_keyboard)

        self.labels["network_psk"] = Gtk.Entry(hexpand=True)
        self.labels["network_psk"].connect("activate", self.add_new_network, ssid)
        self.labels["network_psk"].connect("touch-event", self._screen.show_keyboard)
        self.labels["network_psk"].connect("button-press-event", self._screen.show_keyboard)

        save = self._gtk.Button("sd", _("Save"), "color3")
        save.set_hexpand(True)
        save.set_size_request(-1,48)
        save.set_image(self._gtk.Image('sd',22,22))
        save.set_image_position(Gtk.PositionType.LEFT)
        from ks_includes.KlippyGtk import find_widget
        from ks_includes.lugo_layout import single_line
        single_line(find_widget(save,Gtk.Label))
        save.connect("clicked", self.add_new_network, ssid)

        user_label = Gtk.Label(label=_("User"), hexpand=False, no_show_all=True)
        auth_grid = Gtk.Grid()
        auth_grid.set_row_spacing(8)
        auth_grid.attach(user_label, 0, 0, 1, 1)
        auth_grid.attach(self.labels["network_identity"], 0, 1, 1, 1)
        auth_grid.attach(self.labels["network_psk"], 0, 2, 1, 1)
        self.labels["network_psk"].set_size_request(-1,46)
        auth_grid.attach(save, 0, 3, 1, 1)

        if "802.1x" in self.sdbus_nm.get_security_type(ssid):
            user_label.show()
            self.labels["network_eap_method"].show()
            self.labels["network_phase2"].show()
            self.labels["network_identity"].show()
            auth_selection_box.show()

        self.labels["add_network"] = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=5,
            valign=Gtk.Align.CENTER,
            hexpand=True,
            vexpand=True,
        )
        self.labels["add_network"].add(Gtk.Label(label=_("Password")))
        self.labels["add_network"].add(auth_selection_box)
        self.labels["add_network"].add(auth_grid)
        scroll = self._gtk.ScrolledWindow()
        scroll.add(self.labels["add_network"])
        self.content.add(scroll)
        self.labels["network_psk"].grab_focus_without_selecting()
        self.content.show_all()
        self.show_add = True

    def update_all_networks(self):
        state = self.sdbus_nm.get_interface_status()
        if state not in (enums.DeviceState.DISCONNECTED, enums.DeviceState.ACTIVATED):
            return True
        self._connected_snapshot = self.sdbus_nm.get_connected_bssid()
        selected_iface = (
            self.sdbus_nm.get_selected_interface() or self.sdbus_nm.get_primary_interface()
        )
        self.interface = selected_iface
        self.update_ip_label(selected_iface)
        nets = self.sdbus_nm.get_networks()

        current_bssids = {net["BSSID"] for net in nets if "BSSID" in net}
        to_remove = [bssid for bssid in self.network_rows if bssid not in current_bssids]
        for bssid in to_remove:
            self.remove_network_from_list(bssid)

        for net in nets:
            bssid = net.get("BSSID")
            if not bssid:
                continue
            if bssid not in self.network_rows:
                self.add_network(bssid, net)
            self.update_network_info(net)

        for i, net in enumerate(nets):
            bssid = net.get("BSSID")
            widget = self.network_rows.get(bssid)
            if widget:
                self.network_list.reorder_child(widget, i)
        self.network_list.show_all()
        return True

    def update_network_info(self, net):
        if net["BSSID"] not in self.network_rows.keys() or net["BSSID"] not in self.networks:
            logging.info(f"Unknown SSID {net['SSID']}")
            return
        chan = _("Channel") + f" {net['channel']}"
        self.networks[net["BSSID"]]["icon"].set_from_pixbuf(
            self.get_signal_strength_icon(net["signal_level"])
        )
        self.networks[net["BSSID"]]["info"].set_markup(
            "<small>"
            f"{net['frequency']} Ghz  {chan}  {net['signal_level']} %\n"
            f"{net['security']}\n"
            f"{net['BSSID']}"
            "</small>"
        )

    def get_signal_strength_icon(self, signal_level):
        # networkmanager uses percentage not dbm
        if signal_level > 75:
            return self.wifi_signal_icons["excellent"]
        elif signal_level > 60:
            return self.wifi_signal_icons["good"]
        elif signal_level > 30:
            return self.wifi_signal_icons["fair"]
        else:
            return self.wifi_signal_icons["weak"]

    def update_wired_network_info(self):
        self.labels["networkinfo"].set_markup(
            "<b>"
            + _("Interface")
            + f":</b> {self.interface}\n\n"
            + "<b>"
            + _("Hostname")
            + f":</b> {os.uname().nodename}\n"
            f"<b>IPv4:</b> {self.sdbus_nm.get_ip_for_interface(self.interface)}\n"
        )
        self.labels["networkinfo"].show_all()
        return True

    def reload_networks(self, widget=None):
        self.deactivate()
        del self.network_rows
        self.network_rows = {}
        for child in self.network_list.get_children():
            self.network_list.remove(child)
        if self.sdbus_nm is not None:
            selected_dev = next(
                (d for d in self.network_devices if d["interface"] == self.interface), None
            )
            is_wifi = selected_dev and selected_dev["type"] == enums.DeviceType.WIFI
            if is_wifi:
                if widget:
                    self._gtk.Button_busy(widget, True)
                self.sdbus_nm.rescan()
                self.load_networks()
        self.activate()

    def activate(self, scan=True):
        if self.sdbus_nm is None:
            return
        if self.update_timeout is None:
            selected_dev = next(
                (d for d in self.network_devices if d["interface"] == self.interface), None
            )
            is_wifi = selected_dev and selected_dev["type"] == enums.DeviceType.WIFI
            if is_wifi:
                if scan and self.reload_button.get_sensitive():
                    self._gtk.Button_busy(self.reload_button, True)
                    self.sdbus_nm.rescan()
                    self.load_networks()
                if scan:
                    self.update_all_networks()
                self.sdbus_nm.set_connection_monitoring(True)
                self.update_timeout = GLib.timeout_add_seconds(5, self.update_all_networks)
            else:
                self.update_wired_network_info()
                self.update_timeout = GLib.timeout_add_seconds(5, self.update_wired_network_info)

    def deactivate(self):
        if self.sdbus_nm is None:
            return
        if self.update_timeout is not None:
            GLib.source_remove(self.update_timeout)
            self.update_timeout = None
        self.sdbus_nm.set_connection_monitoring(False)

    def toggle_wifi(self, switch, gparams):
        enable = switch.get_active()
        logging.info(f"WiFi {enable}")
        self.sdbus_nm.toggle_wifi(enable)
        if enable:
            self.reload_button.show()
            self.reload_networks()
        else:
            self.reload_button.hide()
