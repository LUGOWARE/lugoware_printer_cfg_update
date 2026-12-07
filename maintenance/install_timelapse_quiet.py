"""Disable verbose replies from the installed timelapse frame macro."""
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


FRAME_MACRO = re.compile(
    rb'(?ims)^[ \t]*\[[ \t]*gcode_macro[ \t]+TIMELAPSE_TAKE_FRAME[ \t]*\][^\r\n]*\r?\n'
    rb'.*?(?=^[ \t]*\[|\Z)')
VERBOSE_TRUE = re.compile(
    rb'(?im)^([ \t]*variable_verbose[ \t]*[:=][ \t]*)true(?=[ \t]*(?:[#;][^\r\n]*)?\r?$)')


def quiet_config(data):
    return FRAME_MACRO.sub(lambda match: VERBOSE_TRUE.sub(rb'\g<1>False', match[0]), data)


def install(path):
    if not path.is_file():
        return
    path = path.resolve(strict=True)
    before = path.read_bytes()
    after = quiet_config(before)
    if before == after:
        return
    fd, temporary = tempfile.mkstemp(prefix='.timelapse-quiet-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(after)
            os.fchmod(stream.fileno(), stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    print('Timelapse frame notices disabled.')


if __name__ == '__main__':
    install(Path(sys.argv[1]))
