import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk


from ks_includes.screen_panel import ScreenPanel


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        lang = screen._config.get_main_config().get("language", "en")
        names = {
            "ko": ("스크린 재시작", "프린터 제어 재시작"),
            "en": ("Restart screen", "Restart printer control"),
            "jp": ("画面を再起動", "プリンター制御を再起動"),
            "zh_CN": ("重启屏幕", "重启打印机控制器"),
            "es": ("Reiniciar pantalla", "Reiniciar control de impresora"),
        }
        screen_label, control_label = names.get(lang, names["en"])
        super().__init__(screen, _("Power"))
        restart_ks = self._gtk.Button("refresh", screen_label, "color3")
        restart_ks.connect("clicked", self._screen.restart_ks)
        firmware = self._gtk.Button("refresh", control_label, scale=.6)
        firmware.connect("clicked", lambda w: self._screen._ws.api.restart_firmware())
        actions = [restart_ks, firmware]
        self.main = Gtk.Grid(row_homogeneous=True, column_homogeneous=True)
        if self._printer and self._printer.state not in {"disconnected", "startup", "shutdown", "error"}:
            estop = self._gtk.Button("emergency", _("Emergency Stop"), "color2")
            estop.connect("clicked", self.emergency_stop)
            actions.append(estop)
        for row, button in enumerate(actions):
            button.set_image_position(Gtk.PositionType.LEFT)
            self.main.attach(button, 0, row, 1, 1)
        self.main.set_row_spacing(7)
        self.content.add(self.main)
