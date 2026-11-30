"""Idempotent pause-state display and printer-message routing patches."""
def once(text, old, new):
    if new in text:
        return text
    if text.count(old) != 1:
        raise ValueError('Unsupported KlipperScreen source: ' + old)
    return text.replace(old, new, 1)


def status_layout(text, reverse=False):
    """Compact printing summary with Z in the former flow-rate slot."""
    old = """        szfe.attach(self.buttons["speed"], 0, 0, 3, 1)
        szfe.attach(self.buttons["z"], 2, 0, 2, 1)
        if self._printer.get_tools():
            szfe.attach(self.buttons["extrusion"], 0, 1, 3, 1)
        if self._printer.get_fans():
            szfe.attach(self.buttons["fan"], 2, 1, 2, 1)
"""
    new = """        has_fans = bool(self._printer.get_fans())
        szfe.attach(self.buttons["speed"], 0, 0, 2 if has_fans else 4, 1)
        if has_fans:
            szfe.attach(self.buttons["fan"], 2, 0, 2, 1)
"""
    intermediate = new + '        szfe.attach(self.buttons["z"], 0, 1, 4, 1)\n'
    old_grid = '        info.attach(szfe, 0, 1, 2, 2)\n'
    new_grid = ('        info.attach(szfe, 0, 1, 2, 1)\n'
                '        info.attach(self.buttons["z"], 0, 2, 1, 1)\n')
    if reverse:
        # Older migrations match the original fan and info-grid block together.
        if new_grid in text:
            text = once(text, new_grid, old_grid)
        if intermediate in text:
            return once(text, intermediate, old)
        if new in text:
            return once(text, new, old)
        return text
    if intermediate in text:
        text = text.replace(intermediate, new, 1)
    return once(once(text, old, new), old_grid, new_grid)


def job_status(text):
    from install_design3 import existing_ui
    modern = existing_ui(text, 'panels/job_status.py')
    if modern is not None:
        return modern
    old = '                self.labels["lcdmessage"].set_label(f"{data[\'display_status\'][\'message\']}")'
    new = ('                from ks_includes.lugo_i18n import translate_text\n'
           '                self.labels["lcdmessage"].set_label(translate_text(str(data["display_status"]["message"])))')
    progress_line = '                self.labels["lcdmessage"].set_label(_lugo_print_message(str(data["display_status"]["message"]), self.state, self.progress, translate_text))'
    if progress_line not in text:
        text = once(text, old, new)
    for name in ('pause', 'resume'):
        anchor = f'            self.enable_button("{name}", "cancel")\n'
        # Only alter the state-display method, not a cancel-dialog callback.
        start = text.index('    def show_buttons_for_state(self):')
        before, block = text[:start], text[start:]
        code = (f'            self._gtk.Button_busy(self.buttons["{name}"], False)\n'
                f'            self.buttons["{name}"].set_opacity(1.0)\n')
        if code not in block:
            block = once(block, anchor, anchor + code)
        text = before + block
    original = '                self.labels["lcdmessage"].set_label(translate_text(str(data["display_status"]["message"])))'
    text = once(text, original, progress_line)
    text = once(text, '        if self.state == "printing":\n            self.buttons["button_grid"].attach(self.buttons["pause"], 0, 0, 1, 1)', '        if self.state == "printing":\n            # A cancelled job\'s detached button can retain its disabled rendering.\n            old_pause = self.buttons["pause"]\n            self.buttons["pause"] = self._gtk.Button("pause", _("Pause"), "color1")\n            self.buttons["pause"].connect("clicked", self.pause)\n            old_pause.destroy()\n            self.buttons["button_grid"].attach(self.buttons["pause"], 0, 0, 1, 1)')
    if 'def _lugo_print_message(' not in text:
        text += PRINT_MESSAGE_HELPER
    return text


def notification(text):
    text = text.replace('LUGO_DOCK_FAILED_PAUSED', 'FAST_CANCEL_DOCK_FAILED_PAUSED')
    if 'FAST_CANCEL_DOCK_FAILED_PAUSED' in text:
        return text
    # This explicit marker is an ordinary // response, not a generic error.
    import re
    match = re.search(r'^    def _gcode_response\(self, data\):\n', text, re.M)
    if not match:
        raise ValueError('Unsupported notification handler')
    code = ('        if data.strip() == "// FAST_CANCEL_DOCK_FAILED_PAUSED":\n'
            '            self._screen.show_popup_message("Tool-head is not in position.", 3)\n'
            '            return True\n')
    return text[:match.end()] + code + text[match.end():]


def popup(text):
    text = text.replace('LUGO_DOCK_FAILED_PAUSED', 'FAST_CANCEL_DOCK_FAILED_PAUSED')
    marker = '        # Final print controls: localize the dock-failure payload.\n'
    if marker in text:
        return text
    anchor = '    def show_popup_message(self, message, level=3, from_ws=False):\n'
    return once(text, anchor, anchor + marker +
                '        if str(message).strip() == "FAST_CANCEL_DOCK_FAILED_PAUSED":\n'
                '            message = "Tool-head is not in position."\n')


PRINT_MESSAGE_HELPER = '\ndef _lugo_print_message(message, state, progress, translate):\n    """Keep explicit heating/mesh/error text; qualify M73 percentage messages."""\n    import re\n    value = message.strip()\n    if state == "printing":\n        if re.fullmatch(r"\\d{1,3}%", value):\n            return translate("PRINTING...") + " " + value\n        if value == "PRINTING...":\n            percent = max(0, min(100, int(progress * 100)))\n            return translate(value) + f" {percent}%"\n    return translate(message)\n'


def temperature(text):
    """Avoid portrait grid expansion caused by full-size +/- images."""
    text = once(text, 'self._gtk.Button("increase", None, "color1")', 'self._gtk.Button("increase", None, "color1", self.bts if self._screen.vertical_mode else None)')
    text = once(text, 'self._gtk.Button("decrease", None, "color3")', 'self._gtk.Button("decrease", None, "color3", self.bts if self._screen.vertical_mode else None)')
    return text
