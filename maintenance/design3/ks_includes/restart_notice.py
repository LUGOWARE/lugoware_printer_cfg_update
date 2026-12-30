"""Display only the scheduled screen restart notice; never issue printer commands."""
import json
import logging
import socket
import math
import time
from pathlib import Path
from gi.repository import GLib, GObject, Gdk, Gtk

ROOT = Path('/run/lugoware-screen-restart')


def phase(deadline, now):
    left = deadline - now
    if 50 < left <= 60:
        return 'notice', 60
    if 0 < left <= 5:
        return 'countdown', math.ceil(left)
    return None


class Activity:
    def __init__(self, screen):
        self.screen = screen
        self.last = time.monotonic()
        self.down = set()
        self.blocked = None
        self.popup = None
        self.key = None
        self.hook = GObject.add_emission_hook(Gtk.Widget, 'event', self.event)

    def event(self, widget, event, *args):
        t = event.type
        types = Gdk.EventType
        if t in (types.BUTTON_PRESS, types.BUTTON_RELEASE, types.KEY_PRESS, types.KEY_RELEASE,
                 types.TOUCH_BEGIN, types.TOUCH_END, types.TOUCH_CANCEL, types.TOUCH_UPDATE,
                 types.SCROLL, types.GRAB_BROKEN):
            self.last = time.monotonic()
            if t in (types.BUTTON_PRESS, types.KEY_PRESS, types.TOUCH_BEGIN):
                self.down.add(t)
            elif t == types.BUTTON_RELEASE:
                self.down.discard(types.BUTTON_PRESS)
            elif t == types.KEY_RELEASE:
                self.down.discard(types.KEY_PRESS)
            elif t in (types.TOUCH_CANCEL, types.TOUCH_END):
                self.down.discard(types.TOUCH_BEGIN)
            elif t == types.GRAB_BROKEN:
                self.down.clear()
        return True  # retain the hook, never consume the event

    def ready(self, mode):
        s = self.screen
        panels = s._cur_panels
        return (self.hook and not self.down and time.monotonic()-self.last >= 10
                and s._ws and s._ws.connected and panels
                and panels[-1] in (('job_status',) if mode == 'printing' else ('main_menu', 'job_status'))
                and not s.dialogs and s.keyboard is None and s.lock_screen.lock_box is None
                and getattr(getattr(s, 'trial_touch_lock', None), 'layer', None) is None
                and not getattr(s, '_lugo_cancel_pending', False)
                and (s.popup_message is None or s.popup_message is self.popup)
                and Gtk.grab_get_current() is None
                and not any(w is not s and w.get_visible() and w.get_window_type() == Gtk.WindowType.TOPLEVEL
                            for w in Gtk.Window.list_toplevels()))

    def show(self, key, current):
        if key == self.key:
            return
        self.key = key
        s = self.screen
        if current is None:
            if self.popup is not None and s.popup_message is self.popup:
                s.close_popup_message()
            self.popup = None
            return
        from ks_includes.lugo_i18n import translate_text
        if current[0] == 'notice':
            message = translate_text('Screen restarts in one minute.')
        else:
            message = translate_text('Screen restart countdown: {seconds}').format(seconds=current[1])
        s.show_popup_message(message, 1)
        self.popup = s.popup_message

    def tick(self):
        try:
            data = json.loads((ROOT/'notice.json').read_text())
            end = data['deadline']
            now = time.time()
            if (self.blocked == end or not end-60 <= now < end+1
                    or not self.ready(data['mode'])):
                self.blocked = end
                self.show(None, None)
                return True
            current = phase(end, now)
            self.show((end, current), current)
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                sock.sendto(('%d:%.6f' % (end, time.monotonic())).encode(), str(ROOT/'ui.sock'))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.show(None, None)
        return True


def install(screen):
    if getattr(screen, '_restart_activity', None) is not None:
        return
    try:
        screen._restart_activity = Activity(screen)
        GLib.timeout_add(100, screen._restart_activity.tick)
    except Exception:
        logging.exception('Screen restart activity monitor unavailable')
