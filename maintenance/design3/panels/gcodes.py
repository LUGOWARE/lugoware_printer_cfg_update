import logging
import os

import gi

gi.require_version("Gtk", "3.0")
from datetime import datetime

from gi.repository import Gtk, Pango, GLib

from ks_includes.KlippyGtk import find_widget
from ks_includes.screen_panel import ScreenPanel
from ks_includes.widgets.flowboxchild_extended import PrintListItem


def format_label(widget):
    label = find_widget(widget, Gtk.Label)
    if label is not None:
        label.set_line_wrap_mode(Pango.WrapMode.CHAR)
        label.set_line_wrap(True)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_lines(3)


class Panel(ScreenPanel):
    def __init__(self, screen, title):
        title = title or (_("Print") if self._printer.extrudercount > 0 else _("Gcodes"))
        super().__init__(screen, title)
        sortdir = self._config.get_main_config().get("print_sort_dir", "name_asc")
        sortdir = sortdir.split("_")
        self.sort_items = {
            "name": _("Name"),
            "date": _("Date"),
            "size": _("Size"),
        }
        if sortdir[0] not in self.sort_items or sortdir[1] not in ["asc", "desc"]:
            sortdir = ["name", "asc"]
        self.sort_current = [sortdir[0], 0 if sortdir[1] == "asc" else 1]  # 0 for asc, 1 for desc
        self.sort_icon = ["arrow-up", "arrow-down"]
        self.source = ""
        self.time_24 = self._config.get_main_config().getboolean("24htime", True)
        self.showing_rename = False
        self.loading = False
        from ks_includes.recovery_files import RecoveryFiles
        self.recovery_files = RecoveryFiles(self)
        self.cur_directory = "gcodes"
        self.list_button_size = self._gtk.img_scale * self.bts

        self.headerbox = Gtk.Box(hexpand=True, vexpand=False)
        n = 0
        for name, val in self.sort_items.items():
            s = self._gtk.Button(None, val, f"color{n % 4 + 1}", 0.5, Gtk.PositionType.RIGHT, 1)
            s.get_style_context().add_class("buttons_slim")
            if name == self.sort_current[0]:
                s.set_image(
                    self._gtk.Image(
                        self.sort_icon[self.sort_current[1]], self._gtk.img_scale * self.bts
                    )
                )
            s.connect("clicked", self.change_sort, name)
            self.labels[f"sort_{name}"] = s
            self.headerbox.add(s)
            n += 1

        self.refresh = self._gtk.Button("refresh", style=f"color{n % 4 + 1}", scale=self.bts)
        self.refresh.get_style_context().add_class("buttons_slim")
        self.refresh.connect("clicked", self._refresh_files)
        n += 1
        self.headerbox.add(self.refresh)

        self.switch_mode = self._gtk.Button("fine-tune", style=f"color{n % 4 + 1}", scale=self.bts)
        self.switch_mode.get_style_context().add_class("buttons_slim")
        self.switch_mode.connect("clicked", self.switch_view_mode)
        n += 1
        self.headerbox.add(self.switch_mode)

        self.loading_msg = _("Loading...")
        self.labels["path"] = Gtk.Label(label=self.loading_msg, vexpand=True, no_show_all=True)
        self.labels["path"].show()
        self.thumbsize = self._gtk.img_scale * self._gtk.button_image_scale * 2.5
        logging.info(f"Thumbsize: {self.thumbsize:.1f}")

        self.flowbox = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, column_spacing=0, row_spacing=0
        )
        list_mode = self._config.get_main_config().get("print_view", "thumbs")
        logging.info(list_mode)
        self.list_mode = True
        if self.list_mode:
            self.flowbox.set_min_children_per_line(1)
            self.flowbox.set_max_children_per_line(1)
        else:
            columns = 3 if self._screen.vertical_mode else 4
            self.flowbox.set_min_children_per_line(columns)
            self.flowbox.set_max_children_per_line(columns)

        self.scroll = self._gtk.ScrolledWindow()
        self.scroll.add(self.flowbox)

        self.main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.main.add(self.headerbox)
        self.main.add(self.labels["path"])
        self.main.add(self.scroll)
        self.content.add(self.main)
        from ks_includes.design3_files import FileView
        self.design3_files = FileView(self)
        self.set_loading(True)
        self._screen._ws.api.get_dir_info(self.load_files, self.cur_directory)

    def switch_view_mode(self, widget):
        self.list_mode ^= True
        logging.info(f"lista {self.list_mode}")
        if self.list_mode:
            self.flowbox.set_min_children_per_line(1)
            self.flowbox.set_max_children_per_line(1)
        else:
            columns = 3 if self._screen.vertical_mode else 4
            self.flowbox.set_min_children_per_line(columns)
            self.flowbox.set_max_children_per_line(columns)
        self._config.set("main", "print_view", "list" if self.list_mode else "thumbs")
        self._config.save_user_config_options()
        self._refresh_files()

    def activate(self):
        self.recovery_files.activate()
        if self.cur_directory != "gcodes":
            self.change_dir()
        self._screen.files.add_callback(self._callback)

    def deactivate(self):
        self._start_request = None
        self._delete_request = None
        self.recovery_files.deactivate()
        self._screen.files.remove_callback(self._callback)

    def create_item(self, item):
        fbchild = PrintListItem()
        fbchild.set_date(item["modified"])
        fbchild.set_size(item["size"])
        is_file = "filename" in item
        is_dir = "dirname" in item
        if is_dir:
            name = item["dirname"]
            if name.startswith("."):
                return None
            path = f"{self.cur_directory}/{name}"
            basename = name
            fbchild.set_as_dir(True)
        elif is_file:
            name = item["filename"]
            if name.startswith("."):
                return None
            basename, ext = os.path.splitext(name)
            if ext not in {".gcode", ".gco", ".g"}:
                return None
            path = f"{self.cur_directory}/{name}".split("/", 1)[1]
        else:
            logging.error(f"Unknown item {item}")
            return None
        fbchild.set_path(path)
        fbchild.set_name(basename.casefold())
        if self.list_mode:
            info = Gtk.Label(
                hexpand=True,
                halign=Gtk.Align.START,
                xalign=0,
                wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR,
            )
            info.get_style_context().add_class("print-info")
            info.set_markup(self.get_info_str(item, path))
            delete = Gtk.Button(
                hexpand=False, vexpand=False, can_focus=False, always_show_image=True
            )
            delete.get_style_context().add_class("color1")
            delete.set_image(
                self._gtk.Image("delete", self.list_button_size, self.list_button_size)
            )
            rename = Gtk.Button(
                hexpand=False, vexpand=False, can_focus=False, always_show_image=True
            )
            rename.get_style_context().add_class("color2")
            rename.set_image(self._gtk.Image("edit", self.list_button_size, self.list_button_size))
            itemname = Gtk.Label(
                hexpand=True, halign=Gtk.Align.START, ellipsize=Pango.EllipsizeMode.END
            )
            itemname.get_style_context().add_class("print-filename")
            itemname.set_width_chars(1);itemname.set_max_width_chars(26)
            info.set_width_chars(1);info.set_max_width_chars(26)
            info.set_lines(4);info.set_ellipsize(Pango.EllipsizeMode.END)
            itemname.set_markup(f"<big><b>{GLib.markup_escape_text(basename)}</b></big>")
            fbchild._recovery_name_label = itemname
            icon = Gtk.Button()
            row = Gtk.Grid(hexpand=True, vexpand=False, valign=Gtk.Align.CENTER)
            row.get_style_context().add_class("frame-item")
            if self._screen.width >= 400:
                row.attach(icon, 0, 0, 1, 2)
            row.attach(itemname, 1, 0, 3, 1)
            row.attach(info, 1, 1, 1, 1)
            row.attach(rename, 2, 1, 1, 1)
            row.attach(delete, 3, 1, 1, 1)
            if is_file:
                icon.connect("clicked", self.confirm_print, path)
                self.image_load(path, icon, self.thumbsize / 2, True, "file")
                delete.connect("clicked", self.confirm_delete_file, f"gcodes/{path}")
                rename.connect("clicked", self.show_rename, f"gcodes/{path}")
                action_icon = "printer" if self._printer.extrudercount > 0 else "load"
                action = self._gtk.Button(action_icon, style="color3")
                action.connect("clicked", self.confirm_print, path)
                action.set_hexpand(False)
                action.set_vexpand(False)
                action.set_halign(Gtk.Align.END)
                if self._screen.width >= 400:
                    row.attach(action, 4, 0, 1, 2)
                else:
                    icon.get_style_context().add_class("color3")
                    row.attach(icon, 4, 0, 1, 2)
            elif is_dir:
                icon.connect("clicked", self.change_dir, path)
                self.image_load(None, icon, self.thumbsize / 2, True, "folder")
                delete.connect("clicked", self.confirm_delete_directory, path)
                rename.connect("clicked", self.show_rename, path)
                action = self._gtk.Button("load", style="color3")
                action.connect("clicked", self.change_dir, path)
                action.set_hexpand(False)
                action.set_vexpand(False)
                action.set_halign(Gtk.Align.END)
                row.attach(action, 4, 0, 1, 2)
            for child in row.get_children(): row.remove(child)
            icon.set_size_request(88, 118)
            self.image_load(path if is_file else None, icon, 82, False, 'file' if is_file else 'folder')
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5)
            body.set_margin_start(10);body.set_margin_end(6)
            body.pack_start(itemname,False,False,0)
            body.pack_start(info,True,True,0)
            row.attach(icon,0,0,1,1)
            row.attach(body,1,0,1,1)
            action.set_image(self._gtk.Image('arrow-right',18,18))
            action.set_size_request(44,-1)
            if is_file:
                controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True, spacing=4)
                delete.set_image(self._gtk.Image("delete", 21, 21))
                delete.get_accessible().set_name(self._delete_words()[0])
                for control in (delete, action):
                    control.set_size_request(44, 50)
                    control.set_halign(Gtk.Align.FILL)
                    control.set_valign(Gtk.Align.FILL)
                    controls.pack_start(control, True, True, 0)
                row.attach(controls, 2, 0, 1, 1)
            else:
                row.attach(action, 2, 0, 1, 1)
            # Preserve the existing long-press menu for rename and directory actions.
            pop=Gtk.Popover(relative_to=action)
            commands=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for control in ((rename,) if is_file else (rename, delete)): commands.add(control)
            pop.add(commands)
            gesture=Gtk.GestureLongPress.new(action)
            gesture.connect('pressed',lambda g,x,y,p=pop:(p.show_all(),p.popup()))
            fbchild._design3_menu=(pop,gesture)
            fbchild.add(row)
        else:  # Thumbnail view
            icon = self._gtk.Button(label=basename)
            fbchild._recovery_button = icon
            fbchild._recovery_name_label = find_widget(icon, Gtk.Label)
            if is_file:
                icon.connect("clicked", self.confirm_print, path)
                self.image_load(path, icon, self.thumbsize, False, "file")
            elif is_dir:
                icon.connect("clicked", self.change_dir, path)
                self.image_load(None, icon, self.thumbsize, False, "folder")
            fbchild.add(icon)
        if is_file:
            self.recovery_files.decorate(fbchild, path)
        return fbchild

    def show_path(self):
        self.labels["path"].set_vexpand(False)
        if self.cur_directory == "gcodes":
            self.labels["path"].hide()
        else:
            self.labels["path"].set_text(self.cur_directory)
            self.labels["path"].show()

    def image_load(self, filepath, widget, size=-1, small=True, iconname=None):
        widget.set_image(self._gtk.Image(iconname, size, size))
        format_label(widget)

        self.load_image_async(
            filepath,
            size,
            size,
            small,
            lambda pixbuf: self._update_image(widget, pixbuf, iconname, size),
        )

    def _update_image(self, widget, pixbuf, iconname, size):
        if not widget.get_parent():
            return
        if pixbuf is not None:
            widget.set_image(Gtk.Image.new_from_pixbuf(pixbuf))
        elif iconname is not None:
            widget.set_image(self._gtk.Image(iconname, size, size))
        format_label(widget)
        self.recovery_files.update_badges()

    def _delete_words(self):
        lang = self._config.get_main_config().get("language", "en")[:2]
        labels = {
            "ko": ("삭제", "이 파일을 삭제할까요?", "삭제한 파일은 복구할 수 없습니다.", "출력 중인 파일은 삭제할 수 없습니다.", "파일을 삭제하지 못했습니다. 목록을 새로고침해 주세요."),
            "en": ("Delete", "Delete this file?", "This cannot be undone.", "The active print file cannot be deleted.", "Could not delete the file. Refresh the list."),
            "jp": ("削除", "このファイルを削除しますか？", "削除したファイルは復元できません。", "印刷中のファイルは削除できません。", "削除できませんでした。一覧を更新してください。"),
            "zh": ("删除", "要删除此文件吗？", "删除后无法恢复。", "无法删除正在打印的文件。", "无法删除文件，请刷新列表。"),
            "es": ("Eliminar", "¿Eliminar este archivo?", "Esta acción no se puede deshacer.", "No se puede eliminar el archivo en impresión.", "No se pudo eliminar el archivo. Actualiza la lista."),
        }
        return labels.get("jp" if lang == "ja" else lang, labels["en"])

    def _delete_status_ok(self, path, stats):
        state = stats.get("state") if isinstance(stats, dict) else None
        if state in ("standby", "complete", "cancelled", "error"):
            return True
        if state in ("printing", "paused", "cancelling"):
            current = stats.get("filename")
            if isinstance(current, str) and current.strip():
                name = os.path.normpath(current).replace("\\", "/")
                if not name.startswith(("/", "../")) and name.casefold() not in (".", "..", path.casefold(), path[7:].casefold()):
                    return True
            self._screen.show_popup_message(self._delete_words()[3])
        else:
            self._screen.show_popup_message(_("Unable to confirm printer state"))
        return False

    def _can_delete(self, path, widget):
        if not self._delete_status_ok(path, self._printer.get_stat("print_stats")):
            return False
        if (not path.startswith("gcodes/") or any(x in ("", ".", "..") for x in path.split("/"))
                or os.path.splitext(path)[1] not in (".gcode", ".gco", ".g")
                or os.path.dirname(path) != self.cur_directory
                or (widget is not None and not widget.is_ancestor(self.flowbox))):
            self._screen.show_popup_message(self._delete_words()[4])
            return False
        if path.startswith("gcodes/usb/"):
            root = self._printer.get_config_section("virtual_sdcard").get("path", "")
            if not root or not os.path.ismount(os.path.join(os.path.expanduser(root), "usb")):
                self._screen.show_popup_message(_("No external storage device"))
                return False
        return True

    def confirm_delete_file(self, widget, filepath):
        if not self._can_delete(filepath, widget):
            return
        delete, question, warning, _busy, failed = self._delete_words()
        label = Gtk.Label(hexpand=True, vexpand=True, wrap=True,
                          wrap_mode=Pango.WrapMode.WORD_CHAR, justify=Gtk.Justification.CENTER)
        label.set_width_chars(1)
        label.set_text(filepath[7:] + "\n\n" + question)
        box = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        box.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box.add(label)
        buttons = [
            {"name": delete, "response": Gtk.ResponseType.OK, "style": "dialog-error"},
            {"name": _("Go Back"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-info"},
        ]
        responded = False

        def response(dialog, result):
            nonlocal responded
            if responded:
                return
            responded = True
            self._gtk.remove_dialog(dialog)
            if result != Gtk.ResponseType.OK or not self._can_delete(filepath, widget):
                return

            if getattr(self, "_delete_request", None) is not None:
                return
            socket = self._screen._ws
            token = object()

            def finish(reply=None, *args):
                nonlocal token
                if token is None or self._delete_request is not token:
                    return False
                self._delete_request = token = None
                if not isinstance(reply, dict) or "error" in reply or "result" not in reply:
                    self._screen.show_popup_message(failed)
                elif os.path.dirname(filepath) == self.cur_directory and (widget is None or widget.is_ancestor(self.flowbox)):
                    self.delete_from_list(filepath[7:])
                    self.design3_files.refresh()
                return False

            def checked(reply, *args):
                if self._delete_request is not query_token:
                    return
                self._delete_request = None
                result = reply.get("result") if isinstance(reply, dict) and "error" not in reply else None
                status = result.get("status") if isinstance(result, dict) else None
                stats = status.get("print_stats") if isinstance(status, dict) else None
                if not isinstance(stats, dict) or not isinstance(stats.get("filename"), str):
                    self._screen.show_popup_message(_("Unable to confirm printer state"))
                    return
                if (socket is not self._screen._ws or not self._delete_status_ok(filepath, stats)
                        or not self._can_delete(filepath, widget)):
                    return
                # Consume the query before issuing a single delete, even on synchronous callbacks.
                self._delete_request = token
                if not socket.send_method("server.files.delete_file", {"path": filepath}, finish):
                    finish()

            query_token = self._delete_request = object()
            def timeout():
                if self._delete_request is query_token:
                    checked(None)
                else:
                    finish()
                return False

            GLib.timeout_add_seconds(8, timeout)
            if not socket.send_method("printer.objects.query",
                                      {"objects": {"print_stats": ["state", "filename"]}}, checked):
                checked(None)

        self._gtk.Dialog(delete, buttons, box, response)

    def confirm_delete_directory(self, widget, dirpath):
        logging.debug(f"Sending delete_directory {dirpath}")
        params = {"path": f"{dirpath}", "force": True}
        self._screen._confirm_send_action(
            None, _("Delete Directory?") + "\n\n" + dirpath, "server.files.delete_directory", params
        )

    def back(self):
        if self.showing_rename:
            self.hide_rename()
            return True
        if self.cur_directory != "gcodes":
            self.change_dir(None, os.path.dirname(self.cur_directory))
            return True
        return False

    def change_dir(self, widget=None, directory="gcodes"):
        if directory == "":
            directory = "gcodes"
        if directory != self.cur_directory:
            logging.info(f"Changing directory to: {directory}")
            self.cur_directory = directory
        self.show_path()
        self._refresh_files()

    def change_sort(self, widget, key):
        if self.sort_current[0] == key:
            self.sort_current[1] = (self.sort_current[1] + 1) % 2
        else:
            oldkey = self.sort_current[0]
            logging.info(f"Changing from {oldkey} to {key}")
            self.labels[f"sort_{oldkey}"].set_image(None)
            self.labels[f"sort_{oldkey}"].show_all()
            self.sort_current = [key, 0]
        self.labels[f"sort_{key}"].set_image(
            self._gtk.Image(self.sort_icon[self.sort_current[1]], self._gtk.img_scale * self.bts)
        )
        self.labels[f"sort_{key}"].show()

        self.set_sort()

        self._config.set(
            "main", "print_sort_dir", f"{key}_{'asc' if self.sort_current[1] == 0 else 'desc'}"
        )
        self._config.save_user_config_options()

    def set_sort(self):
        if hasattr(self,"design3_files"):
            self.design3_files.page=0
            GLib.idle_add(self.design3_files.refresh)
        reverse = self.sort_current[1] != 0
        if self.sort_current[0] == "name":
            self.flowbox.set_sort_func(self.sort_names, reverse)
        elif self.sort_current[0] == "date":
            self.flowbox.set_sort_func(self.sort_dates, reverse)
        elif self.sort_current[0] == "size":
            self.flowbox.set_sort_func(self.sort_sizes, reverse)

    @staticmethod
    def sort_names(a: PrintListItem, b: PrintListItem, reverse):
        if a.get_is_dir() - b.get_is_dir() != 0:
            return a.get_is_dir() - b.get_is_dir()
        if a.get_name() < b.get_name():
            return 1 if reverse else -1
        if a.get_name() > b.get_name():
            return -1 if reverse else 1
        return 0

    @staticmethod
    def sort_sizes(a: PrintListItem, b: PrintListItem, reverse):
        if a.get_is_dir() - b.get_is_dir() != 0:
            return a.get_is_dir() - b.get_is_dir()
        return b.get_size() - a.get_size() if reverse else a.get_size() - b.get_size()

    @staticmethod
    def sort_dates(a: PrintListItem, b: PrintListItem, reverse):
        if a.get_is_dir() - b.get_is_dir() != 0:
            return a.get_is_dir() - b.get_is_dir()
        return b.get_date() - a.get_date() if reverse else a.get_date() - b.get_date()

    def confirm_print(self, widget, filename):
        self.recovery_files.select(widget, filename)

    def open_print_info(self, widget, filename):
        action = _("Print") if self._printer.extrudercount > 0 else _("Start")

        buttons = [
            {"name": action, "response": Gtk.ResponseType.OK, "style": "dialog-primary"},
            {"name": _("Cancel"), "response": Gtk.ResponseType.CANCEL, "style": "dialog-secondary"},
        ]

        label = Gtk.Label(
            hexpand=True,
            vexpand=True,
            lines=2,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            ellipsize=Pango.EllipsizeMode.END,
        )
        label.set_markup(f"<b>{filename}</b>")

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        # Filename belongs below the thumbnail, above the filament table.

        orientation = (
            Gtk.Orientation.VERTICAL if self._screen.vertical_mode else Gtk.Orientation.HORIZONTAL
        )
        inside_box = Gtk.Box(orientation=orientation, vexpand=True)
        inside_box.set_spacing(8)

        if self._screen.vertical_mode:
            width = self._screen.width * 0.9
            height = (
                self._screen.height - self._gtk.dialog_buttons_height - self._gtk.font_size * 5
            ) * 0.45
        else:
            width = self._screen.width * 0.5
            height = self._screen.height - self._gtk.dialog_buttons_height - self._gtk.font_size * 6

        info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        main_box.pack_start(label,False,False,0)
        label.set_vexpand(False)
        label.set_margin_bottom(6)
        fileinfo_data = self._screen.files.get_file_info(filename)
        fileinfo_text = self.get_file_info_extended(fileinfo_data).rstrip()
        fileinfo = Gtk.Label(
            label=fileinfo_text,
            use_markup=True,
            ellipsize=Pango.EllipsizeMode.END,
        )
        info_box.pack_start(fileinfo, True, True, 0)

        if "job_id" in fileinfo_data:
            self._screen._ws.api.get_single_job_history(
                fileinfo_data["job_id"], self.set_last_duration, fileinfo, fileinfo_text
            )

        # Filament details table: wrap names, keep dialog buttons visible.
        from ks_includes.filament_details import build_table
        def information_card(child):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            card.get_style_context().add_class('d3-file-info-card')
            card.pack_start(child, False, True, 0)
            return card
        info_box.remove(fileinfo)
        info_box.set_spacing(8)
        info_box.pack_start(information_card(build_table(fileinfo_data)), False, True, 0)
        metadata_card = information_card(fileinfo)
        info_box.pack_start(metadata_card, False, True, 0)
        fileinfo.set_margin_top(0)
        fileinfo.set_ellipsize(Pango.EllipsizeMode.NONE)
        fileinfo.set_line_wrap(True)
        fileinfo.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        fileinfo.set_max_width_chars(36)
        fileinfo.set_xalign(0)
        info_box.set_child_packing(metadata_card, False, True, 0, Gtk.PackType.START)
        scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # Fit metadata to its content instead of reserving an empty lower area.
        info_box.show_all()
        if self._screen.vertical_mode:
            natural_height = info_box.get_preferred_height_for_width(int(self._screen.width - 24))[1]
            history_space = int(self._gtk.font_size * 1.6) if fileinfo_data.get("job_id") else 0
            info_height = natural_height
            height = max(self._gtk.font_size * 4, height - history_space)
        else:
            info_height = int(height)
        scroll.set_min_content_height(info_height)
        scroll.set_max_content_height(info_height)
        scroll.add(info_box)
        scroll.set_vexpand(not self._screen.vertical_mode)
        inside_box.pack_start(scroll, not self._screen.vertical_mode, True, 0)
        main_box.pack_start(inside_box, True, True, 0)
        from ks_includes.print_controls import text, install_style
        install_style()
        options_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        options_box.set_margin_top(8)
        mesh_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                           hexpand=True, valign=Gtk.Align.CENTER)
        mesh_row.get_style_context().add_class('d3-file-info-card')
        mesh_row.get_style_context().add_class('trial-sensor-pill')
        mesh_row.get_style_context().add_class('d3-file-mesh-card')
        mesh_row.set_margin_start(0)
        mesh_row.set_margin_end(0)
        language = self._screen._config.get_main_config().get('language', 'en')
        mesh_label = Gtk.Label(label=_('Bed Mesh') if language.startswith('ko') else _('Bed Mesh'),
                               xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        mesh_label.set_max_width_chars(25)
        mesh_row.pack_start(mesh_label, True, True, 0)
        mesh_switch = Gtk.Switch(active=True, halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        mesh_row.pack_end(mesh_switch, False, False, 0)
        options_box.pack_start(mesh_row, False, False, 0)
        main_box.pack_end(options_box, False, False, 0)
        # Fit the real metadata, including asynchronously returned last duration.
        # Keep thumbnail dimensions fixed; compact text only when needed.
        def fit_info():
            if not self._screen.vertical_mode:
                return
            main_box.show_all()
            available_width = int(self._screen.width - 24)
            image_height = max(self._gtk.font_size * 4, height - 52)
            budget = int(self._screen.height - self._gtk.dialog_buttons_height - image_height
                         - label.get_preferred_height_for_width(available_width)[1]
                         - options_box.get_preferred_height_for_width(available_width)[1] - 48)
            def labels(widget):
                if isinstance(widget, Gtk.Label):
                    yield widget
                elif isinstance(widget, Gtk.Container):
                    for child in widget.get_children():
                        yield from labels(child)
            if not hasattr(fileinfo, '_original_attributes'):
                fileinfo._original_attributes = [(item, item.get_attributes().copy()
                    if item.get_attributes() is not None else Pango.AttrList()) for item in labels(info_box)]
            for scale in (1.0, .95, .9, .85, .8):
                for item, original in fileinfo._original_attributes:
                    attributes = original.copy()
                    attributes.insert(Pango.attr_scale_new(scale))
                    item.set_attributes(attributes)
                natural = info_box.get_preferred_height_for_width(available_width)[1]
                if natural <= budget:
                    break
            scroll.set_min_content_height(0)
            scroll.set_max_content_height(natural)
            scroll.set_min_content_height(natural)
        fileinfo._preprint_fit = fit_info
        fit_info()
        dialog = self._gtk.Dialog(
            f"{action} {filename}", buttons, main_box, self.confirm_print_response, filename
        )
        dialog.print_mesh_switch = mesh_switch

        self.load_image_async(
            filename,
            width,
            max(self._gtk.font_size * 4, height - 52),
            callback=lambda p: self._add_print_image(p, inside_box, filename),
        )

    def _add_print_image(self, pixbuf, inside_box, filename):
        if not inside_box.get_parent():
            return
        if pixbuf is None:
            return
        image = Gtk.Image.new_from_pixbuf(pixbuf)
        image_button = self._gtk.Button()
        image_button.set_image(image)
        image_button.connect("clicked", self.show_fullscreen_thumbnail, filename)
        inside_box.pack_start(image_button, True, True, 0)
        inside_box.reorder_child(image_button, 0)
        image_button.show_all()

    def confirm_print_response(self, dialog, response_id, filename):
        mesh_enabled = dialog.print_mesh_switch.get_active() if hasattr(dialog, "print_mesh_switch") else True
        self._gtk.remove_dialog(dialog)
        if response_id == Gtk.ResponseType.CANCEL:
            return
        elif response_id == Gtk.ResponseType.OK:
            logging.info(f"Starting print: {filename}")
            if getattr(self, '_start_request', None):
                return
            socket = self._screen._ws
            token = self._start_request = object()

            def finish(result=None, *args):
                if self._start_request is not token:
                    return False
                self._start_request = None
                if (not isinstance(result, dict) or 'error' in result
                        or result.get('result') not in ('ok', True)):
                    self._screen.show_popup_message(_('Print start not confirmed. Check printer status before retrying.'))
                return False

            submitted = False

            def mesh_selected(result, *args):
                nonlocal submitted
                if self._start_request is not token or submitted:
                    return False
                if (socket is not self._screen._ws or not socket.connected
                        or not isinstance(result, dict) or 'error' in result or result.get('result') != 'ok'):
                    return finish()
                try:
                    submitted = True
                    if socket.api.print_start(filename, finish) is False:
                        return finish()
                except Exception:
                    return finish()
                return False

            GLib.timeout_add_seconds(30, finish)
            try:
                if not socket.connected or not socket.send_method('printer.gcode.script',
                        {'script': 'SCREEN_MESH_SELECT ENABLE=%d' % mesh_enabled + mesh_language(self._screen, mesh_enabled)}, mesh_selected):
                    finish()
            except Exception:
                finish()
        elif response_id == Gtk.ResponseType.REJECT:
            self.confirm_delete_file(None, f"gcodes/{filename}")

    def get_info_str(self, item, path):
        if 'filename' in item:
            from ks_includes.filament_details import as_list
            data=self._screen.files.get_file_info(path) or {}
            def number(value):
                try:return float(value)
                except (ValueError,TypeError):return None
            weights=[number(v) for v in as_list(data.get('filament_weights'))]
            used=[f'T{i+1}' for i,v in enumerate(weights) if v is not None and v>0]
            weight=number(data.get('filament_weight_total'))
            if weight is None and any(v is not None for v in weights):weight=sum(v or 0 for v in weights)
            length=number(data.get('filament_total'))
            duration=data.get('estimated_time')
            lang = self._config.get_main_config().get("language", "en")[:2]
            titles = {
                "ko": ("사용 툴", "출력 시간", "사용량", "길이"),
                "jp": ("ツール", "印刷時間", "使用量", "長さ"),
                "zh": ("工具", "打印时间", "用量", "长度"),
                "es": ("Cabezal", "Tiempo", "Consumo", "Longitud"),
                "en": ("Tools", "Print time", "Usage", "Length"),
            }
            labels = titles.get("jp" if lang == "ja" else lang, titles["en"])
            return '\n'.join((
                labels[0]+'  '+(', '.join(used) if used else '—'),
                labels[1]+'  '+(self.format_time(duration) if isinstance(duration,(int,float)) else '—'),
                labels[2]+'  '+(f'{weight:g} g' if weight is not None else '—'),
                labels[3]+'  '+(f'{length/1000:.1f} m' if length is not None else '—')))
        info = ""
        if "modified" in item:
            info += _("Modified")
            if self.time_24:
                info += f":<b> {datetime.fromtimestamp(item['modified']):%Y/%m/%d %H:%M}</b>\n"
            else:
                info += f":<b> {datetime.fromtimestamp(item['modified']):%Y/%m/%d %I:%M %p}</b>\n"
        if "size" in item:
            info += _("Size") + f": <b>{self.format_size(item['size'])}</b>\n"
        if "filename" in item:
            info += self.get_file_info(path)
        return info

    def get_file_info(self, path):
        fileinfo = self._screen.files.get_file_info(path)
        if "estimated_time" in fileinfo:
            return _("Estimated Time") + f": <b>{self.format_time(fileinfo['estimated_time'])}</b>"
        return ""

    def get_file_info_extended(self, fileinfo):
        info = ""
        if "layer_height" in fileinfo:
            info += _("Layer Height") + f": <b>{fileinfo['layer_height']}</b> " + _("mm") + "\n"
        if "slicer" in fileinfo:
            info += (
                _("Slicer") + f": <b>{fileinfo['slicer']} "
                f"{fileinfo['slicer_version'] if 'slicer_version' in fileinfo else ''}</b>\n"
            )
        if "size" in fileinfo:
            info += _("Size") + f": <b>{self.format_size(fileinfo['size'])}</b>\n"
        if "estimated_time" in fileinfo:
            info += (
                _("Estimated Time") + f": <b>{self.format_time(fileinfo['estimated_time'])}</b>\n"
            )
        return info

    def set_last_duration(self, data, method, params, label, fileinfo_text):
        if "error" in data or "result" not in data:
            return
        job = data["result"].get("job")
        if job and job.get("status") == "completed":
            duration = job.get("print_duration")
            if duration:
                label.set_markup(
                    fileinfo_text.rstrip() + "\n"
                    + _("\nLast Duration").strip()
                    + f": <b>{self.format_time(duration)}</b>"
                )
                if hasattr(label, '_preprint_fit'):
                    label._preprint_fit()

    def load_files(self, result, method, params):
        start = datetime.now()
        self.set_loading(True)
        if not result.get("result") or not isinstance(result["result"], dict):
            logging.info(result)
            self.set_loading(False)
            return

        items = [*result["result"]["dirs"], *result["result"]["files"]]
        total = len(items)

        if total == 0:
            self.set_loading(False)
            return

        for item in items:
            fbchild = self.create_item(item)
            if fbchild is not None:
                self.flowbox.add(fbchild)

        self.set_sort()
        self.set_loading(False)
        elapsed = (datetime.now() - start).total_seconds()
        logging.info(f"Loaded {total} items in {elapsed:.3f} seconds")

    def delete_from_list(self, path):
        logging.info(f"deleting {path}")
        for item in self.flowbox.get_children():
            if item.get_path() in {path, f"gcodes/{path}"}:
                logging.info("found removing")
                self.flowbox.remove(item)
                return True

    def add_item_from_callback(self, action, data):
        item = data["item"]
        if "source_item" in data:
            self.delete_from_list(data["source_item"]["path"])
        else:
            self.delete_from_list(item["path"])
        path = os.path.join("gcodes", item["path"])
        if self.cur_directory != os.path.dirname(path):
            return
        if action in {"create_dir", "move_dir"}:
            item.update({"path": path, "dirname": os.path.split(item["path"])[1]})
        else:
            item.update({"path": path, "filename": os.path.split(item["path"])[1]})
        fbchild = self.create_item(item)
        if fbchild:
            self.flowbox.add(fbchild)
            self.flowbox.invalidate_sort()
            self.flowbox.show_all()

    def _callback(self, action, data):
        logging.info(f"{action}: {data}")
        if action in {"create_dir", "create_file"}:
            self.add_item_from_callback(action, data)
        elif action == "delete_file":
            self.delete_from_list(data["item"]["path"])
        elif action == "delete_dir":
            self.delete_from_list(os.path.join("gcodes", data["item"]["path"]))
        elif action in {"modify_file", "move_file", "move_dir"}:
            if "path" in data["item"] and data["item"]["path"].startswith("gcodes/"):
                data["item"]["path"] = data["item"]["path"][7:]
            self.add_item_from_callback(action, data)

    def _refresh_files(self, *args):
        self.recovery_files.refresh()
        logging.info("Refreshing")
        self.set_loading(True)
        for child in self.flowbox.get_children():
            self.flowbox.remove(child)
        self._screen._ws.api.get_dir_info(self.load_files, self.cur_directory)

    def set_loading(self, loading):
        self.loading = loading
        if not loading and hasattr(self,"design3_files"):
            GLib.idle_add(self.design3_files.refresh)
        for child in self.headerbox.get_children():
            child.set_sensitive(not loading)
        self._gtk.Button_busy(self.refresh, loading)
        if loading:
            self.labels["path"].set_text(self.loading_msg)
            self.labels["path"].show()
            return
        self.show_path()
        self.content.show_all()

    def show_rename(self, widget, fullpath):
        self.source = fullpath
        logging.info(self.source)

        for child in self.content.get_children():
            self.content.remove(child)

        if not fullpath.startswith("gcodes/"):
            fullpath = f"gcodes/{fullpath}"

        if "rename_file" not in self.labels:
            self._create_rename_box(fullpath)
        self.content.add(self.labels["rename_file"])
        self.content.show_all()
        self.labels["new_name"].set_text(fullpath[7:])
        self.labels["new_name"].grab_focus_without_selecting()
        self.showing_rename = True

    def _create_rename_box(self, fullpath):
        lbl = Gtk.Label(label=_("Rename/Move:"), halign=Gtk.Align.START, hexpand=False)
        self.labels["new_name"] = Gtk.Entry(text=fullpath, hexpand=True)
        self.labels["new_name"].connect("activate", self.rename)
        self.labels["new_name"].connect("touch-event", self._screen.show_keyboard)
        self.labels["new_name"].connect("button-press-event", self._screen.show_keyboard)

        save = self._gtk.Button("complete", _("Save"), "color3")
        save.set_hexpand(False)
        save.connect("clicked", self.rename)

        box = Gtk.Box()
        box.pack_start(self.labels["new_name"], True, True, 5)
        box.pack_start(save, False, False, 5)

        self.labels["rename_file"] = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=5,
            hexpand=True,
            vexpand=True,
            valign=Gtk.Align.CENTER,
        )
        self.labels["rename_file"].pack_start(lbl, True, True, 5)
        self.labels["rename_file"].pack_start(box, True, True, 5)

    def hide_rename(self):
        self._screen.remove_keyboard()
        for child in self.content.get_children():
            self.content.remove(child)
        self.content.add(self.main)
        self.content.show()
        self.showing_rename = False

    def rename(self, widget):
        params = {"source": self.source, "dest": f"gcodes/{self.labels['new_name'].get_text()}"}
        self._screen._send_action(widget, "server.files.move", params)
        self.back()

    def show_fullscreen_thumbnail(self, widget, filename):
        width = self._screen.width * 0.9
        height = self._screen.height * 0.75
        self.load_image_async(
            filename,
            width,
            height,
            callback=lambda p: self._show_fullscreen_dialog(p, filename, width, height),
        )

    def _show_fullscreen_dialog(self, pixbuf, filename, width, height):
        if not self.content.get_parent():
            return
        if pixbuf is None:
            return
        image = Gtk.Image.new_from_pixbuf(pixbuf)
        image.set_vexpand(True)
        self._gtk.Dialog(filename, None, image, self.close_fullscreen_thumbnail)

    def close_fullscreen_thumbnail(self, dialog, response_id):
        self._gtk.remove_dialog(dialog)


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
