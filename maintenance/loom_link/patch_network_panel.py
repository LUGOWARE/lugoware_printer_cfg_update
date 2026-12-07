"""Add hardware addresses to the LUGOWARE Network panel source before packaging."""
import argparse
from pathlib import Path

ANCHOR = '        self.labels["main_box"].pack_start(sbox, False, False, 5)\n'
BLOCK = '''
        # LOOM network identity information.
        import json
        from pathlib import Path

        names = {"ethernet": [], "wifi": []}
        for device in self.network_devices:
            if device["type"] == enums.DeviceType.ETHERNET:
                names["ethernet"].append(device["interface"])
            elif device["type"] == enums.DeviceType.WIFI:
                names["wifi"].append(device["interface"])
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for kind, title in (("ethernet", "Ethernet MAC"), ("wifi", "Wi-Fi MAC")):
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
                message = _("LOOM server address changed") + "\\n" + notice["server"]
            elif notice.get("state") == "upgrade_required":
                message = _("LOOM Link update required")
            else:
                message = ""
            if message:
                label = Gtk.Label(label=message, xalign=0)
                label.set_line_wrap(True)
                info.pack_start(label, False, False, 0)
        except (OSError, ValueError, AttributeError):
            pass
        self.labels["main_box"].pack_start(info, False, False, 2)
'''

TUNNEL_BLOCK = '''
        # LOOM remote Mainsail control.
        import subprocess

        loom_cli = Path.home() / ".local/share/lugoware/loom-link/loom-link"
        if not loom_cli.is_file():
            loom_cli = Path("/usr/local/bin/loom-link")
        if loom_cli.is_file():
            local_text = {
                "ko": ("원격 Mainsail", "켜기", "끄기", "연결됨", "연결 중", "꺼짐", "서버 미제공", "오류"),
                "zh_CN": ("远程 Mainsail", "开启", "关闭", "已连接", "连接中", "已关闭", "服务器未提供", "错误"),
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
            self.labels["main_box"].pack_start(row, False, False, 2)
'''


DETAILS_BLOCK = '\n        # Keep auxiliary network information out of the access-point list.\n        details_button = self._gtk.Button("info", None)\n        details_button.set_size_request(44, 42)\n        details_button.set_hexpand(False)\n        details_button.set_image(self._gtk.Image("info", 22, 22))\n        sbox.pack_start(details_button, False, False, 0)\n        details = Gtk.Popover(relative_to=details_button)\n        details.get_style_context().add_class(\'lugo-theme\')\n        details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)\n        details_box.set_size_request(320, -1)\n        for side in (\'top\', \'bottom\', \'start\', \'end\'):\n            getattr(details_box, \'set_margin_\' + side)(12)\n        details.add(details_box)\n        details_button.connect(\'clicked\', lambda _button: (details.show_all(), details.popup()))\n        self._network_details = details\n        # LOOM network identity information.\n        import json\n        from pathlib import Path\n\n        notice_language = self._config.get_main_config().get("language", "en")\n        notice_texts = {\n            "ko": ("유선 MAC 주소", "Wi-Fi MAC 주소", "LOOM 서버 주소가 변경되었습니다", "LOOM Link 업데이트가 필요합니다"),\n            "en": ("Ethernet MAC", "Wi-Fi MAC", "LOOM server address changed", "LOOM Link update required"),\n            "jp": ("有線 MAC アドレス", "Wi-Fi MAC アドレス", "LOOM サーバーアドレスが変更されました", "LOOM Link の更新が必要です"),\n            "zh_CN": ("有线 MAC 地址", "Wi-Fi MAC 地址", "LOOM 服务器地址已更改", "需要更新 LOOM Link"),\n            "es": ("MAC Ethernet", "MAC Wi-Fi", "La dirección del servidor LOOM ha cambiado", "Se requiere actualizar LOOM Link"),\n        }\n        ethernet_text, wifi_text, changed_text, update_text = notice_texts.get(notice_language, notice_texts["en"])\n        names = {"ethernet": [], "wifi": []}\n        for device in self.network_devices:\n            if device["type"] == enums.DeviceType.ETHERNET:\n                names["ethernet"].append(device["interface"])\n            elif device["type"] == enums.DeviceType.WIFI:\n                names["wifi"].append(device["interface"])\n        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)\n        for kind, title in (("ethernet", ethernet_text), ("wifi", wifi_text)):\n            for name in names[kind] or [None]:\n                address = "—"\n                if name is not None:\n                    try:\n                        address = (Path("/sys/class/net") / name / "address").read_text().strip()\n                    except OSError:\n                        pass\n                info.pack_start(Gtk.Label(label=f"{title}  {address}", xalign=0), False, False, 0)\n        try:\n            notice = json.loads((Path.home() / ".loom-link" / "notice.json").read_text(encoding="utf-8"))\n            if notice.get("state") == "server_changed" and isinstance(notice.get("server"), str):\n                message = notice["server"]\n            elif notice.get("state") == "upgrade_required":\n                message = update_text\n            else:\n                message = ""\n            if message:\n                label = Gtk.Label(label=message, xalign=0)\n                label.set_line_wrap(True)\n                label.set_max_width_chars(34)\n                label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)\n                info.pack_start(label, False, False, 0)\n        except (OSError, ValueError, AttributeError):\n            pass\n        details_box.pack_start(info, False, False, 0)\n\n        # LOOM remote Mainsail control.\n        import subprocess\n\n        loom_cli = Path.home() / ".local/share/lugoware/loom-link/loom-link"\n        if not loom_cli.is_file():\n            loom_cli = Path("/usr/local/bin/loom-link")\n        if loom_cli.is_file():\n            local_text = {\n                "ko": ("원격 Mainsail", "켜기", "끄기", "연결됨", "연결 중", "꺼짐", "서버 미제공", "오류"),\n                "zh_CN": ("远程 Mainsail", "开启", "关闭", "已连接", "连接中", "已关闭", "服务器未提供", "错误"),\n                "jp": ("リモート Mainsail", "オン", "オフ", "接続済み", "接続中", "オフ", "未提供", "エラー"),\n                "es": ("Mainsail remoto", "Activar", "Desactivar", "Conectado", "Conectando", "Desactivado", "No disponible", "Error"),\n                "en": ("Remote Mainsail", "On", "Off", "Connected", "Connecting", "Disabled", "Not offered", "Error"),\n            }\n            lang = self._config.get_main_config().get("language", "en")\n            title, on_text, off_text, connected, connecting, disabled, missing, fault = local_text.get(lang, local_text["en"])\n            labels = {"connected": connected, "connecting": connecting, "off": disabled,\n                      "not_offered": missing, "error": fault}\n            loom_home = Path.home() / ".loom-link"\n            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)\n            status = Gtk.Label(xalign=0)\n            status.set_line_wrap(True)\n            toggle = Gtk.Button()\n            row.pack_start(status, True, True, 0)\n            row.pack_start(toggle, False, False, 0)\n\n            def tunnel_on():\n                try:\n                    return json.loads((loom_home / "tunnel-pref.json").read_text())["tunnel"] is True\n                except FileNotFoundError:\n                    return True\n                except (OSError, ValueError, KeyError, TypeError):\n                    return False\n\n            def refresh_tunnel():\n                if not row.get_mapped():\n                    return False\n                is_on = tunnel_on()\n                state = "not_offered" if is_on else "off"\n                saved = loom_home / "tunnel-state.json"\n                try:\n                    import time\n                    if is_on and time.time() - saved.stat().st_mtime < 6:\n                        state = json.loads(saved.read_text()).get("state", state)\n                except (OSError, ValueError, AttributeError):\n                    pass\n                status.set_text(f"{title} · {labels.get(state, fault)}")\n                toggle.set_label(off_text if is_on else on_text)\n                return True\n\n            def toggle_tunnel(_widget):\n                action = "off" if tunnel_on() else "on"\n                try:\n                    subprocess.Popen([str(loom_cli), "tunnel", action], stdout=subprocess.DEVNULL,\n                                     stderr=subprocess.DEVNULL)\n                except OSError:\n                    status.set_text(f"{title} · {fault}")\n\n            def watch_tunnel(_widget):\n                if refresh_tunnel():\n                    GLib.timeout_add_seconds(1, refresh_tunnel)\n\n            toggle.connect("clicked", toggle_tunnel)\n            row.connect("map", watch_tunnel)\n            details_box.pack_start(row, False, False, 0)\n'

def patch(text):
    marker = '        # Keep auxiliary network information'
    if marker in text:
        start = text.index(marker)
        end = text.index('        if self.sdbus_nm.wifi and primary_is_wifi:', start)
        output = text[:start] + DETAILS_BLOCK.lstrip('\n') + '\n' + text[end:]
    else:
        if text.count(ANCHOR) != 1:
            raise ValueError("Unsupported LUGOWARE Network panel")
        text = text.replace(TUNNEL_BLOCK, "").replace(BLOCK, "")
        output = text.replace(ANCHOR, ANCHOR + DETAILS_BLOCK, 1)
    compile(output, "network.py", "exec")
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.input.resolve() == args.output.resolve():
        parser.error("use a separate output path")
    args.output.write_text(patch(args.input.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
