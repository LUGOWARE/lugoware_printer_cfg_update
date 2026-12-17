"""Merge managed menus without overwriting the user's language or saved settings."""
import argparse
from pathlib import Path
import re
import shutil

TITLES = {
    'menu __main more print_status': 'Print Status',
    'menu __main prepare_preview': 'Prepare',
    'menu __main more heater_test': 'Nozzle heater test',
    'menu __main more heater_test auto_test': 'Automatic heater test',
    'menu __main more heater_test heater_off': 'Stop heater test',
    'menu __print temperature': 'Tool temperature control',
}
SAVED = '#~# --- Do not edit below this line. This section is auto generated --- #~#'



USER_MENUS = ('menu __main more macros', 'menu __print macros',
              'menu __main more limits', 'menu __print limits')


def preserve_menu_choices(existing, updated):
    """These menus are controlled by the user's conf, not installer policy."""
    old_body = existing.partition(SAVED)[0]
    body, marker, saved = updated.partition(SAVED)
    for section in USER_MENUS:
        pattern = r'(?ms)^\[' + re.escape(section) + r'\][^\n]*\n.*?(?=^\[|\Z)'
        old = re.search(pattern, old_body)
        if old is None:
            continue
        if re.search(pattern, body):
            body = re.sub(pattern, lambda match: old[0], body)
        else:
            body = body.rstrip() + '\n\n' + old[0]
    return body + marker + saved


def blocks(text):
    return list(re.finditer(r'(?ms)^\[([^\]\n]+)\][^\n]*\n.*?(?=^\[|\Z)', text))


def merge(existing, template):
    body, marker, saved = existing.partition(SAVED)
    template = template.partition(SAVED)[0]
    # Use the reviewed .151 menu/preheat set; retain device and UI preferences.
    for match in reversed(blocks(body)):
        if match[1].startswith(('menu ', 'preheat ')):
            body = body[:match.start()] + body[match.end():]
    for match in blocks(template):
        section = match[1]
        # Language/main/printer connection options always belong to the user.
        if not (section.startswith('menu ') or section.startswith('preheat ')):
            continue
        pattern = r'(?ms)^\['+re.escape(section)+r'\][^\n]*\n.*?(?=^\[|\Z)'
        replacement = match[0].rstrip()+'\n\n'
        if re.search(pattern, body):
            body = re.sub(pattern, lambda m: replacement, body)
        else:
            body = body.rstrip()+'\n\n'+replacement
    # First installation: keep printer defaults, discard template language choice.
    if not existing.strip():
        prefix = ''.join(m[0] for m in blocks(template) if m[1].startswith('printer '))
        body = (prefix.rstrip() + '\n\n' if prefix else '') + body.lstrip()
    for section, title in TITLES.items():
        pattern = r'(?ms)^\['+re.escape(section)+r'\][^\n]*\n.*?(?=^\[|\Z)'
        match = re.search(pattern,body)
        if not match:
            continue
        value = "name: {{ _('"+title+"') }}"
        block = match[0]
        block = re.sub(r'(?m)^\s*name\s*[:=].*$',lambda m:value,block) if re.search(r'(?m)^\s*name\s*[:=]',block) else block.rstrip()+'\n'+value+'\n\n'
        body=body[:match.start()]+block+body[match.end():]
    return preserve_menu_choices(existing, body + marker + saved)


def read_existing(target):
    """Return normalized text and whether the original bytes need repair."""
    raw = target.read_bytes()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = raw.decode('utf-16')
    else:
        # Keep invalid bytes detectable until their owning section is known.
        text = raw.decode('utf-8-sig', errors='surrogateescape')
    if '\x00' in text:
        raise ValueError('Binary KlipperScreen.conf: check the original before updating')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    invalid = re.compile(r'[\udc80-\udcff\ufffd]')
    body, marker, saved = text.partition(SAVED)
    kept = []
    for block in re.split(r'(?m)(?=^\[)', body):
        header = block.partition('\n')[0]
        managed = header.startswith(('[menu ', '[preheat '))
        block = ''.join(line for line in block.splitlines(keepends=True)
                        if not (line.lstrip().startswith(('#', ';')) and invalid.search(line)))
        if re.fullmatch(r'\[main\]\s*(?:[#;].*)?', header, re.I):
            # Never salvage or invent connection settings from damaged bytes.
            block = ''.join(line for line in block.splitlines(keepends=True)
                            if not (re.match(r'^language\s*[:=]', line, re.I)
                                    and invalid.search(line)))
        if managed and (']' not in header or invalid.search(block)):
            # Never copy damaged menu commands into the rebuilt configuration.
            continue
        kept.append(block)
    kept.append(marker)
    section = None
    for line in saved.splitlines(keepends=True):
        option = line[3:].strip() if line.startswith('#~#') else ''
        if option.startswith('['):
            section = option
        if (section == '[main]' and re.match(r'language\s*[:=]', option)
                and invalid.search(option)):
            # An unreadable UI language can safely fall back to the main setting.
            continue
        kept.append(line)
    clean = ''.join(kept)
    if invalid.search(clean):
        raise ValueError('Unreadable user settings in KlipperScreen.conf; original preserved. '
                         'Check printer connection and saved options before updating.')
    return clean, clean != text or raw.startswith((b'\xef\xbb\xbf', b'\xff\xfe', b'\xfe\xff'))


def replace_config(target, updated, backup):
    import os
    import tempfile
    backup.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not backup.exists():
        shutil.copy2(target, backup)
    # Follow an existing configuration symlink without replacing the link.
    path = target.resolve()
    staging = (backup.parent if backup.parent.stat().st_dev == path.parent.stat().st_dev
               else path.parent)
    stream = tempfile.NamedTemporaryFile(dir=staging, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(updated.encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def install(template, target, backup, repair_only=False):
    previous, repair = read_existing(target) if target.exists() else ('', False)
    if repair_only:
        if repair:
            raw = target.read_bytes()
            old = raw.decode('utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig',
                             errors='replace')
            headers = {m[1] for m in blocks(old.replace('\r\n', '\n'))}
            body, marker, prefs = previous.partition(SAVED)
            missing = headers - {m[1] for m in blocks(body)}
            for match in blocks(template.read_text(encoding='utf-8').partition(SAVED)[0]):
                if match[1] in missing and match[1].startswith(('menu ', 'preheat ')):
                    body = body.rstrip() + '\n\n' + match[0].rstrip() + '\n'
            replace_config(target, body + marker + prefs, backup)
            print('KlipperScreen.conf repaired before upgrade. Original:', backup)
        return
    updated = merge(previous, template.read_text(encoding='utf-8'))
    if not repair and previous == updated:
        print('[건너뜀] KlipperScreen 설정: 동일함 / 선택 언어 유지')
        return
    replace_config(target, updated, backup)
    print('[완료] 다국어 메뉴 설정 / 기존 언어·사용자 저장 설정 유지')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('template',type=Path)
    parser.add_argument('target',type=Path)
    parser.add_argument('backup',type=Path)
    parser.add_argument('--repair-only', action='store_true')
    args=parser.parse_args()
    install(args.template, args.target, args.backup, args.repair_only)
