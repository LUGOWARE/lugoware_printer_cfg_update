from datetime import datetime
from pathlib import Path
from time import monotonic
from gi.repository import Gtk, GLib, Gdk, Pango
from ks_includes.KlippyGtk import find_widget

def center_nav_icon(button):
    if button.get_name() not in ('d3-home','d3-light','d3-network','d3-settings'):
        return
    button.set_image_position(Gtk.PositionType.LEFT)
    button.set_alignment(.5,.5)
    label=find_widget(button,Gtk.Label)
    if label is not None:
        label.set_no_show_all(True)
        label.hide()

class LedFeedback:
    """Keep a stable image widget while reconciling optimistic feedback."""
    def __init__(self, panel, button):
        self.panel = panel
        self.button = button
        self.image = button.get_image()
        self.pixbufs = {lit: panel._gtk.Image(icon,30,30).get_pixbuf()
                       for lit,icon in ((True,'d3-light'),(False,'light-outline'))}
        self.shown = None
        self.pending = None
        self.serial = 0
        self.sync()

    def show(self, lit):
        image = self.button.get_image()
        if image != self.image:
            self.image = image
            self.shown = None
        if self.shown != lit:
            self.image.set_from_pixbuf(self.pixbufs[lit])
            self.shown = lit

    def actual(self):
        return bool(self.panel._printer and self.panel._printer.get_stat('output_pin chamber_led','value'))

    def sync(self):
        actual = self.actual()
        if self.pending is not None:
            desired, deadline = self.pending
            if actual != desired and monotonic() < deadline:
                return
            self.pending = None
        self.show(actual)

    def click(self, widget):
        if self.panel._printer is None:
            return
        if 'TOGGLE_CHAMBER_LED' not in self.panel._printer.available_commands:
            self.panel._screen.show_panel('led')
            return
        # Do not queue duplicate toggles before the previous state is confirmed.
        if self.pending is not None:
            self.sync()
            if self.pending is not None:
                return
        self.serial += 1
        serial = self.serial
        desired = not self.actual()
        self.pending = (desired, monotonic() + 3)
        self.show(desired)
        def response(result, *args):
            if serial != self.serial:
                return False
            if 'error' in result:
                self.pending = None
                self.sync()
                error = result['error']
                self.panel._screen.show_popup_message(str(error.get('message',error) if isinstance(error,dict) else error))
            return False
        try:
            sent = self.panel._screen._ws.send_method('printer.gcode.script',
                {'script':'TOGGLE_CHAMBER_LED'}, response)
        except Exception as error:
            response({'error':str(error)})
            return
        if not sent:
            response({'error':_('Printer is not connected')})

def refresh_language(panel):
    language=panel._config.get_main_config().get('language','en')
    if getattr(panel,'_d3_sidebar_language',None)==language:return
    panel._d3_sidebar_language=language
    from ks_includes.lugo_layout import format_button
    labels=[(panel.control['home'],'Home screen'),(panel.control['shortcut'],'Screen notifications'),
            (panel.control['shutdown'],'Power'),(panel.control['estop'],'Emergency Stop'),
            (panel.control['printer_select'],'Printer')]
    for key,text in [('network','Network'),('design3_hub','Settings')]:
        if key in getattr(panel,'design3_nav',{}):labels.append((panel.design3_nav[key],text))
    short={
        'ko':['홈','알림','전원','긴급정지','프린터','네트워크','설정'],
        'en':['Home','Alerts','Power','E-stop','Printer','Network','Settings'],
        'jp':['ホーム','通知','電源','緊急停止','プリンタ','通信','設定'],
        'zh_CN':['主页','通知','电源','急停','打印机','网络','设置'],
        'es':['Inicio','Avisos','Apagar','Parar','Equipo','Red','Ajustes'],
    }.get(language)
    for index,(button,text) in enumerate(labels):
        icon_only=button is panel.control['home'] or button in [panel.design3_nav.get('network'),panel.design3_nav.get('design3_hub')]
        button.set_label('' if icon_only else (short[index] if short else _(text)))
        button.set_tooltip_text(None if icon_only else _(text))
        if icon_only:center_nav_icon(button)
        label=find_widget(button,Gtk.Label)
        if label is None:continue
        label.set_attributes(None);label.set_line_wrap(False);label.set_lines(1)
        label.set_width_chars(1);label.set_max_width_chars(8);label.set_ellipsize(Pango.EllipsizeMode.END)



def remember_header_space(panel):
    if not getattr(panel, '_d3_auxiliary_header', False):
        return
    if not panel.control['item_box'].get_children():
        return
    widths = (panel.control['item_box'].get_allocated_width(),
              panel.control['time_box'].get_allocated_width())
    if min(widths) <= 1 or widths == getattr(panel, '_d3_header_widths', None):
        return
    panel._d3_header_widths = widths
    try:
        import json
        path = Path.home()/'.cache/KlipperScreen/design3-header.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'widths': widths, 'screen_width': panel._screen.width}))
    except OSError:
        pass


def preserve_header_space(panel):
    remember_header_space(panel)
    if getattr(panel, '_d3_auxiliary_header', False):
        widths = getattr(panel, '_d3_header_widths', (132, 50))
        panel.control['item_box'].set_size_request(widths[0], -1)
        panel.control['time_box'].set_size_request(widths[1], -1)


def configure_header(panel):
    """Give both auxiliary profiles room for three temperatures at unchanged font size."""
    if not hasattr(panel, '_d3_header_boot_aux'):
        panel._d3_header_boot_aux = False
        try:
            import json
            profile = json.loads((Path.home()/'.local/share/lugoware/variant.json').read_text())
            panel._d3_header_boot_aux = profile.get('variant') in ('toolhead', 'toolhead_single')
            cache = json.loads((Path.home()/'.cache/KlipperScreen/design3-header.json').read_text())
            widths = cache.get('widths', [])
            if (cache.get('screen_width') == panel._screen.width and len(widths) == 2
                    and all(isinstance(w, int) and 1 < w < panel._screen.width for w in widths)):
                panel._d3_header_widths = tuple(widths)
        except (OSError, ValueError, TypeError):
            pass
    configured = bool(panel._printer and panel._printer.get_config_section('extruder'))
    auxiliary = (bool(panel._printer.get_config_section('heater_generic Toolhead')) if configured
                 else getattr(panel, '_d3_auxiliary_header', panel._d3_header_boot_aux))
    if auxiliary:
        populated = bool(panel.control['item_box'].get_children())
        widths = getattr(panel, '_d3_header_widths', (132, 50))
        panel.control['item_box'].set_size_request(-1 if populated else widths[0], -1)
        panel.control['time_box'].set_size_request(-1 if populated else widths[1], -1)
    if auxiliary:
        label = panel.titlebar_labels.get('heater_generic Toolhead')
        if label is not None:
            value = panel._printer.get_stat('heater_generic Toolhead', 'temperature')
            label.set_text('—' if value is None else f'{value:.0f}°')
    for device, label in panel.titlebar_labels.items():
        if auxiliary and isinstance(label, Gtk.Label):
            label.set_ellipsize(Pango.EllipsizeMode.NONE)
    previous = getattr(panel, '_d3_auxiliary_header', None)
    if auxiliary == previous:
        return
    panel._d3_auxiliary_header = auxiliary
    if not auxiliary and previous is None:
        return  # Preserve the standard model's existing layout.
    bar = panel.titlebar
    temperatures = panel.control['item_box']
    version_box = panel.control['time_box']
    bar.set_homogeneous(not auxiliary)
    bar.set_spacing(8 if auxiliary else 5)
    bar.set_margin_start(10 if auxiliary else 0)
    bar.set_margin_end(10 if auxiliary else 0)
    if not auxiliary:
        temperatures.set_size_request(-1, -1)
        version_box.set_size_request(-1, -1)
    panel.titlelbl.set_halign(Gtk.Align.FILL if auxiliary else Gtk.Align.CENTER)
    panel.titlelbl.set_xalign(.5)
    bar.set_child_packing(temperatures, False, True, 0, Gtk.PackType.START)
    bar.set_child_packing(panel.titlelbl, auxiliary, True, 0, Gtk.PackType.START)
    bar.set_child_packing(version_box, False, True, 0, Gtk.PackType.START)
    version_box.set_child_packing(panel.control['time'], True, True,
                                  0 if auxiliary else 10, Gtk.PackType.END)

def install(panel):
    css=Gtk.CssProvider()
    css.load_from_path(str(Path(__file__).resolve().parent.parent/'styles'/'design3.css'))
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_USER+60)
    bar=panel.action_bar
    bar.get_style_context().add_class('design3-sidebar')
    bar.set_spacing(8)
    # Reparent connected navigation controls; their original callbacks are retained.
    children=list(bar.get_children())
    for child in children:bar.remove(child)
    panel.design3_nav={}
    def style(button,label,icon):
        icon_only=icon in ('d3-home','d3-light','d3-network','d3-settings')
        button.set_label('' if icon_only else label);button.set_name(icon)
        button.set_image(panel._gtk.Image(icon,30 if icon_only else 24,30 if icon_only else 24))
        button.set_image_position(Gtk.PositionType.TOP)
        button.set_always_show_image(True)
        button.set_size_request(50 if icon_only else 50,68 if icon_only else 64)
        button.set_hexpand(False);button.set_vexpand(False)
        button.set_halign(Gtk.Align.CENTER)
        button.set_margin_start(6);button.set_margin_end(6)
        button.set_tooltip_text(None if icon_only else label)
        from ks_includes.lugo_layout import format_button
        if not icon_only:
            format_button(button,1);find_widget(button,Gtk.Label).set_line_wrap(False);find_widget(button,Gtk.Label).set_max_width_chars(8)
        else:center_nav_icon(button)
        return button
    back=style(panel.control['back'],_('Back'),'back')
    back.set_no_show_all(True)
    bar.pack_start(back,False,False,0)
    home=style(panel.control['home'],_('Home screen'),'d3-home')
    bar.pack_start(home,False,False,0)
    for name,icon,target in [('LED','light','led'),(_('Network'),'network','network'),(_('Settings'),'settings','design3_hub')]:
        b=style(panel._gtk.Button(),name,'d3-'+icon)
        if target=='led':
            panel.design3_led=b
            panel.design3_led_feedback=LedFeedback(panel,b)
            b.connect('clicked',panel.design3_led_feedback.click)
        else:b.connect('clicked',lambda w,p=target:panel._screen.show_panel(p))
        b.connect('clicked',panel._screen.remove_keyboard)
        panel.design3_nav[target]=b
        bar.pack_start(b,False,False,0)
    panel.control['shortcut'].set_no_show_all(True)
    panel.control['shortcut'].hide()
    bar.pack_start(style(panel.control['printer_select'],_('Printer'),'shuffle'),False,False,0)
    space=Gtk.Box(vexpand=True)
    bar.pack_start(space,True,True,0)
    clock=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=5,vexpand=False)
    clock.set_size_request(-1,44)
    time_label=Gtk.Label();time_label.get_style_context().add_class('d3-clock-time')
    date_label=Gtk.Label();date_label.get_style_context().add_class('d3-clock-date')
    date_attrs=Pango.AttrList();date_attrs.insert(Pango.attr_letter_spacing_new(-512));date_label.set_attributes(date_attrs)
    clock.pack_start(time_label,False,False,0);clock.pack_start(date_label,False,False,0)
    bar.pack_start(clock,False,False,0)
    bar.pack_start(style(panel.control['shutdown'],_('Power'),'d3-shutdown'),False,False,0)
    bar.pack_start(style(panel.control['estop'],_('Emergency Stop'),'emergency'),False,False,0)
    bar.set_margin_top(8);bar.set_margin_bottom(8)
    panel.titlebar.get_style_context().add_class('d3-header')
    panel.titlebar.set_homogeneous(True)
    panel.control['item_box'].set_spacing(3)
    panel.titlebar.set_valign(Gtk.Align.FILL)
    panel.titlebar.set_size_request(-1,48)
    panel.control['item_box'].connect('size-allocate', lambda *args: remember_header_space(panel))
    # The route belongs below the status bar, as in the approved prototype.
    bar.remove(panel.control['back'])
    sub=Gtk.Box(spacing=12,vexpand=False)
    sub.get_style_context().add_class('d3-subheader')
    back=panel.control['back'];back.set_margin_start(0);back.set_margin_end(0)
    back.set_size_request(44,44);back.set_label('')
    back.set_image_position(Gtk.PositionType.LEFT)
    back.set_valign(Gtk.Align.CENTER)
    back.set_image(panel._gtk.Image('back',22,22))
    sub.pack_start(back,False,False,0)
    panel.d3_subtitle=Gtk.Label(xalign=0,hexpand=True)
    panel.d3_subtitle.set_width_chars(1)
    panel.d3_subtitle.set_max_width_chars(24)
    panel.d3_subtitle.set_line_wrap(True)
    panel.d3_subtitle.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    panel.d3_subtitle.set_lines(2)
    panel.d3_subtitle.set_ellipsize(Pango.EllipsizeMode.END)
    panel.d3_subtitle.get_style_context().add_class('d3-subtitle')
    sub.pack_start(panel.d3_subtitle,True,True,0)
    panel.d3_subheader=sub
    sub.set_no_show_all(True)
    panel.content.pack_start(sub,False,False,0)
    panel.control['time'].set_attributes(None)
    panel.titlelbl.set_attributes(None)
    def tick():
        now=datetime.now();time_label.set_text(now.strftime('%H:%M'));date_label.set_text(now.strftime('%y.%m.%d'))
        configure_header(panel)
        if panel._printer:
            panel.design3_led_feedback.sync()
        return True
    tick();GLib.timeout_add_seconds(1,tick)
