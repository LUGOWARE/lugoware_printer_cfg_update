"""Retain machine-specific sensor wiring and motor driver settings on profile updates."""
import argparse
import os
import glob
import re
from pathlib import Path

HEADER = re.compile(r'^\[([^\]]+)\]\s*(?:[#;].*)?$')
PIN = re.compile(r'^\s*sensor_pin\s*[:=]\s*([^#;\n]+)')
DRIVER = re.compile(r'^tmc\d+\s+\S', re.I)
MOTOR = re.compile(r'^tmc\d+\s+(stepper_[xyz]|extruder)$', re.I)
OPTION = re.compile(r'^[ \t]*(\w+)[ \t]*[:=]')
CURRENT = re.compile(r'^(\s*)(run_current|hold_current)(\s*[:=]\s*)([^#;\r\n]+)', re.I)


def config_options(path, read_option, stack=()):
    path = path.resolve()
    if path in stack:
        raise ValueError('Recursive config include: ' + str(path))
    options, section = {}, None
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if line.startswith('#*#'):
            continue
        match = HEADER.match(line)
        if match:
            section = match[1].strip()
            if section.startswith('include '):
                pattern = str(path.parent / section[8:].strip())
                matches = sorted(glob.glob(pattern))
                if not matches and not glob.has_magic(pattern):
                    raise ValueError('Missing config include: ' + pattern)
                for included in matches:
                    for name, values in config_options(Path(included), read_option, stack + (path,)).items():
                        options.setdefault(name, {}).update(values)
                section = None
            elif DRIVER.match(section):
                options.setdefault(section, {})
            continue
        if section and not section.startswith(('gcode_macro ', 'delayed_gcode ')):
            option = read_option(section, line)
            if option:
                key, value = option
                options.setdefault(section, {})[key] = value
    return options


def sensor_pins(path):
    def read_pin(section, line):
        match = PIN.match(line)
        if match:
            return 'sensor_pin', match[1].strip()

    return {name: values['sensor_pin'] for name, values in config_options(path, read_pin).items()
            if 'sensor_pin' in values}


def preserve_motor_currents(template, current):
    # Adding an omitted option can change the drive mode even with identical currents.
    def read_driver(section, line):
        if MOTOR.fullmatch(section):
            match = OPTION.match(line)
            if match:
                return match[1].lower(), line.lstrip()
            if line.strip() and not line.lstrip().startswith(('#', ';')):
                raise ValueError('Unsupported driver option in [' + section + ']')
            return
        match = CURRENT.match(line) if DRIVER.match(section) else None
        if match:
            return match[2].lower(), match[4].strip()

    settings = config_options(current, read_driver)
    motors = {name: values for name, values in settings.items() if MOTOR.fullmatch(name)}
    existing = {name: values for name, values in settings.items()
                if name not in motors and DRIVER.match(name) and 'run_current' in values}
    if not existing and not motors:
        return template
    axes = set()
    restored = set()
    copying = False
    newline = '\r\n' if '\r\n' in template else '\n'
    output, pending = [], {}
    previous = None
    for line in template.splitlines(keepends=True):
        header = HEADER.match(line.rstrip('\r\n'))
        if header:
            output.extend(f'{key}: {value}{newline}' for key, value in pending.items())
            name = header[1].strip()
            motor = MOTOR.fullmatch(name)
            if motor:
                axis = motor[1].lower()
                if axis in axes:
                    raise ValueError('Multiple drivers in profile for ' + axis)
                axes.add(axis)
            copying = name in motors
            previous = existing.get(name)
            if copying:
                if not motors[name]:
                    raise ValueError('Empty motor section: ' + name)
                restored.add(name)
                pending = {}
                output.append(line.rstrip('\r\n') + newline)
                output.extend(value + newline for value in motors[name].values())
                continue
            pending = dict(previous or {})
        if copying and OPTION.match(line):
            continue
        match = CURRENT.match(line) if previous is not None else None
        if match:
            key = match[2].lower()
            if key not in previous:
                # Omitting hold_current keeps Klipper's existing default.
                continue
            value = pending.pop(key, previous[key])
            start, end = match.span(4)
            original = match[4]
            line = line[:start] + value + original[len(original.rstrip()):] + line[end:]
        output.append(line)
    missing = motors.keys() - restored
    if missing:
        raise ValueError('Missing or incompatible motor drivers in profile: ' + ', '.join(sorted(missing)))
    if pending:
        if output and not output[-1].endswith(('\n', '\r')):
            output.append(newline)
        output.extend(f'{key}: {value}{newline}' for key, value in pending.items())
    return ''.join(output)


def preserve(template, current):
    pins = sensor_pins(current)
    # Explicit SSH installation prepares the base before the final variant pass.
    if (os.environ.get('LUGOWARE_PROFILE') == 'w_legacy'
            and os.environ.get('LUGOWARE_BRANCH') == 'FLEX4_W'
            and os.environ.get('LUGOWARE_VARIANT') == 'standard'):
        pins['extruder'] = 'PA2'
    section, output = None, []
    for line in template.splitlines(keepends=True):
        match = HEADER.match(line.rstrip('\r\n'))
        if match:
            section = match[1]
        if section in pins and PIN.match(line):
            line = 'sensor_pin: ' + pins[section] + '\n'
        output.append(line)
    return preserve_motor_currents(''.join(output), current)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('template', type=Path)
    parser.add_argument('current', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    from install_printer_header import first_install_source
    text = preserve(args.template.read_text(encoding='utf-8-sig'), first_install_source(args.current))
    args.output.write_bytes(text.encode('utf-8'))
