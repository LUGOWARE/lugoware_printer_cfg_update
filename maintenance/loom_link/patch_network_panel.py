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


def patch(text):
    if TUNNEL_BLOCK in text:
        return text
    if text.count(ANCHOR) != 1:
        raise ValueError("Unsupported LUGOWARE Network panel")
    if BLOCK not in text:
        text = text.replace(ANCHOR, ANCHOR + BLOCK, 1)
    output = text.replace(BLOCK, BLOCK + TUNNEL_BLOCK, 1)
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
