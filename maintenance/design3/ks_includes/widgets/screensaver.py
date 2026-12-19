import logging

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk


from datetime import datetime
import math
import cairo
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo

WORDS = {
    'ko': ('대기 중','출력 중','출력 중단','출력 일시정지','출력 완료','상태 확인 필요','화면을 터치해 주세요'),
    'en': ('Standby','Printing','Print stopped','Print paused','Print complete','Check printer','Tap to wake'),
    'ja': ('待機中','印刷中','印刷停止','印刷一時停止中','印刷完了','状態を確認してください','画面をタッチしてください'),
    'zh': ('待机中','打印中','打印已停止','打印已暂停','打印完成','请检查打印机','轻触屏幕唤醒'),
    'es': ('En espera','Imprimiendo','Impresión detenida','Impresión en pausa','Impresión finalizada','Revisar impresora','Toca la pantalla para activarla'),
}


def date_label(now, lang):
    m,d,w=now.month,now.day,now.weekday()
    if lang=='ko':return f"{m}월 {d}일 {'월화수목금토일'[w]}요일"
    if lang=='ja':return f"{m}月{d}日（{'月火水木金土日'[w]}）"
    if lang=='zh':return f"{m}月{d}日 星期{'一二三四五六日'[w]}"
    if lang=='es':
        day='Lunes Martes Miércoles Jueves Viernes Sábado Domingo'.split()[w]
        month='enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split()[m-1]
        return f'{day}, {d} de {month}'
    day='Monday Tuesday Wednesday Thursday Friday Saturday Sunday'.split()[w]
    month='January February March April May June July August September October November December'.split()[m-1]
    return f'{day}, {month} {d}'


def status_index(printer):
    state=getattr(printer,'state',None)
    if state not in ('ready','printing','paused'):return 5
    job=printer.get_stat('print_stats','state')
    return {'printing':1,'cancelled':2,'canceled':2,'error':2,'paused':3,'complete':4,'standby':0}.get(job,{'printing':1,'paused':3}.get(state,5))


def dim(rgb):
    return tuple(channel * .85 for channel in rgb)


def display_status(screen):
    printer = screen.printer
    state = status_index(printer)
    if state not in (1, 2, 3):
        return state, None
    last = getattr(screen.screensaver, 'print_percent', None)
    if last is None:
        raw = printer.get_stat('virtual_sdcard','progress')
        if type(raw) in (int,float) and 0 <= raw <= 1 and (state != 2 or raw > 0):
            last = int(raw * 100)
    return state, last


def paint(cr,now,lang,state,percent=None):
    words=WORDS[lang]
    bg=cairo.RadialGradient(240,332,0,240,332,380)
    bg.add_color_stop_rgb(0,*dim((.082,.09,.102)))
    bg.add_color_stop_rgb(1,*dim((.035,.039,.043)))
    cr.set_source(bg)
    cr.paint()
    gap=15
    def text(value,y,size,color,offset=0,bold=False,limit=420,suffix=None,align_caps=False):
        layout=PangoCairo.create_layout(cr)
        font=Pango.FontDescription('Sans')
        if bold:font.set_weight(Pango.Weight.BOLD)
        while True:
            font.set_absolute_size(size*Pango.SCALE)
            layout.set_font_description(font)
            parts=[]
            width=0
            for part in ([value,suffix] if suffix else [value]):
                layout.set_text(part,-1)
                rect=layout.get_pixel_extents()[0]
                parts.append((part,rect))
                width+=rect.width
            if suffix:width+=gap
            if width<=limit or size<=12:break
            size-=1
        x=left=round(240+offset-width/2)
        cr.set_source_rgb(*dim(color))
        if align_caps:
            # Keep the same baseline for accents, descenders and percentages.
            layout.set_text('H',-1)
            cap=layout.get_pixel_extents()[0]
        for part,rect in parts:
            layout.set_text(part,-1)
            ref=cap if align_caps else rect
            cr.move_to(left-rect.x,round(y-ref.height/2)-ref.y)
            PangoCairo.show_layout(cr,layout)
            left+=rect.width+gap
        return x
    for i in range(60):
        cr.save()
        cr.translate(240,332)
        cr.rotate(i*math.pi/30)
        cr.set_source_rgb(*dim((.95,.96,.98) if i==now.second else (.28,.30,.32) if i%5 else (.65,.68,.71)))
        cr.set_line_width(2 if i%5 else 3)
        cr.move_to(0,-204);cr.line_to(0,-195 if i%5 else -185)
        cr.stroke()
        cr.restore()
    text(now.strftime('%H:%M'),307,90,(.95,.96,.97),limit=312)
    text(date_label(now,lang),391,20,(.74,.76,.79),limit=288)
    title = words[state]
    suffix=f'{percent}%' if percent is not None else None
    icon_left,icon_right={1:(7,10),2:(8,8),3:(8,8)}.get(state,(7,7))
    offset=(icon_left+icon_right+gap)/2
    x=text(title,605,25,(.91,.92,.94),offset,True,382,suffix,
           align_caps=lang in ('en','es'))-gap-icon_right
    color=((.51,.86,.69),(.51,.75,1),(1,.53,.5),(1,.76,.42),(.51,.86,.69),(1,.76,.42))[state]
    cr.set_source_rgb(*dim(color))
    cr.new_path()
    if state==1:
        cr.move_to(x-7,595);cr.line_to(x+10,605);cr.line_to(x-7,615);cr.close_path()
    elif state==2:cr.rectangle(x-8,597,16,16)
    elif state==3:
        cr.rectangle(x-8,596,6,18);cr.rectangle(x+2,596,6,18)
    else:cr.arc(x,605,7,0,math.tau)
    cr.fill()
    grey=(.63,.65,.68)
    x=text(words[6],728,18,grey,17,limit=380)-33
    cr.save()
    cr.new_path()
    cr.translate(x,714)
    cr.set_line_width(1.6)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.arc(12,8,6,2.65,6.77)
    cr.stroke()
    cr.move_to(10,17);cr.line_to(10,8);cr.arc(12,8,2,math.pi,math.tau)
    for point in [(14,14),(21,17),(20,26),(10,26),(3,18),(5,15),(10,19)]:
        cr.line_to(*point)
    cr.stroke()
    cr.restore()



class ScreenSaver:
    def draw_clock(self,widget,cr):
        lang=str(self.config.get_main_config().get('language','en')).lower()[:2]
        if lang=='jp':lang='ja'
        if lang not in WORDS:lang='en'
        cr.save()
        cr.scale(widget.get_allocated_width()/480, widget.get_allocated_height()/800)
        paint(cr,datetime.now(),lang,*display_status(self.screen))
        cr.restore()
        return True

    def refresh_clock(self,widget):
        if self.blackbox is None:return False
        widget.queue_draw()
        return True

    def __init__(self, screen):
        self.screen = screen
        self.printer = screen.printer
        self.config = screen._config
        # The clock needs the software timeout rather than DPMS display power-off.
        self.config.set("main", "use_dpms", False)
        self.print_percent = None
        self.screensaver_timeout = None
        self.blackbox = None
        self.clock_timer = None
        self.delayed = None
        self.delayed_seconds = screen._config.get_main_config().getint("screensaver_wake_delay", 1)

    @property
    def is_showing(self):
        return self.blackbox is not None

    def fault_active(self):
        printer = getattr(self.screen, 'printer', None)
        if getattr(printer, 'state', None) in ('error', 'shutdown', 'disconnected'):
            return True
        data = getattr(printer, 'data', None)
        if not isinstance(data, dict):
            return False
        return ((data.get('print_stats') or {}).get('state') == 'error'
                or (data.get('fast_cancel') or {}).get('phase') == 'dock_sensor_hold')

    def reset_timeout(self, *args):
        if self.screensaver_timeout is not None:
            GLib.source_remove(self.screensaver_timeout)
            self.screensaver_timeout = None
        if self.fault_active():
            return
        if self.printer and self.printer.state in ("printing", "paused"):
            use_screensaver = self.config.get_main_config().get("screen_blanking_printing") != "off"
        else:
            use_screensaver = self.config.get_main_config().get("screen_blanking") != "off"
        if use_screensaver:
            self.screensaver_timeout = GLib.timeout_add_seconds(
                self.screen.blanking_time, self.show
            )

    def show(self):
        if self.fault_active():
            self.reset_timeout()
            return False
        self.screen.uninhibit_idle()
        if self.is_showing:
            logging.debug("Screensaver active")
            return
        logging.debug("Showing Screensaver")
        if self.screensaver_timeout is not None:
            GLib.source_remove(self.screensaver_timeout)
            self.screensaver_timeout = None
        if self.screen.blanking_time == 0:
            return False
        self.screen.remove_keyboard()
        self.screen.close_popup_message()
        for dialog in self.screen.dialogs:
            logging.debug("Hiding dialog")
            dialog.hide()

        close = Gtk.Button()
        style=Gtk.CssProvider()
        style.load_from_data(b"button {margin:0;padding:0;border:0;box-shadow:none;background:#090a0b;}")
        close.get_style_context().add_provider(style,Gtk.STYLE_PROVIDER_PRIORITY_USER+10)
        face=Gtk.DrawingArea(hexpand=True,vexpand=True)
        face.connect("draw",self.draw_clock)
        close.add(face)
        self.clock_timer=GLib.timeout_add_seconds(1,self.refresh_clock,face)
        close.connect("clicked", self.close)

        box = Gtk.Box(
            halign=Gtk.Align.CENTER,
            width_request=self.screen.width,
            height_request=self.screen.height,
        )
        box.pack_start(close, True, True, 0)
        box.get_style_context().add_class("screensaver")
        self.blackbox = box
        for child in self.screen.overlay.get_children():
            child.hide()
        self.screen.overlay.add(self.blackbox)

        # Avoid leaving a cursor-handle
        close.grab_focus()
        self.screen.gtk.set_cursor(False, window=self.screen.get_window())

        self.blackbox.show_all()
        self.screen.power_devices(
            None, self.config.get_main_config().get("screen_off_devices", ""), on=False
        )
        return False

    def close(self, widget=None):
        if not self.is_showing:
            return False
        logging.debug("Closing Screensaver")
        if self.screen.use_dpms:
            self.screen.wake_screen()
        self.screen.gtk.set_cursor(self.screen.show_cursor, window=self.screen.get_window())
        self.screen.power_devices(
            None, self.config.get_main_config().get("screen_on_devices", ""), on=True
        )
        # Screens take a couple of seconds to wake, prevent mistouches during that period
        if self.delayed is None:
            self.delayed = GLib.timeout_add_seconds(self.delayed_seconds, self.delayed_wake)
        return False

    def delayed_wake(self):
        self.reset_timeout()
        self.screen.inhibit_idle()
        if self.delayed is not None:
            GLib.source_remove(self.delayed)
            self.delayed = None
        if not self.is_showing:
            return False
        if self.clock_timer is not None:
            GLib.source_remove(self.clock_timer)
            self.clock_timer=None
        self.screen.overlay.remove(self.blackbox)
        self.blackbox = None
        logging.debug("Closed Screensaver")
        for child in self.screen.overlay.get_children():
            child.show()
        for dialog in self.screen.dialogs:
            logging.info(f"Restoring Dialog {dialog}")
            dialog.show()
        self.screen.lock_screen.relock()
        return False

    def set_wake_delay(self, time):
        self.delayed_seconds = int(time)
        logging.debug(f"Screensaver Wake delay set to {time}")
