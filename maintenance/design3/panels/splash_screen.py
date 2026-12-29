import logging

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango

from ks_includes.functions import run_systemctl
from ks_includes.screen_panel import ScreenPanel



def previous_incident(logs, boot_id):
    """Only show evidence from the same boot just before this Klippy startup."""
    import json
    import re
    if not boot_id:
        return []
    with (logs/'klippy.log').open('rb') as src:
        src.seek(max(0, src.seek(0, 2) - 524288))
        tail = src.read(524288).decode('utf8', 'replace')
    stamps = re.findall(r'(?m)^Start printer at .+ \([\d.]+ ([\d.]+)\)', tail)
    if not stamps:
        return []
    start = float(stamps[-1])
    records = []
    dest = logs/'lugoware_incidents'
    if dest.is_symlink():
        return []
    for path in sorted(dest.glob('event-*.json'))[-16:]:
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
                continue
            data = json.loads(path.read_bytes())
            when = float(data['monotonic'])
            if data['boot_id'] != boot_id or not 0 <= start - when <= 30:
                continue
            pid = re.search(r'(?m)^ExecMainPID=([1-9]\d*)$', data['service'])
            chain = data.get('fault_chain', [])
            if pid and isinstance(chain, list):
                records.append((when, pid[1], chain))
        except (ValueError, KeyError, TypeError, OSError):
            continue
    if not records:
        return []
    records.sort(key=lambda x: x[0])
    return list(dict.fromkeys(msg for _, pid, chain in records if pid == records[-1][1]
                              for msg in chain if isinstance(msg, str) and msg))[:6]


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        super().__init__(screen, title)
        image = self._gtk.Image(
            "klipper", self._gtk.content_width * 0.2, self._gtk.content_height * 0.5
        )
        self.labels["text"] = Gtk.Label(
            label=_("Initializing printer..."),
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )

        names = {
            "ko": ("제어 프로그램 재시작", "프린터 제어 재시작", "다시 연결"),
            "en": ("Restart control software", "Restart printer control", "Reconnect"),
            "jp": ("制御ソフトを再起動", "プリンター制御を再起動", "再接続"),
            "zh_CN": ("重启控制软件", "重启打印机控制器", "重新连接"),
            "es": ("Reiniciar software de control", "Reiniciar control de impresora", "Reconectar"),
        }
        labels = names.get(screen._config.get_main_config().get("language", "en"), names["en"])
        self.lang = screen._config.get_main_config().get("language","en")
        self.words = {
            "ko": ("오류코드 확인","닫기","원인","대처 방법","공통 점검","오류 원문","일치하는 오류코드가 없습니다."),
            "en": ("Check error code","Close","Cause","What to do","General checks","Original message","No matching code."),
            "zh_CN": ("查看错误代码","关闭","原因","处理方法","通用检查","原始消息","没有匹配的错误代码。"),
            "jp": ("エラーコード確認","閉じる","原因","対処方法","共通の確認事項","元のメッセージ","一致するコードがありません。"),
            "es": ("Ver código de error","Cerrar","Causa","Solución","Revisión general","Mensaje original","No hay código coincidente."),
        }.get(self.lang)
        if not self.words:
            self.words = ("Check error code","Close","Cause","What to do","General checks","Original message","No matching code.")
        self.labels["guide"] = self._gtk.Button("settings", self.words[0], "color1")
        self.labels["guide"].connect("clicked", self.open_guide)
        self.labels["firmware_restart"] = self._gtk.Button(
            "refresh", labels[1], "color2"
        )
        self.labels["firmware_restart"].connect("clicked", self.firmware_restart)
        self.labels["retry"] = self._gtk.Button("load", labels[2], "color3")
        self.labels["retry"].connect("clicked", self.retry)

        self.labels["actions"] = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                                        spacing=8, hexpand=True, vexpand=False, homogeneous=True)

        scroll = Gtk.ScrolledWindow(vexpand=True,hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.labels["text"])

        info = Gtk.Box()
        info.pack_start(image, False, True, 8)
        info.pack_end(scroll, True, True, 8)

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        main.pack_start(info, True, True, 8)
        main.pack_end(self.labels["actions"], False, False, 0)

        self.stack = Gtk.Stack(homogeneous=False, vexpand=True, hexpand=True)
        self.stack.add_named(main, "main")
        self.show_restart_buttons()
        self.content.add(self.stack)

    def close_guide(self, *args):
        self.stack.set_visible_child_name("main")
        child = self.stack.get_child_by_name("guide")
        if child is not None:
            self.stack.remove(child)

    def open_guide(self, *args):
        from ks_includes.lugo_errors import identify, catalog
        self.close_guide()
        raw = self.labels["text"].get_text()
        if self.labels["firmware_restart"].get_parent() is not None and self._printer and self._printer.get_stat("webhooks", "state") in ("error", "shutdown"):
            raw = self._printer.get_stat("webhooks", "state_message") or raw
        if isinstance(raw, dict):
            raw = raw.get("message") or self.labels["text"].get_text()
        item = identify(str(raw))
        lang = {"zh_CN":"zh","jp":"jp","es":"es","ko":"ko"}.get(self.lang,"en")
        words = {
            "ko": ("오류코드","원인","조치방법","공통 점검 순서","원인을 특정하기 어렵습니다.","이전 화면을 촬영하고 발생 시각과 직전 작업을 고객지원에 알려주세요."),
            "en": ("Error code","Cause","What to do","General checks","The cause is unclear.","Take a photo of the previous screen and send it to support with the time and last action."),
            "jp": ("エラーコード","原因","対処手順","共通の点検手順","原因を特定できません。","前の画面を撮影し、発生時刻と直前の操作をサポートにお知らせください。"),
            "zh": ("错误代码","原因","处理步骤","通用检查步骤","暂时无法确定原因。","请拍下上一页，并将照片、发生时间和之前的操作告知客服。"),
            "es": ("Código de error","Causa","Pasos a seguir","Revisión general","No se pudo precisar la causa.","Envía a soporte una foto de la pantalla anterior, la hora y la última acción.")
        }[lang]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        scroll = Gtk.ScrolledWindow(vexpand=True,hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, margin=4)
        def style(widget, rules):
            css = Gtk.CssProvider()
            css.load_from_data(("* {" + rules + "}").encode())
            widget.get_style_context().add_provider(css,900)
        def block():
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            style(card,"background-color:#232323;border-radius:10px;padding:14px;")
            body.pack_start(card,False,False,0)
            return card
        def line(parent,text,size=17,color="#eeeeee",bold=False):
            label = Gtk.Label(label=text,xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR,hexpand=True)
            label.set_width_chars(1)
            style(label,f"font-size:{size}px;color:{color};font-weight:{700 if bold else 400};")
            parent.pack_start(label,False,False,0)
        head = block()
        if item:
            data = catalog()
            key = item["action"]
            group = item["group"]
            cat = data["categories"][group].get(lang)
            desc = item["description"].get(lang)
            steps = data["actions"][key].get(lang)
            if not desc or (lang=="en" and desc.strip() in (item["original"].strip(),raw.strip())):
                desc = words[4]
            line(head,words[0]+"   /   "+cat,15,"#c3c3c3")
            line(head,item["code"],24,"#ffd080",True)
        else:
            line(head,self.words[6],19,"#ffd080",True)
            desc=words[4]
            steps=[words[5]]
        if item and item["code"] == "MCU-300-014":
            try:
                from pathlib import Path
                boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
                history = previous_incident(Path.home()/'printer_data/logs', boot)
            except Exception:
                logging.warning("Previous incident unavailable", exc_info=True)
                history = []
            if history:
                prior = block()
                title = {"ko":"재시작 직전 기록", "en":"Before restart",
                         "zh":"重启前的记录", "jp":"再起動直前の記録",
                         "es":"Antes del reinicio"}[lang]
                line(prior,title,16,"#ffd080",True)
                for i, msg in enumerate(history, 1):
                    line(prior, f"{i}. {msg[:360]}", 16)
        cause=block()
        line(cause,words[1],16,"#c3c3c3",True)
        line(cause,desc,18)
        actions=block()
        line(actions,words[2],17,"#eeeeee",True)
        for n,step in enumerate(steps,1):
            divider = Gtk.Separator()
            style(divider,"margin:5px 0;min-height:1px;background-color:#424242;")
            actions.pack_start(divider,False,False,0)
            row=Gtk.Box(spacing=12)
            num=Gtk.Label(label=str(n),valign=Gtk.Align.START)
            style(num,"font-size:16px;font-weight:bold;background-color:#414141;border-radius:13px;min-width:26px;min-height:26px;")
            row.pack_start(num,False,False,0)
            line(row,step)
            actions.pack_start(row,False,False,0)
        scroll.add(body)
        box.pack_start(scroll,True,True,0)
        close = self._gtk.Button("back",self.words[1],"color3")
        close.remove(close.get_child())
        pair = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        pair.pack_start(self._gtk.Image("back", 20, 20), False, False, 0)
        caption = Gtk.Label(label=self.words[1])
        style(caption, "font-size:20px;font-weight:400;")
        pair.pack_start(caption, False, False, 0)
        close.add(pair)
        close.set_vexpand(False)
        close.set_size_request(-1,64)
        close.connect("clicked",self.close_guide)
        box.pack_end(close,False,False,0)
        self.stack.add_named(box,"guide")
        box.show_all()
        self.stack.set_visible_child_name("guide")

    def deactivate(self):
        self.close_guide()

    def update_text(self, text):
        if self.labels["text"].get_text() != str(text):
            self.close_guide()
        self.labels["text"].set_text(str(text))
        self.show_restart_buttons()

    def clear_action_bar(self):
        for child in self.labels["actions"].get_children():
            self.labels["actions"].remove(child)

    def show_restart_buttons(self):
        self.clear_action_bar()
        state = self._screen.state
        text = self.labels["text"].get_text()
        # screen.py updates the splash before updating connecting/initialized.
        # Match its translated event headings, not a previous webhooks state.
        firmware_error = text.startswith((
            _("Klipper has encountered an error.") + "\n",
            _("Klipper has shutdown") + "\n",
        ))
        failed = (
            text == _("Klipper not responding after multiple attempts")
            or text.startswith("Error getting Moonraker server info:")
            or text == "Invalid response from Moonraker"
            or (state.reinit_count > self._screen.MAX_RETRIES
                and text.startswith(_("Connecting to %s") % state.printer_name))
        )
        if firmware_error or failed:
            self.labels["actions"].add(self.labels["guide"])
            action = "firmware_restart" if firmware_error else "retry"
            self.labels["actions"].add(self.labels[action])
        for button in self.labels["actions"].get_children():
            self.format_action(button)
        self.labels["actions"].show_all()
        if firmware_error or getattr(self, "_fault_key", None):
            try:
                from ks_includes.lugo_fault import refresh
                refresh(self, text, firmware_error)
            except Exception:
                logging.exception("Error view unavailable, keeping original splash")
                self.stack.set_visible_child_name("main")


    def format_action(self, button):
        """Keep all recovery actions readable without changing their callbacks."""
        if getattr(button, '_d3_recovery_row', False):
            return
        from ks_includes.KlippyGtk import find_widget
        old_label = find_widget(button, Gtk.Label)
        caption = old_label.get_text() if old_label else button.get_label()
        icon = button.get_name()
        child = button.get_child()
        if child is not None:
            button.remove(child)
        button.set_size_request(-1, 64)
        button.set_vexpand(False)
        row = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        row.set_margin_start(14)
        row.set_margin_end(14)
        row.pack_start(self._gtk.Image(icon, 20, 20), False, False, 0)
        label = Gtk.Label(label=caption, xalign=0, hexpand=True)
        # Recovery must also work with the pre-Design 3 layout module.
        try:
            from ks_includes.lugo_layout import single_line
        except ImportError:
            label.set_width_chars(1)
            label.set_line_wrap(False)
            label.set_lines(1)
            label.set_ellipsize(Pango.EllipsizeMode.END)
        else:
            single_line(label)
        provider = Gtk.CssProvider()
        provider.load_from_data(b'label {font-size:20px;font-weight:400;}')
        label.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 80)
        row.pack_start(label, True, True, 0)
        button.add(row)
        button._d3_recovery_row = True

    def add_power_button(self, powerdevs):
        self.labels["power"] = self._gtk.Button("shutdown", _("Power On Printer"), "color3")
        self.labels["power"].connect("clicked", self._screen.power_devices, powerdevs, True)
        self.check_power_status()
        self.labels["actions"].add(self.labels["power"])

    def activate(self):
        self.show_restart_buttons()
        self.check_power_status()

    def check_power_status(self):
        if "power" in self.labels:
            devices = self._printer.get_power_devices()
            if devices is not None:
                for device in devices:
                    if self._printer.get_power_device_status(device) == "off":
                        self.labels["power"].set_sensitive(True)
                        break
                    elif self._printer.get_power_device_status(device) == "on":
                        self.labels["power"].set_sensitive(False)

    def firmware_restart(self, widget):
        self._screen._ws.api.restart_firmware()


    def retry(self, widget):
        logging.debug("User retrying connection")
        self._screen.state.reinit_count = 0
        self._screen.state.klippy_retry_count = 0
        self._screen._init_printer(_("Connecting to %s") % self._screen.state.printer_name)
        self.show_restart_buttons()

    def reboot_poweroff(self, widget, method):
        label = Gtk.Label(wrap=True, hexpand=True, vexpand=True)
        label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        if method == "reboot":
            label.set_label(_("Are you sure you wish to reboot the system?"))
            title = _("Restart")
        else:
            label.set_label(_("Are you sure you wish to shutdown the system?"))
            title = _("Shutdown")
        buttons = [
            {
                "name": _("Host"),
                "response": Gtk.ResponseType.OK,
                "style": "dialog-info",
            },
            {
                "name": _("Cancel"),
                "response": Gtk.ResponseType.CANCEL,
                "style": "dialog-error",
            },
        ]
        if self._screen.state.connected:
            buttons.insert(
                1,
                {
                    "name": _("Printer"),
                    "response": Gtk.ResponseType.APPLY,
                    "style": "dialog-warning",
                },
            )
        self._gtk.Dialog(title, buttons, label, self.reboot_poweroff_confirm, method)

    def reboot_poweroff_confirm(self, dialog, response_id, method):
        self._gtk.remove_dialog(dialog)

        if response_id == Gtk.ResponseType.OK:
            if method == "reboot":
                ret, err = run_systemctl("reboot")
                if ret != 0:
                    self._screen.show_popup_message(
                        f"Failed to reboot host: {err if err else f'exit code {ret}'}"
                    )
            else:
                ret, err = run_systemctl("poweroff")
                if ret != 0:
                    self._screen.show_popup_message(
                        f"Failed to power off host: {err if err else f'exit code {ret}'}"
                    )
        elif response_id == Gtk.ResponseType.APPLY:
            if method == "reboot":
                self._screen._ws.send_method("machine.reboot")
            else:
                if self.ks_printer_cfg is not None and self._screen.state.connected:
                    power_devices = self.ks_printer_cfg.get("power_devices", "")
                    if power_devices and self._printer.get_power_devices():
                        logging.info(f"Turning off associated power devices: {power_devices}")
                        self._screen.power_devices(widget=None, devices=power_devices, on=False)
                self._screen._ws.send_method("machine.shutdown")
