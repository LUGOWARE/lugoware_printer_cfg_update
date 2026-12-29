"""Display only. No commands, timers or printer state writes."""
import re

WORDS = {
    "ko": [
        "한국어",
        "안전 정지",
        "툴헤드 온도 급락",
        "급격한 온도 하락이 감지되어 툴헤드 가열을 중지했습니다.",
        "정지 당시 측정값",
        "현재 온도",
        "목표 온도",
        "원인 및 조치방법",
        "오류 원문 보기",
        "프린터 제어 재시작",
        "원인",
        "조치방법",
        "오류 원문",
        "서비스 요청 시 이 화면을 함께 보내주세요.",
        "닫기",
        "",
        "툴헤드 온도가 짧은 시간에 급격히 떨어졌습니다. 정확한 원인은 추가 확인이 필요합니다.",
        "툴헤드 온도 급상승",
        "툴헤드 온도가 급격히 올라 가열을 중지했습니다.",
        "미등록 오류",
        "정확한 원인을 확인할 수 없습니다. 오류 원문을 확인하세요.",
        "프린터 오류"
    ],
    "en": [
        "English",
        "Safety stop",
        "Toolhead temperature drop",
        "Heating stopped because the toolhead temperature fell rapidly.",
        "Readings at shutdown",
        "Current temperature",
        "Target temperature",
        "Cause and next steps",
        "View original error",
        "Restart printer control",
        "Cause",
        "What to do",
        "Original error",
        "Include this screen when contacting support.",
        "Close",
        "",
        "The toolhead temperature fell rapidly. This message alone does not identify the cause.",
        "Toolhead temperature rise",
        "Heating stopped because the toolhead temperature rose rapidly.",
        "Unrecognized error",
        "The cause is unknown. Check the original message.",
        "Printer error"
    ],
    "jp": [
        "日本語",
        "安全停止",
        "ツールヘッドの温度急低下",
        "急激な温度低下を検出したため、ツールヘッドの加熱を停止しました。",
        "停止時の測定値",
        "現在温度",
        "目標温度",
        "原因と対処方法",
        "エラー原文を表示",
        "プリンター制御を再起動",
        "原因",
        "対処方法",
        "エラー原文",
        "サポートにお問い合わせの際は、この画面もお送りください。",
        "閉じる",
        "",
        "ツールヘッドの温度が急激に低下しました。この記録だけでは原因を特定できません。",
        "ツールヘッドの温度急上昇",
        "ツールヘッドの温度が急上昇したため、加熱を停止しました。",
        "未登録のエラー",
        "原因を特定できません。エラー原文をご確認ください。",
        "プリンターエラー"
    ],
    "zh": [
        "简体中文",
        "安全停机",
        "工具头温度骤降",
        "检测到温度快速下降，已停止工具头加热。",
        "停机时的读数",
        "当前温度",
        "目标温度",
        "查看原因及处理方法",
        "查看原始错误信息",
        "重启打印机控制器",
        "原因",
        "处理方法",
        "原始错误信息",
        "联系技术支持时，请附上此画面。",
        "关闭",
        "",
        "工具头温度在短时间内快速下降。仅凭此记录无法确定具体原因。",
        "工具头温度骤升",
        "检测到工具头温度急剧升高，已停止加热。",
        "未知错误",
        "尚无法确定原因，请查看错误原文。",
        "打印机错误"
    ],
    "es": [
        "Español",
        "Parada de seguridad",
        "Caída de temperatura del cabezal",
        "Se detuvo el calentamiento al detectar una caída rápida de temperatura.",
        "Lecturas al detenerse",
        "Temperatura actual",
        "Temperatura objetivo",
        "Causa y pasos a seguir",
        "Ver error original",
        "Reiniciar control de impresora",
        "Causa",
        "Pasos a seguir",
        "Error original",
        "Incluye esta pantalla al contactar con el servicio técnico.",
        "Cerrar",
        "",
        "La temperatura del cabezal bajó rápidamente. El mensaje por sí solo no permite determinar la causa.",
        "Subida de temperatura del cabezal",
        "Se detuvo el calentamiento por una subida rápida de la temperatura del cabezal.",
        "Error desconocido",
        "Se desconoce la causa. Consulta el mensaje original.",
        "Error de impresora"
    ]
}
MARK = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 76 72" fill="none" stroke="#ffd080" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"><path d="M16 42V14a9 9 0 0 1 18 0v28a15 15 0 1 1-18 0Z"/><path d="M25 28v23"/><circle cx="25" cy="54" r="7" fill="#ffd080" stroke="none"/><path d="M55 15v35m-11-11 11 11 11-11"/></svg>'
RISE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 76 72" fill="none" stroke="#ffd080" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"><path d="M16 42V14a9 9 0 0 1 18 0v28a15 15 0 1 1-18 0Z"/><path d="M25 28v23"/><circle cx="25" cy="54" r="7" fill="#ffd080" stroke="none"/><path d="M55 50V15m-11 11 11-11 11 11"/></svg>'

NUMBER = r'([+-]?[0-9]{1,6}(?:\.[0-9]{1,9})?)'
THERMAL = re.compile(
    r'(?:(?:!!|//|echo:)\s*)?(?:Klipper reports:\s*(?:SHUTDOWN|ERROR)\s*:?\s*)?'
    r'(?:Toolhead heater safety stop:\s*)?Auxiliary rapid temperature (drop|rise)'
    r'\s*\(\s*' + NUMBER + r'\s*/\s*' + NUMBER +
    r'\s*°?C,\s*PWM\s+' + NUMBER + r'\s*\)', re.I)


def reading(line):
    m = THERMAL.fullmatch(line.strip())
    if m:
        return m[1].lower(), (m[2] + ' °C', m[3] + ' °C', m[4])


def popup(text, tr):
    result = reading(text)
    if result:
        kind, (now, target, pwm) = result
        return '{}\n{} / {}   PWM {}'.format(tr(WORDS['en'][2 if kind == 'drop' else 17]), now, target, pwm)


def describe(raw, locale):
    from ks_includes.lugo_errors import catalog, identify
    lang = {'ja': 'jp', 'zh_CN': 'zh'}.get(locale, locale)
    lang = lang if lang in WORDS else 'en'
    w = WORDS[lang]
    first = raw.lstrip().partition('\n')[0]
    result = reading(first)
    if result and not re.search(r'\b[A-Z]+-\d{3,4}-\d{3}\b', raw, re.I):
        item = next((i for i in catalog()['items'] if i['code'] == 'HEAT-100-063'
                     and i['original'].startswith('Toolhead heater safety stop:')), None)
    else:
        item = identify(raw)
    code = item['code'] if item else ''
    if code == 'MCU-300-014':
        return None  # keep existing same-boot evidence and historical guide
    title, cause, steps = w[19], w[20], [w[13]]
    values = ()
    if item:
        data = catalog()
        title = data['categories'][item['group']].get(lang) or title
        cause = item['description'].get(lang) or cause
        steps = data['actions'][item['action']].get(lang) or steps
    summary = cause
    if result and code == 'HEAT-100-063':
        kind, values = result
        title, summary, cause = (w[2], w[3], w[16]) if kind == 'drop' else (w[17], w[18], w[18])
    return w, code, title, summary, cause, steps, values, raw


def build(panel, model):
    from gi.repository import Gtk, Pango, GdkPixbuf
    w, code, title, summary, cause, steps, values, raw = model
    deck = Gtk.Stack(homogeneous=False, hexpand=True, vexpand=True)

    def css(widget, rules):
        provider = Gtk.CssProvider()
        provider.load_from_data(('* {' + rules + '}').encode())
        widget.get_style_context().add_provider(provider, 850)
        return widget

    def box(vertical=True, gap=8):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                       spacing=gap, hexpand=True)

    def label(text, size=17, align=0, color='#eeeeee', bold=False):
        obj = Gtk.Label(xalign=align, hexpand=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        obj.set_text(text)
        obj.set_width_chars(1)
        obj.set_justify(Gtk.Justification.CENTER if align == .5 else Gtk.Justification.LEFT)
        return css(obj, 'color:%s;font-size:%dpx;font-weight:%d;' % (color, size, 700 if bold else 400))

    def put(parent, widget, expand=False):
        parent.pack_start(widget, expand, True, 0)
        return widget

    def card(parent, grow=False):
        tile = box(gap=9)
        tile.set_border_width(0)
        css(tile, 'background-color:#242424;border-radius:10px;padding:15px;')
        return put(parent, tile, grow)

    def button(page, icon, caption, callback):
        btn = Gtk.Button(hexpand=True)
        btn.set_size_request(-1, 64)
        row = box(False, 12)
        row.set_margin_start(14)
        row.set_margin_end(14)
        put(row, panel._gtk.Image(icon, 21, 21))
        put(row, label(caption, 19), True)
        btn.add(row)
        btn.connect('clicked', callback)
        put(page, btn)

    def stats(parent):
        tile = card(parent)
        put(tile, label(w[4], 17, bold=True))
        for key, value in zip((w[5], w[6], 'PWM'), values):
            row = put(tile, box(False))
            put(row, label(key, 16, color='#cccccc'), True)
            put(row, label(value, 19, 1, bold=True), True)

    def show(name):
        old = deck.get_visible_child()
        page = box()
        heading = put(page, box(False))
        heading.set_size_request(-1, 46)
        caption = {'home': w[1] if values else w[21], 'help': w[7], 'raw': w[12]}[name]
        put(heading, label(caption, 20, bold=True), True)
        if code:
            tag = label(code, 17, 1, '#ffd080', True)
            tag.set_hexpand(False)
            tag.set_size_request(154, -1)
            put(heading, tag)
        scroll = put(page, Gtk.ScrolledWindow(hexpand=True, vexpand=True), True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = box()
        scroll.add(body)
        if name == 'home':
            hero = card(body, True)
            center = put(hero, box(gap=12), True)
            center.set_valign(Gtk.Align.CENTER)
            if values:
                try:
                    loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
                    loader.set_size(68, 64)
                    loader.write((MARK if title == w[2] else RISE).encode())
                    loader.close()
                    put(center, Gtk.Image.new_from_pixbuf(loader.get_pixbuf()))
                except Exception:
                    pass  # Missing SVG support must not hide the error text.
            put(center, label(title, 24, .5, bold=True))
            put(center, label(summary, 17, .5))
            if values:
                stats(body)
            button(page, 'info', w[7], lambda *_: show('help'))
            button(page, 'console', w[8], lambda *_: show('raw'))
            button(page, 'refresh', w[9], panel.firmware_restart)
        else:
            first = card(body)
            put(first, label(w[10] if name == 'help' else 'Klipper', 18, bold=True))
            if name == 'help':
                put(first, label(cause))
                actions = card(body)
                put(actions, label(w[11], 18, bold=True))
                for n, step in enumerate(steps, 1):
                    row = put(actions, box(False))
                    num = Gtk.Label(label=str(n), valign=Gtk.Align.START)
                    put(row, css(num, 'background-color:#414141;border-radius:14px;min-width:28px;min-height:28px;font-size:16px;'))
                    put(row, label(step), True)
            else:
                put(first, label(raw)).set_selectable(True)
                if values:
                    stats(body)
                put(card(body), label(w[13]))
            button(page, 'back', w[14], lambda *_: show('home'))
        deck.add_named(page, name)
        page.show_all()
        deck.set_visible_child(page)
        if old is not None:
            old.destroy()

    show('home')
    return deck


def refresh(panel, text, firmware_error):
    current = panel.stack.get_child_by_name('fault')
    if not firmware_error:
        panel._fault_key = None
    key = (text, panel.lang)
    if current is not None:
        if firmware_error and getattr(panel, '_fault_key', None) == key:
            panel.stack.set_visible_child(current)
            return
        panel.stack.set_visible_child_name('main')
        current.destroy()
    if not firmware_error:
        return
    model = describe(text.partition('\n')[2], panel.lang)
    if model is None:
        return
    view = build(panel, model)
    panel._fault_key = key
    panel.stack.add_named(view, 'fault')
    view.show_all()
    panel.stack.set_visible_child(view)
