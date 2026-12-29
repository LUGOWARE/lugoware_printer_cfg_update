"""M5P opt-in auxiliary heater profile. Pure planning before transactional writes."""
import argparse
import ast
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import paused_tool_service_hooks as paused_tools
import install_design3
from install_panels import TOOL_CARD_RUNTIME, runtime_payload
from patch_print_controls import prepare_extrusion_distance

VARIANTS = ('standard', 'toolhead')
SENSOR = 'temperature_toolhead_sensor toolhead_sensor'
AUX = ('toolhead_auxiliary', 'heater_generic Toolhead')
LEGACY_AUX_SENSOR = 'toolhead_temperature_test'
TOOLHEAD_MODULES = ('toolhead_auxiliary.py', 'toolhead_temperature_test.py',
                    'temperature_toolhead_sensor.py', 'detachable_heater_sensor.py',
                    'lugo_dock_recovery.py', 'lugo_aux_trace.py', 'lugo_aux_hold.py')
NOZZLE_PID = dict(control='pid', pid_kp='13.953', pid_ki='0.511', pid_kd='95.230')
TOOLHEAD_PID = dict(control='pid', pid_kp='37.681', pid_ki='9.191', pid_kd='38.623')
TOOLHEAD_TUNING = ('prime_temperature_margin', 'prime_timeout', 'park_nozzle_preheat_offset')
LEGACY_NOZZLE_OFFSETS = ('nozzle_temperature_offset', 'nozzle_offset_threshold', 'nozzle_offset_max_temp')
RESUME_DOCK_HOLD = "{% if printer.fast_cancel.phase == 'dock_sensor_hold' %}"
RESUME_PAUSED = '{% if printer.pause_resume.is_paused %}'
RESUME_DOCK_MESSAGE = '{action_raise_error("Inspect the tool at the dock and cancel the held print before moving.")}'
RESUME_DOCK_CONFIRM = (
    '{% if params.DOCK_CONFIRMED|default(0)|int > 0 %}',
    '  TOOLHEAD_RESUME_DOCK CONFIRMED={params.DOCK_CONFIRMED|int}',
    '{% else %}',
    '  {action_respond_info("Use the printer screen to confirm the tool is parked before resuming.")}',
    '{% endif %}',
)


def strip_dock_routes(text):
    for slot in range(1, 5):
        for action in ('PARK', 'DOCK'):
            text = remove_section(text, 'gcode_macro _T%d_RETRY_%s_XY' % (slot, action))
            text = remove_section(text, 'gcode_macro _TOOL_RETRY_%s_XY_T%d' % (action, slot))
    return text


def remove_dock_retry(text):
    text = strip_dock_routes(text)
    alternate = '|'.join(r'\n'.join(r'[ \t]+' + re.escape(l.lstrip()) for l in body)
                         for body in ((RESUME_DOCK_MESSAGE,), RESUME_DOCK_CONFIRM))
    guard = r'(?m)^([ \t]*)' + re.escape(RESUME_DOCK_HOLD) + r'\n(?:' + alternate + ')'
    guard += r'\n[ \t]*' + re.escape(RESUME_PAUSED.replace(' if ', ' elif '))
    return re.sub(guard, lambda m: m[1] + RESUME_PAUSED, text)


def xy_feed_moves(lines):
    moves = []
    for line in lines:
        code = line.split(';', 1)[0].strip()
        if not re.match(r'^G1[ \t]+[XY]', code):
            continue
        feed = re.search(r'\bF(\d+)$', code)
        if not feed:
            return []
        coordinates = tuple((axis, float(value)) for axis, value in
                            re.findall(r'\b([XY])(-?\d+(?:\.\d+)?)\b', code))
        moves.append((coordinates, int(feed[1])))
    return moves


def preparation_feeds(text, action, slot, commands):
    # Use preparation feeds only where its normal route matches the verified service path.
    source = section(text, 'gcode_macro %s_%d' % (action.upper(), slot - 1))
    if not source:
        return {}, None
    prepared = xy_feed_moves(source[0].splitlines())
    service = xy_feed_moves(commands)
    if action == 'dock':
        shared = prepared[:-2]
        if (not shared or len(prepared[-2][0]) != 1 or prepared[-2][0][0][0] != 'X'
                or [move[0] for move in shared] != [move[0] for move in service[:len(shared)]]):
            return {}, None
        # Paused service uses this rate for multiple rack moves. The screen's
        # faster final clearance must not propagate to that separate path.
        exit_feed = prepared[-2][1]
        if slot in (1, 2) and exit_feed == 15000 and prepared[-2][0] in (
                (('X', 220.),), (('X', 320.),)):
            exit_feed = 5000
        return {index: move[1] for index, move in enumerate(shared) if index}, exit_feed
    normal = prepared[-8:-1]
    indices = (0, 3, 4, 6, 7, 8)
    if (len(normal) != 7 or len(service) != 9
            or [normal[index][0] for index in (0, 2, 3, 4, 5, 6)] != [service[index][0] for index in indices]):
        return {}, None
    # Service approaches the second park waypoint in two moves and repeats the seat waypoint.
    return {index: normal[match][1]
            for index, match in enumerate((0, 1, 1, 2, 3, 3, 4, 5, 6)) if index}, None


CONTACT_FEED = '{% if not params.CONTACT_REDOCK|default(0)|int %} E0.2{% endif %}'

def dock_motion_signature(text):
    # Match the unchanged normal approach, preserving all axes and feeds.
    text = text.replace(CONTACT_FEED + ' F800', ' E0.2 F800')
    moves = []
    for slot in range(4):
        for action in ('DOCK', 'PARK'):
            match = section(text, 'gcode_macro %s_TOOL_%d' % (action, slot))
            if not match:
                return None
            moves.extend(' '.join(line.split()) for line in match[0].splitlines()
                         if re.match(r'^\s*G[01]\s', line))
    return hashlib.sha256('\n'.join(moves).encode()).hexdigest()


def dock_targets(slot, auxiliary):
    # The slot pitch is common to printing, preparation, QC and retry.
    high = 242 - 70 * slot
    return high - (5.5 if auxiliary else 4), high + 6.5


def dock_motion_update(text, auxiliary):
    # Preserve diagonal dock approaches while clearing the adjacent rack bolts.
    def edit(match):
        block, name, slot = match[0], match[1], match[2]
        if name == 'CHANGE_TOOL':
            block = re.sub(r'(?m)^([ \t]*)M220 S(?:50|100)\b.*$', r'\1M220 S80', block)
        elif name == 'PREPARE_ACTION':
            return re.sub(r'(?m)^([ \t]*)M220 S100[ \t]*$',
                          r"""\1M220 S{80 if action in ['DOCK', 'PARK'] or (action == 'PRIME' and not sensed) else 100}""", block)
        else:
            target, prime_y = dock_targets(int(slot), auxiliary)
            edge = int(prime_y)
            prefix = r'(?m)^([ \t]*G1 +'
            if name.startswith('PARK_'):
                prefix += r'(?:X(?:367\.5|350|263\.5|246) +)?'
            block = re.sub(prefix + rf')Y{edge}\.5(?= +F)', rf'\g<1>Y{edge-1}', block)
            block = re.sub(rf'(?m)^([ \t]*G1 +)Y{edge}\.7(?= +F)', rf'\g<1>Y{edge-1}.5', block)
            # Restore only the final prime waypoint, after the last wipe.
            # Earlier rack clearances (including the slow seat) stay unchanged.
            if name.startswith(('DOCK_TOOL_', 'Prime_Calibrate_')):
                prime = rf'(?m)^([ \t]*G1 Y){edge-1}(?= +F(?:6000|10000)[ \t]*\n[ \t]*G1 X(?:263|367)\.5 F(?:8000|10000)\b)'
                if name.startswith('DOCK_TOOL_'):
                    prime = rf'(?m)^([ \t]*G1 Y{edge-4} F6000[ \t]*\n\s*G1 Y){edge-1}(?= +F6000[ \t]*\n[ \t]*G1 X(?:263|367)\.5 F8000[ \t]*\n[ \t]*M400\b)'
                block = re.sub(prime, rf'\g<1>{prime_y}', block)
            # Normalize known 4, 5, 5.5 and 6 mm strokes without changing
            # the two F3000 approach moves on the dock side.
            low = edge - 12
            levels = rf'(?:{low}(?:\.5)?|{low+1}|{low+2})'
            if name.startswith('Prime_Calibrate_'):
                block = re.sub(rf'(?m)^([ \t]*G1 Y){levels} F(?:2000|6000)\b',
                               rf'\g<1>{target} F{2000 if auxiliary else 6000}', block)
            else:
                feed = 2000 if name.startswith('DOCK') else 3000
                block = re.sub(rf'(?m)^([ \t]*G1 Y){levels}(?= F{feed}\b)',
                               rf'\g<1>{target}', block)
        return re.sub(r'(?m)^([ \t]*G1 [^#;\n]*?)\bF45000\b', r'\1F30000', block)
    return re.sub(r'(?ms)^\[gcode_macro (CHANGE_TOOL|PREPARE_ACTION|(?:(?:DOCK|PARK)_(?:TOOL_)?|Prime_Calibrate_)([0-3]))\]'
                  r'[^\n]*\n.*?(?=^\[|^#\*#|\Z)', edit, text)


def add_dock_retry(text, assets, auxiliary=False):
    text = strip_dock_routes(text)
    release = json.loads((assets / 'dock_retry_paths.json').read_text(encoding='utf-8'))
    # The field review copy has inline annotations on the changed moves.
    clean = re.sub(r'(?m)^([ \t]*G1 [^#;\n]+?)[ \t]+# Y축 수정 부분[ \t]*$', r'\1', text)
    signature = dock_motion_signature(clean)
    delta = release['geometries'].get(signature)
    if delta is not None:
        text = dock_motion_update(clean, auxiliary)
        expected = release['auxiliary' if auxiliary else 'standard'][str(delta)]
        if dock_motion_signature(text) != expected:
            raise ValueError('Dock motion update failed verification')
    if delta is None:
        # Keep the sensor check and stationary hold for unrecognized motion paths.
        return text
    blocks = []
    for slot, path in enumerate(release['paths'], 1):
        for action in ('park', 'dock'):
            commands = [re.sub(r'\bX(-?\d+(?:\.\d+)?)', lambda m: 'X%g' % (float(m[1]) + delta), line)
                        for line in path[action]]
            target, prime_y = dock_targets(slot - 1, auxiliary)
            if action == 'dock' and commands[-2] != f'G1 Y{prime_y} F2400':
                raise ValueError('Prime position differs from the verified retry path')
            if auxiliary:
                # Only the eight return strokes and the single park release move deeper.
                y = 238 - 70 * (slot - 1)
                feed = 2000 if action == 'dock' else 2400
                old = f'G1 Y{y} F{feed}'
                if commands.count(old) != (8 if action == 'dock' else 1):
                    raise ValueError('Unexpected auxiliary retry path')
                commands = [f'G1 Y{target} F{feed}' if line == old else line for line in commands]
            # Klipper ends the command token at the first digit followed by letters.
            block = '[gcode_macro _TOOL_RETRY_%s_XY_T%d]\n' % (action.upper(), slot)
            feeds, exit_feed = preparation_feeds(text, action, slot, commands)
            original = section(text, 'gcode_macro %s_TOOL_%d' % (action.upper(), slot - 1))
            original_moves = xy_feed_moves(original[0].splitlines())
            route_moves = xy_feed_moves(commands)
            matched = [move[0] for move in original_moves[:len(route_moves)]] == [
                move[0] for move in route_moves]
            if matched and action == 'dock':
                # The wipe continues after the shorter preparation sequence.
                tail = [move[0] for move in route_moves[max(feeds, default=0) + 1:]]
                for index, (axes, feed) in enumerate(original_moves[:len(route_moves)]):
                    if (index not in feeds and feed == 6000 and len(axes) == 1
                            and axes[0][0] == 'Y' and tail.count(axes) > 1):
                        feeds[index] = feed
            for index in range(1, len(commands)):
                if index not in feeds and not matched:
                    continue
                commands[index] = re.sub(
                    r'F(\d+)$', lambda m: 'F{%s if params.RECOVERY|default(0)|int else '
                    '(%s if params.SERVICE|default(0)|int else %s)}'
                    % (original_moves[index][1] if matched else feeds[index],
                       feeds.get(index, int(m[1])), m[1]),
                    commands[index])
            if action == 'dock':
                if exit_feed is not None:
                    block += f'variable_service_exit_feed: {exit_feed}\n'
                x = float(re.findall(r'\bX(-?[\d.]+)', '\n'.join(commands))[-1])
                y = float(re.findall(r'\bY(-?[\d.]+)', '\n'.join(commands))[-1])
                exit_points = (366. + delta, 361. + delta, 334.5 + delta)
                block += ('variable_retry_x: %s\nvariable_retry_y: %s\nvariable_retry_exit: %r\n'
                          % (x, y, exit_points))
                if [move[0] for move in original_moves[-3:]] == [(('X', p),) for p in exit_points]:
                    block += 'variable_retry_exit_feeds: %r\n' % (tuple(move[1] for move in original_moves[-3:]),)
            elif matched:
                park_exit = original_moves[-4:]
                if [move[0][0][0] for move in park_exit] == ['X', 'Y', 'X', 'X']:
                    block += 'variable_park_exit: %r\n' % (tuple(
                        (move[0][0][1], move[1]) for move in park_exit),)
            # Use the preparation approach only when the full shared geometry matched.
            preparation = section(text, 'gcode_macro %s_%d' % (action.upper(), slot - 1))
            normal_approach = xy_feed_moves(preparation[0].splitlines()) if feeds and preparation else []
            approach = original_moves[0][1] if matched else (normal_approach[0][1] if normal_approach else None)
            commands[0] = re.sub(r'F(\d+)$', lambda m:
                                 'F{params.APPROACH_F|default(%s)|int}' %
                                 (f'({approach} if params.RECOVERY|default(0)|int else {m[1]})'
                                  if approach is not None else m[1]), commands[0])
            commands = [
                "{% set old_accel = printer.toolhead.max_accel %}",
                "{% if params.RECOVERY|default(0)|int %}",
                "M204 S{[10000, printer.configfile.settings.printer.max_accel]|min}",
                "{% endif %}",
                *commands, 'M400',
                "{% if params.RECOVERY|default(0)|int %}",
                "M204 S{old_accel}",
                "{% endif %}",
            ]
            blocks.append(block + 'gcode:\n    ' + '\n    '.join(commands) + '\n')
    return text.rstrip() + '\n\n' + '\n'.join(blocks)


# Old profiles used these two comments as reversible patch anchors.
# Keep the intermediate representation private to profile conversion.
_DOCK_WAIT_COMMENT = '    # TEMPERATURE_WAIT SENSOR=extruder MINIMUM={ normal_temp -9 } MAXIMUM={preheat_temp +40}\n'
_DOCK_SET_COMMENT = '    # M104 S{preheat_temp}\n'


def clean_aux_dock(block):
    before, phase, rest = block.partition('    FAST_CANCEL_PHASE PHASE=docking TOOL=')
    if not phase:
        return block
    before = before.replace('\n' + _DOCK_WAIT_COMMENT, '\n', 1)
    entry, barrier, tail = rest.partition('    TOOLHEAD_CHECK_DOCK_READY\n')
    if barrier:
        entry = entry.replace('\n' + _DOCK_SET_COMMENT, '\n', 1)
    return before + phase + entry + barrier + tail


def restore_dock_anchors(block, slot):
    # Only reconstruct comments in memory. Never synthesize heater commands.
    start = '    RESPOND MSG="DOCKING T%d."\n' % (slot + 1)
    if _DOCK_WAIT_COMMENT not in block:
        block = block.replace(start, _DOCK_WAIT_COMMENT + start, 1)
    phase = '    FAST_CANCEL_PHASE PHASE=docking TOOL=%d\n' % slot
    before, marker, rest = block.partition(phase)
    if marker:
        rest = re.sub(r'\A(    G1 X[^\n]+\n\n)(?=\n    G1 X)',
                      lambda m: m[1] + _DOCK_SET_COMMENT, rest, count=1)
    return before + marker + rest


def dock_temperature_actions(text, enable):
    # Match only the three auxiliary temperature stages, keeping standard phases reversible.
    gate = '    TOOLHEAD_CHECK_DOCK_READY\n'
    wait = '    # FAST_CANCEL_WAIT P={(h_d * 1000)|int}\n'
    for slot in range(4):
        m = section(text, 'gcode_macro DOCK_TOOL_%d' % slot)
        block = m[0].replace(gate, '')
        # A manually parked contact fault resumes with both heaters cold.
        cold = CONTACT_FEED
        block = block.replace(cold, ' E0.2')
        if enable:
            block = block.replace(' E0.2 F800', cold + ' F800')
        floor = ' NOZZLE_MIN={[(params.RECOVERY_NOZZLE_TARGET|default(0)|float) - 2, 0]|max}'
        block = block.replace(floor, '')
        recovery_setpoint = 'M104 S{params.RECOVERY_NOZZLE_TARGET|default(preheat_temp)|float}'
        block = block.replace(recovery_setpoint, 'M104 S{preheat_temp}')
        block = re.sub(r'(?m)^    TOOLHEAD_PRIME_COMPLETE EXIT_X=[\d.]+\n', '', block)
        exit_check = '    TOOLHEAD_VERIFY_DOCK_EXIT'
        travel = ' RECOVERY_TRAVEL={params.RECOVERY_TRAVEL|default(0)|int}'
        block = block.replace(exit_check + travel + '\n', exit_check + '\n')
        block = block.replace('TOOLHEAD_DOCK_HEAT TEMP={slicer_temp}' + travel,
                              'TOOLHEAD_DOCK_HEAT TEMP={slicer_temp}')
        block = block.replace(exit_check + '\n', '    CHECK_TOOL_STATE STATE=ATTACHED\n')
        if enable:
            block = block.replace('    {% set preheat_temp = normal_temp + 20 %}\n', '', 1)
            block = block.replace(_DOCK_SET_COMMENT + _DOCK_WAIT_COMMENT,
                                  _DOCK_WAIT_COMMENT, 1).replace(wait, '', 1)
            block = block.replace('    # M104 S{preheat_temp}\n    TOOLHEAD_DOCK_HEAT',
                                  gate + '    M104 S{preheat_temp}\n    TOOLHEAD_DOCK_HEAT')
            block = block.replace('    {% set preheat_temp = normal_temp %}\n    # M104',
                                  '    {% set preheat_temp = normal_temp %}\n    M104')
            if block.count(gate) != 1:
                raise ValueError('Missing safe preheat gate for DOCK_TOOL_%d' % slot)
            # Drain the final wipe before checking the connector or arming heat.
            phase_start = block.index(gate)
            last_motion = list(re.finditer(r'(?m)^[ \t]+G[0123][ \t]', block[:phase_start]))
            if not last_motion or not re.search(r'(?m)^[ \t]+M400[ \t]*(?:#.*)?$',
                                                block[last_motion[-1].end():phase_start]):
                raise ValueError('Missing final wipe barrier for DOCK_TOOL_%d' % slot)
            block, count = re.subn(r'(?m)^(    FAST_CANCEL_PRIME STATE=end TOOL=%d EXIT_X=([\d.]+)\n)' % slot,
                                   r'\1    TOOLHEAD_PRIME_COMPLETE EXIT_X=\2\n', block)
            if count != 1:
                raise ValueError('Missing prime completion checkpoint for DOCK_TOOL_%d' % slot)
            if block.count('    CHECK_TOOL_STATE STATE=ATTACHED\n') != 1:
                raise ValueError('Missing dock exit check for DOCK_TOOL_%d' % slot)
            block = block.replace('    CHECK_TOOL_STATE STATE=ATTACHED\n', exit_check + travel + '\n')
            block = block.replace('TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp}\n',
                                  'TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp}' + floor + '\n')
            block = block.replace('    M104 S{preheat_temp}\n', '    ' + recovery_setpoint + '\n')
            heat = 'TOOLHEAD_DOCK_HEAT TEMP={slicer_temp}'
            block = block.replace(heat + '\n', heat + travel + '\n')
            block = clean_aux_dock(block)
        else:
            block = restore_dock_anchors(block, slot)
            block = block.replace('    M104 S{preheat_temp}\n    TOOLHEAD_DOCK_HEAT TEMP={slicer_temp}',
                                  '    # M104 S{preheat_temp}\n    TOOLHEAD_DOCK_HEAT TEMP={slicer_temp}')
            block = block.replace('    {% set preheat_temp = normal_temp %}\n    M104',
                                  '    {% set preheat_temp = normal_temp %}\n    # M104')
            block = re.sub(r'(?m)^(    TOOLHEAD_DOCK_HEAT TEMP=\{slicer_temp\}\n)(?=    TOOLHEAD_WAIT_FOR_PRIME)',
                           lambda match: match[1] + wait, block)
            block = re.sub(r'(?m)^(    TOOLHEAD_DOCK_HEAT TEMP=\{slicer_temp\}\n)'
                           r'    FAST_CANCEL_WAIT P=\{\(h_d \* 1000\)\|int\}\n'
                           r'    #\s*TOOLHEAD_WAIT_FOR_PRIME TARGET=\{slicer_temp\}\n',
                           lambda match: match[1] + wait + '    TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp}\n', block)
            first = '    {% set slicer_temp = params.SLICER_TEMP|default(normal_temp)|int %}\n'
            if first in block and '    {% set preheat_temp = normal_temp + 20 %}\n' not in block:
                block = block.replace(first, first + '    {% set preheat_temp = normal_temp + 20 %}\n', 1)
                block = re.sub(r'(?m)(^    \{% set is_175[^\n]*\n)\n*(    # TEMPERATURE_WAIT SENSOR=extruder)',
                               r'\1\n    # M104 S{preheat_temp}\n\2', block, count=1)
        text = text[:m.start()] + block + text[m.end():]
    for slot in range(4):
        resume = section(text, 'gcode_macro RESUME_ACTION_T%d' % slot)
        if resume is None:
            continue
        suffix = ('{% if params.RECOVERY_NOZZLE_TARGET is defined %}'
                  ' RECOVERY_NOZZLE_TARGET={params.RECOVERY_NOZZLE_TARGET|float}{% endif %}'
                  ' RECOVERY_TRAVEL={params.RECOVERY_TRAVEL|default(0)|int}')
        flag = ' CONTACT_REDOCK={params.CONTACT_REDOCK|default(0)|int}'
        block = resume[0].replace(suffix + flag, '').replace(suffix, '')
        suffix += flag
        if enable:
            call = 'DOCK_TOOL_%d {dp}' % slot
            block = block.replace(call, call + suffix)
        text = text[:resume.start()] + block + text[resume.end():]
    for slot in range(4):
        m = section(text, 'gcode_macro PARK_TOOL_%d' % slot)
        gate = '    TOOLHEAD_CHECK_PARKED\n'
        block = m[0].replace(gate, '')
        if enable:
            pattern = r'(?m)^(    M400[ \t]*\n)(?=    SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=is_parked)'
            block, count = re.subn(pattern, lambda match: match[1] + gate, block)
            if count != 1:
                raise ValueError('Missing park completion barrier for PARK_TOOL_%d' % slot)
        text = text[:m.start()] + block + text[m.end():]
    return text


def is_auxiliary(variant):
    return variant == 'toolhead'


def model_cfg_path(repo, variant, standard, auxiliary=None):
    if variant not in VARIANTS:
        raise ValueError('Unsupported hardware profile')
    if is_auxiliary(variant) and auxiliary is not None:
        common = repo / auxiliary
        if common.is_file():
            return common
    return repo / standard if standard is not None else None


LEGACY_MARK = b'{"variant":"standard","model":"W","profile":"w_legacy"}'
LEGACY_TAG = '# LUGOWARE_W_LEGACY'
PROFILE_ERROR = ('기기 프로필 확인 필요 / Check machine profile / 请检查设备配置 / '
                 '機種プロファイルを確認してください / Revisa el perfil de la máquina')


def stored_profile(home):
    marker = home / '.local/share/lugoware/variant.json'
    data = json.loads(marker.read_bytes()) if marker.exists() else {}
    if 'profile' in data:
        if data != json.loads(LEGACY_MARK):
            raise ValueError(PROFILE_ERROR)
        return 'w_legacy'
    return 'default'


def legacy_selected(home, variant, model):
    stored = stored_profile(home)
    choice = os.environ.get('LUGOWARE_PROFILE', stored)
    if choice not in ('default', 'w_legacy'):
        raise ValueError(PROFILE_ERROR)
    if 'LUGOWARE_PROFILE' not in os.environ:
        active = home / 'printer_data/config/printer_base.cfg'
        if active.exists() and (LEGACY_TAG in active.read_text(encoding='utf-8-sig')) != (stored == 'w_legacy'):
            raise ValueError(PROFILE_ERROR)
    if choice == 'w_legacy' and (variant != 'standard' or model != 'W'):
        raise ValueError(PROFILE_ERROR)
    if choice == 'w_legacy':
        from preserve_sensor_pins import sensor_pins
        custom = home / 'printer_data/config/printer_custom.cfg'
        if custom.is_file():
            pins = sensor_pins(custom)
            if pins.get('extruder', 'PA2') not in ('PA2', 'mcu:PA2') or any(
                    pin in ('PA2', 'mcu:PA2') for key, pin in pins.items() if key != 'extruder'):
                raise ValueError(PROFILE_ERROR + ' · printer_custom.cfg · PT1000 → PA2')
    return choice == 'w_legacy'


def legacy_payload(assets):
    raw = (assets / 'legacy_w.json').read_text(encoding='utf-8').encode()
    if hashlib.sha256(raw).hexdigest() != 'aa2cb020c5df7d678adca38de3aade35e22dbaf6ca8d74290df08f90a346a508':
        raise ValueError(PROFILE_ERROR)
    return json.loads(raw)['macros']


LEGACY_NOZZLE = dict(min_temp='0', max_temp='300',
                     pid_kp='17.427', pid_ki='1.117', pid_kd='67.965')


def legacy_header(text):
    # Align existing overrides, including SAVE_CONFIG, without adding duplicate keys.
    def patch(match):
        return re.sub(r'(?im)^((?:#\*# )?[ \t]*(' + '|'.join(LEGACY_NOZZLE) +
                      r')[ \t]*[:=][ \t]*)[^ \t;#\r\n]+',
                      lambda m: m[1] + LEGACY_NOZZLE[m[2].lower()], match[0])
    return re.sub(r'(?ims)^(?:#\*# )?\[extruder\][^\n]*\n.*?(?=^(?:#\*# )?\[|\Z)', patch, text)


def legacy_electrical(base, legacy):
    if legacy:
        for key, value in LEGACY_NOZZLE.items():
            base = option_profile(base, 'extruder', key, value)
    for name, key, old, stock in (
        ('stepper_x', 'dir_pin', '!PB1', 'PB1'),
        ('stepper_y', 'dir_pin', '!PB11', '!PB11'),
        ('extruder', 'sensor_pin', 'PA2', 'PA1'),
        ('adc_temperature pt1000_cal', 'resistance2', '1909.47', '1875.46'),
        ('adc_temperature pt1000_cal', 'resistance3', '2034.41', '2000.40'),
        ('adc_temperature pt1000_cal', 'resistance4', '2159.35', '2125.34'),
        ('tmc2209 extruder', 'run_current', '0.6', '0.7'),
        ('tmc2209 extruder', 'hold_current', '0.2', '0.35'),
    ):
        base = option_profile(base, name, key, old if legacy else stock, required=legacy)
    return base


def legacy_prime_routes(base):
    base = option_profile(base, 'gcode_macro TOOL_STATE',
                          'variable_park_nozzle_preheat_offset', '25')
    for slot, y in enumerate((249, 179, 109, 39)):
        # Keep normal park approach, wipes and the release stroke unchanged.
        for name, pattern in (
            ('DOCK_', r'(?m)^([ \t]*G1 Y)[\d.]+(?= F6000\s+G1 X320 )'),
            ('PARK_', r'(?m)^([ \t]*G1 X367\.5 Y)[\d.]+(?= F10000\b)'),
        ):
            block = section(base, 'gcode_macro ' + name + str(slot))
            if not block:
                raise ValueError(PROFILE_ERROR)
            updated, count = re.subn(pattern, lambda m: m[1] + str(y), block[0])
            if count != 1:
                raise ValueError(PROFILE_ERROR + ' ' + name + str(slot))
            base = base[:block.start()] + updated + base[block.end():]
    return base


def apply_legacy(base, assets):
    from home_lighting import printer_config
    from patch_print_controls import cancel_return_wait, end_print_autosave
    base = printer_config(legacy_electrical(base, True))
    base = cancel_return_wait(end_print_autosave(base))
    for name, body in legacy_payload(assets).items():
        key = 'gcode_macro ' + name
        original = section(base, key)
        block = '[' + key + ']\n' + body
        if original:
            base = base[:original.start()] + block + base[original.end():]
        elif name.startswith(('TOOLCHANGE_STRESS_TEST_', '_TOOL_RETRY_')):
            base = base.rstrip() + '\n\n' + block
        else:
            raise ValueError(PROFILE_ERROR + ' ' + name)
    base = legacy_prime_routes(base)
    base = prime_exit_checkpoint(base, False)
    if (base.count('[gcode_macro _DOCK_CHECK_BEFORE_EXIT]') != 1
            or base.count('[gcode_macro _DOCK_PRIME_ROUTE_ERROR]') != 1
            or base.count('_DOCK_CHECK_BEFORE_EXIT TOOL=') != 4):
        raise ValueError(PROFILE_ERROR)
    if dock_motion_signature(base) != '4b82850f0a0b712471cca37b1af6287ffd763a651aefb5312a1e6821473bf26e':
        raise ValueError(PROFILE_ERROR)
    if LEGACY_TAG not in base:
        base = base.replace('\n', '\n' + LEGACY_TAG + '\n', 1)
    return base



def selected(home):
    value = os.environ.get('LUGOWARE_VARIANT')
    if not value:
        path = home / '.local/share/lugoware/variant.json'
        value = json.loads(path.read_text())['variant'] if path.exists() else 'standard'
        if value == 'toolhead':
            config = home / 'printer_data/config'
            base = config / 'printer_base.cfg'
            auxiliary = config / 'toolhead_auxiliary.cfg'
            if base.is_file() and auxiliary.is_file():
                if (heater_pin(base.read_text(encoding='utf-8-sig'), 'extruder') == 'PC5'
                        and heater_pin(auxiliary.read_text(encoding='utf-8-sig')) == 'PA7'):
                    raise ValueError('Unsupported heater wiring. Check hardware before installation.')
    if value not in VARIANTS:
        raise ValueError('Unknown hardware variant; refusing to guess')
    return value


def section(text, name):
    return re.search(r'(?ms)^\[' + re.escape(name) + r'\][^\n]*\n.*?(?=^\[|^#\*#|\Z)', text)


def remove_section(text, name):
    match = section(text, name)
    return text[:match.start()] + text[match.end():] if match else text


def migrate_auxiliary_section(text):
    legacy = section(text, LEGACY_AUX_SENSOR)
    if not legacy:
        return text
    if section(text, AUX[0]):
        return remove_section(text, LEGACY_AUX_SENSOR)
    return (text[:legacy.start()] + legacy[0].replace(
        '[' + LEGACY_AUX_SENSOR + ']', '[' + AUX[0] + ']', 1) + text[legacy.end():])


def nozzle_sensor_profile(text, variant):
    """Use stock PT1000 only in auxiliary mode; preserve PID and return choice."""
    match = section(text, 'extruder')
    if not match:
        return text
    block = match[0]
    marker = '# lugoware_standard_sensor_type: '
    saved = re.search(r'(?m)^' + re.escape(marker) + r'(.+)$', block)
    current = re.search(r'(?m)^sensor_type:[^\n]*$', block)
    if variant == 'toolhead' and current:
        if not saved:
            block = block.replace(current[0], marker + json.dumps(current[0]) + '\n' + current[0], 1)
        block = re.sub(r'(?m)^sensor_type:[^\n]*$', 'sensor_type: PT1000', block)
    elif variant == 'standard' and saved:
        original = json.loads(saved[1])
        if not isinstance(original, str) or '\n' in original or not original.startswith('sensor_type:'):
            raise ValueError('Invalid saved nozzle sensor type')
        block = re.sub(r'(?m)^sensor_type:[^\n]*$', lambda m: original, block)
        block = re.sub(r'(?m)^' + re.escape(marker) + r'.*\n', '', block)
    return text[:match.start()] + block + text[match.end():]


def pid_profile(text, name, values, variant='toolhead', fill=True, remember=False):
    match = section(text, name)
    if not match:
        return text
    block = match[0]
    marker = '# lugoware_standard_pid: '
    saved = re.search(r'(?m)^' + re.escape(marker) + r'(.+)$', block)
    patterns = {k: r'(?m)^' + k + r'\s*[:=][^\n]*\n?' for k in values}
    if variant == 'standard':
        if not saved:
            return text
        original = json.loads(saved[1])
        for key, pattern in patterns.items():
            value = original.get(key, '')
            if value and not re.fullmatch(pattern.replace('(?m)', ''), value):
                raise ValueError('Invalid saved standard PID')
            block = re.sub(pattern, lambda m: value, block)
        block = re.sub(r'(?m)^' + re.escape(marker) + r'.*\n', '', block)
    else:
        original = {k: (re.search(p, block)[0] if re.search(p, block) else '') for k, p in patterns.items()}
        if remember and not saved and (fill or any(original.values())):
            line = block.index('\n') + 1
            block = block[:line] + marker + json.dumps(original) + '\n' + block[line:]
        for key, pattern in patterns.items():
            value = key + ': ' + values[key] + '\n'
            if re.search(pattern, block):
                block = re.sub(pattern, lambda m: value, block)
            elif fill:
                line = block.index('\n') + 1
                block = block[:line] + value + block[line:]
    return text[:match.start()] + block + text[match.end():]


def header_fields(text, variant, nozzle_pid, toolhead_pid):
    text = nozzle_sensor_profile(text, variant)
    text = pid_profile(text, 'extruder', nozzle_pid, variant, fill=False, remember=True)
    if variant == 'toolhead':
        text = pid_profile(text, 'heater_generic Toolhead', toolhead_pid, fill=False)
    return text


def nozzle_header_profile(text, variant, nozzle_pid=NOZZLE_PID, toolhead_pid=TOOLHEAD_PID):
    text = header_fields(text, variant, nozzle_pid, toolhead_pid)
    # SAVE_CONFIG values override ordinary sections; apply the same release PID.
    start = re.search(r'(?m)^#\*# \[', text)
    if start:
        tail = text[start.start():]
        plain = re.sub(r'(?m)^#\*# ?', '', tail)
        patched = header_fields(plain, variant, nozzle_pid, toolhead_pid)
        if patched != plain:
            text = text[:start.start()] + ''.join('#*# ' + line for line in patched.splitlines(True))
    return text


def base_profile(text, variant):
    text = nozzle_sensor_profile(text, variant)
    text = pid_profile(text, 'extruder', NOZZLE_PID, variant, remember=True)
    # Remove only our exact command hooks, never motion or model coordinates.
    text = re.sub(r'(?m)^\s*TOOLHEAD_(?:DOCK_HEAT TEMP=\{normal_temp\}|PARK_OFF)\s*\n', '', text)
    sensor = section(text, SENSOR)
    if variant == 'standard':
        if sensor:
            block = sensor[0].replace('[' + SENSOR + ']', '[filament_switch_sensor toolhead_sensor]')
            block = block.replace('[filament_switch_sensor toolhead_sensor]\n',
                                  '[filament_switch_sensor toolhead_sensor]\nswitch_pin: ^PC3\ndebounce_delay: 0.2\n')
            text = text[:sensor.start()] + block + text[sensor.end():]
        return text
    if not sensor:
        sensor = section(text, 'filament_switch_sensor toolhead_sensor')
        if not sensor:
            raise ValueError('Missing standard toolhead presence sensor')
        block = sensor[0].replace('[filament_switch_sensor toolhead_sensor]', '[' + SENSOR + ']')
        block = re.sub(r'(?m)^\s*(?:switch_pin|debounce_delay):[^\n]*\n', '', block)
        text = text[:sensor.start()] + block + text[sensor.end():]
    extruder = section(text, 'extruder')
    if not extruder or not re.search(r'(?m)^sensor_pin:\s*PA[12]\s*(?:#.*)?$', extruder[0]):
        raise ValueError('Unknown nozzle wiring; verify PA1 before selecting auxiliary profile')
    block = re.sub(r'(?m)^(sensor_pin:\s*)PA2\b', r'\g<1>PA1', extruder[0])
    text = text[:extruder.start()] + block + text[extruder.end():]
    # Pins must be free in the standard model config, apart from our own section.
    for match in re.finditer(r'(?m)^\s*\w*pin\s*[:=]\s*([^#\n]+)', text):
        if re.search(r'(?<![\w])(?:PA2|PB7)(?![\w])', match[1]):
            raise ValueError('PA2/PB7 already assigned in printer_base.cfg')
    for n in range(4):
        name = 'gcode_macro DOCK_TOOL_' + str(n)
        block = section(text, name)
        anchor = '    FAST_CANCEL_WAIT P={(h_d * 1000)|int}'
        if not block or block[0].count(anchor) != 1:
            raise ValueError('Unsupported docking macro: ' + name)
        patched = block[0].replace(anchor, '    TOOLHEAD_DOCK_HEAT TEMP={normal_temp}\n' + anchor)
        text = text[:block.start()] + patched + text[block.end():]
    for name in ['PARK_TOOL_' + str(n) for n in range(4)] + ['PARK_' + str(n) for n in range(4)]:
        text, count = re.subn(r'(?m)^(\[gcode_macro ' + name + r'\]\ngcode:\n)',
                              r'\1    TOOLHEAD_PARK_OFF\n', text)
        if count != 1:
            raise ValueError('Unsupported parking macro: ' + name)
    return text


def patch_ui(text, edits, variant):
    # Existing experimental installations used both Python quote styles.
    # Normalize only this known, semantically identical gettext expression.
    text = text.replace('_("Not attached")', "_('Not attached')")
    for label in ('"미부착"', "'미부착'"):
        old = label + ' if dev == "heater_generic Toolhead" and temp is None'
        text = text.replace(old, "_('Not attached')" + ' if dev == "heater_generic Toolhead" and temp is None')
    # Remove the exact display hooks from the retired experimental nozzle offset.
    text = text.replace(
        '    def nozzle_display_temperature(self, device):\n'
        '        if device != "extruder":\n'
        '            return None\n'
        '        target = self._printer.get_stat(device, "target")\n'
        '        physical = self._printer.get_stat(device, "physical_target")\n'
        '        corrected = self._printer.get_stat(device, "compensated_temperature")\n'
        '        if all(isinstance(v, (float, int)) for v in (target, physical, corrected)) and physical > target > 0:\n'
        '            return corrected\n'
        '        return None\n\n', '')
    text = text.replace('        corrected = self.nozzle_display_temperature(dev)\n'
                        '        if corrected is not None:\n'
                        '            temp = corrected\n', '')
    text = text.replace('                corrected = self.nozzle_display_temperature(device)\n'
                        '                value = f"{(temp if corrected is None else corrected):.0f}°" if valid else "-"\n',
                        '                value = f"{temp:.0f}°" if valid else "-"\n')
    for index, edit in enumerate(edits if variant == 'toolhead' else reversed(edits), 1):
        before, after = edit
        source, target = (before, after) if variant == 'toolhead' else (after, before)
        if source in text:
            if text.count(source) != 1:
                raise ValueError('Ambiguous UI patch anchor')
            text = text.replace(source, target, 1)
        elif target not in text:
            raise ValueError('Unsupported UI revision at patch %d; preserved without modification' % index)
    return text


def dock_wait_profile(text, patches, variant):
    for name, edits in patches.items():
        match = section(text, 'gcode_macro ' + name)
        if not match:
            raise ValueError('Missing tool-change macro: ' + name)
        block = match[0]
        for _, updated in edits:
            # Normalize older auxiliary macros before applying or reverting the profile.
            if name.startswith('PARK_TOOL_'):
                for legacy_offset in ('5', '25', '40', 'printer.' + LEGACY_AUX_SENSOR + '.park_nozzle_preheat_offset'):
                    legacy = updated.replace('printer.toolhead_auxiliary.park_nozzle_preheat_offset',
                                             legacy_offset)
                    if legacy != updated:
                        block = block.replace(legacy, updated)
            elif name.startswith('DOCK_TOOL_'):
                legacy = updated.replace('TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp}\n',
                                         'TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp} TIMEOUT=60\n')
                if legacy != updated:
                    block = block.replace(legacy, updated)
        try:
            changed = patch_ui(block, edits, variant)
        except ValueError as exc:
            raise ValueError('Unsupported tool-change macro ' + name + ': ' + str(exc)) from exc
        text = text[:match.start()] + changed + text[match.end():]
    return text


PREHEAT_DEFAULTS = ('park_nozzle_preheat_offset', 'sync_manual_preheat')


def apply_release_tuning(content, defaults, preheat_defaults=None, *, fresh=False):
    installed = section(content, AUX[0])
    release = section(defaults, AUX[0])
    shared_preheat = section(preheat_defaults, AUX[0]) if preheat_defaults is not None else release
    if not installed or not release or not shared_preheat:
        raise ValueError('Missing toolhead sensor section')
    block = installed[0]
    block = re.sub(r'(?mi)^[ \t]*(?:' + '|'.join(LEGACY_NOZZLE_OFFSETS) + r')[ \t]*[:=][^\n]*(?:\n|$)', '', block)
    options = []
    for option in ('sensor_pin', 'pullup_resistor', 'sync_manual_preheat', *TOOLHEAD_TUNING):
        pattern = re.compile(r'(?mi)^[ \t]*' + option +
                             r'[ \t]*[:=][ \t]*([^\n]*?)([ \t]+[#;][^\n]*)?[ \t]*(?:\n|$)')
        source = shared_preheat if option in PREHEAT_DEFAULTS else release
        defaults_for_option = pattern.findall(source[0])
        if len(defaults_for_option) != 1:
            raise ValueError('Expected one release setting for ' + option)
        value, comment = defaults_for_option[0]
        existing = pattern.findall(block)
        if existing and option not in TOOLHEAD_TUNING and not (fresh and option in PREHEAT_DEFAULTS):
            value = existing[-1][0]
        options.append(option + ': ' + value + comment + '\n')
        block = pattern.sub('', block)
    return content[:installed.start()] + block.rstrip() + '\n' + ''.join(options) + '\n' + content[installed.end():]


HEADER_GROUP = (
    'include mainsail.cfg', 'include timelapse.cfg', 'include printer_base.cfg',
    'include printer_custom.cfg', 'lugo_tool_temperature', 'fast_cancel', 'print_sensor',
    'exclude_tool_guard', 'include toolhead_auxiliary.cfg', 'lugo_recovery', 'lugo_preanalysis',
)
HEADER_ORDER = HEADER_GROUP + ('probe_auto_recovery', 'mcu CB2', 'mcu', 'virtual_sdcard',
                               'screen_mesh', 'lugo_diagnostics')
HEADER_SECTION = re.compile(r'(?m)^\[([^\]\r\n]+)\][^\r\n]*(?:\r?\n|$)')
AUXILIARY_INCLUDE = 'include toolhead_auxiliary.cfg'


def check_auxiliary_pin(content):
    # Inspect only the active sensor section, never extruder or SAVE_CONFIG.
    body = migrate_auxiliary_section(content.split('#*#', 1)[0])
    if [m[1] for m in HEADER_SECTION.finditer(body)].count(AUX[0]) != 1:
        raise ValueError('Expected one [toolhead_auxiliary] in toolhead_auxiliary.cfg')
    block = section(body, AUX[0])
    values = re.findall(r'(?mi)^[ \t]*sensor_pin[ \t]*[:=]([^\r\n]*)', block[0] if block else '')
    if len(values) != 1 or not re.split('[#;]', values[0])[0].strip():
        raise ValueError('Check sensor_pin in [toolhead_auxiliary] before updating; wiring not inferred')


def existing_auxiliary(home, header):
    # An unused cfg can remain on a standard machine. Do not enable it.
    marker = home / '.local/share/lugoware/variant.json'
    return bool(section(header, AUXILIARY_INCLUDE) or section(header, AUX[0])
                or (marker.is_file() and is_auxiliary(json.loads(marker.read_text())['variant'])))


def repair_rollback_source(home, variant, backup):
    # Config-only updates bypass the common header installer. Repair only a
    # known auxiliary installation with an active detachable sensor base.
    if not is_auxiliary(variant):
        return
    cfg = home / 'printer_data/config'
    path = cfg / 'printer.cfg'
    text = path.read_bytes().decode('utf-8-sig')
    if (section(text, AUXILIARY_INCLUDE) or section(text, AUX[0])
            or section(text, LEGACY_AUX_SENSOR)
            or not section((cfg / 'printer_base.cfg').read_text(encoding='utf-8-sig'), SENSOR)):
        return
    # Never introduce a second include through a user-supplied wildcard.
    from preserve_sensor_pins import sensor_pins
    if sensor_pins(path).get(AUX[0]):
        return
    check_auxiliary_pin((cfg / 'toolhead_auxiliary.cfg').read_text(encoding='utf-8-sig'))
    eol = '\r\n' if '\r\n' in text else '\n'
    commit({path: ('[' + AUXILIARY_INCLUDE + ']' + eol + text).encode()}, backup)


def system_header(home, previous, common):
    # The config worker backs up this intermediate header before activation.
    # It must work even if fetch fails or the worker restores that backup.
    variant = selected(home)
    base = home / 'printer_data/config/printer_base.cfg'
    if not is_auxiliary(variant):
        if (section(previous, AUXILIARY_INCLUDE) or section(previous, AUX[0])
                or (base.is_file() and section(base.read_text(encoding='utf-8-sig'), SENSOR))):
            raise ValueError('Auxiliary wiring conflicts with standard profile; check variant.json')
        return common
    path = base.with_name('toolhead_auxiliary.cfg')
    check_auxiliary_pin(path.read_text(encoding='utf-8-sig'))
    if not section(common, AUXILIARY_INCLUDE):
        common = '[' + AUXILIARY_INCLUDE + ']\n' + common
    return organize_printer_header(common)


def header_layout(base, variant, template):
    match = re.search(r'(?m)^#\s*FLEX4_([MLW])_V\d', base[:8192])
    model = match[1] if match else None
    if template is None:
        return HEADER_ORDER, model
    expected = tuple(name for name in HEADER_ORDER if variant == 'toolhead' or name != AUXILIARY_INCLUDE)
    actual = tuple(m[1] for m in HEADER_SECTION.finditer(template))
    diagnostics = section(template, 'lugo_diagnostics')
    selected_model = re.search(r'(?m)^model:\s*([MLW])\s*$', diagnostics[0]) if diagnostics else None
    if (len(actual) != len(expected) or set(actual) != set(expected)
            or tuple(name for name in actual if name in HEADER_GROUP) != tuple(name for name in expected if name in HEADER_GROUP)
            or model is not None and (selected_model is None or selected_model[1] != model)):
        raise ValueError('Released printer.cfg layout does not match the selected model and variant')
    return actual, model or (selected_model[1] if selected_model else None)


def organize_printer_header(text, order=HEADER_ORDER, model=None):
    marker = '#*# <---------------------- SAVE_CONFIG ---------------------->'
    body, separator, saved = text.partition(marker)
    matches = list(HEADER_SECTION.finditer(body))
    names = [match[1] for match in matches]
    # Leave custom includes in their original precedence and do not merge repeated sections.
    if any(name.startswith('include ') and name not in HEADER_GROUP for name in names):
        return text
    managed = [name for name in names if name in order]
    if not managed or len(managed) != len(set(managed)):
        return text
    eol = '\r\n' if '\r\n' in body else '\n'
    blocks = {}
    remaining = []
    cursor = 0
    for index, match in enumerate(matches):
        name = match[1]
        if name not in order:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        lines = body[match.start():end].splitlines(keepends=True)
        while len(lines) > 1 and (not lines[-1].strip() or lines[-1].lstrip().startswith(('#', ';'))):
            lines.pop()
        block = ''.join(lines).rstrip('\r\n')
        if name == 'lugo_diagnostics' and model is not None:
            block, count = re.subn(r'(?m)^([ \t]*model[ \t]*[:=][ \t]*)[^\r\n]*',
                                   lambda found: found[1] + model, block, count=1)
            if not count:
                block += eol + 'model: ' + model
        blocks[name] = block
        remaining.append(body[cursor:match.start()])
        cursor = match.start() + sum(map(len, lines))
    remaining.append(body[cursor:])
    rest = ''.join(remaining)
    first = HEADER_SECTION.search(rest)
    intro, extra = (rest[:first.start()], rest[first.start():]) if first else (rest, '')
    parts = [intro.strip('\r\n')] if intro.strip() else []
    group = [blocks[name] for name in order if name in HEADER_GROUP and name in blocks]
    if group:
        parts.append(eol.join(group))
    parts.extend(blocks[name] for name in order if name not in HEADER_GROUP and name in blocks)
    if extra.strip():
        parts.append(extra.rstrip('\r\n'))
    return (eol * 2).join(parts) + (eol * 2 if separator else eol) + separator + saved


PARK_PREHEAT_LEGACY = 'next_temp + 25, 298'
PARK_PREHEAT_SETTING = 'next_temp + (ts.park_nozzle_preheat_offset|float), 298'


def standard_park_preheat(base):
    state = section(base, 'gcode_macro TOOL_STATE')
    if state and not re.search(r'(?m)^variable_park_nozzle_preheat_offset[ \t]*:', state[0]):
        head, body = state[0].split('\n', 1)
        state_with_default = head + '\nvariable_park_nozzle_preheat_offset: 0\n' + body
        base = base[:state.start()] + state_with_default + base[state.end():]
    for slot in range(4):
        park = section(base, 'gcode_macro PARK_TOOL_%d' % slot)
        if park and PARK_PREHEAT_LEGACY in park[0]:
            block = park[0].replace(PARK_PREHEAT_LEGACY, PARK_PREHEAT_SETTING)
            base = base[:park.start()] + block + base[park.end():]
    return base


def guarded_home_profile(text, enable):
    for name, raw_home, guarded_home in (
            ('RESUME', 'G28 X Y', 'TOOLHEAD_RESUME_HOME_XY'),
            ('START_PRINT', 'G28', 'TOOLHEAD_START_HOME')):
        macro = section(text, 'gcode_macro ' + name)
        if not macro:
            if enable:
                raise ValueError('Missing macro for guarded homing: ' + name)
            continue
        suffix = r'(?=[ \t]*(?:[#;].*)?$)'
        if enable:
            raw_pattern = r'[ \t]+'.join(map(re.escape, raw_home.split()))
            pattern = r'(?m)^([ \t]+)(?:' + raw_pattern + '|' + guarded_home + ')' + suffix
            block, count = re.subn(pattern, lambda m: m[1] + guarded_home, macro[0])
            if count != 1:
                raise ValueError('Unsupported homing sequence in ' + name)
        else:
            block = re.sub(r'(?m)^([ \t]+)' + guarded_home + suffix,
                           lambda m: m[1] + raw_home, macro[0])
        text = text[:macro.start()] + block + text[macro.end():]
    return text


def toolchange_profile(base, variant, assets):
    # Restore the original patch anchor before switching hardware profiles.
    base = base.replace(PARK_PREHEAT_SETTING, PARK_PREHEAT_LEGACY)
    dock_patches = json.loads((assets / 'dock_wait_patches.json').read_text(encoding='utf-8'))
    if ('TOOLHEAD_WAIT_FOR_PRIME TARGET={slicer_temp}' in base
            or '.park_nozzle_preheat_offset' in base):
        base = dock_temperature_actions(remove_dock_retry(base), False)
        base = dock_wait_profile(base, dock_patches, 'standard')
    base = base_profile(base, variant)
    if variant == 'standard':
        return add_dock_retry(standard_park_preheat(guarded_home_profile(base, False)), assets)
    base = dock_temperature_actions(dock_wait_profile(base, dock_patches, 'toolhead'), True)
    resume = section(base, 'gcode_macro RESUME')
    if not resume:
        raise ValueError('Missing RESUME macro for auxiliary dock safety')
    pattern = r'(?m)^([ \t]*)' + re.escape(RESUME_PAUSED) + r'$'
    guarded, count = re.subn(pattern, lambda m: '\n'.join(
        m[1] + line for line in (RESUME_DOCK_HOLD,
                                 *('  ' + line for line in RESUME_DOCK_CONFIRM),
                                 RESUME_PAUSED.replace(' if ', ' elif '))), resume[0])
    if count != 1:
        raise ValueError('Unsupported RESUME macro for auxiliary dock safety')
    base = base[:resume.start()] + guarded + base[resume.end():]
    return add_dock_retry(guarded_home_profile(base, True), assets, auxiliary=True)


PRIME_EXIT_CHECK = """[gcode_macro _DOCK_CHECK_BEFORE_EXIT]
gcode:
    {% if not printer.fast_cancel.requested and not printer['filament_switch_sensor toolhead_sensor'].filament_detected %}
        {% set slot = params.TOOL|int %}
        {% set route = printer['gcode_macro _TOOL_RETRY_DOCK_XY_T' ~ (slot + 1)] %}
        {% set head = printer.toolhead %}
        {% set origin = printer.gcode_move.homing_origin %}
        {% if 'x' in head.homed_axes and 'y' in head.homed_axes and 'z' in head.homed_axes
              and (head.position.x - route.retry_exit[0])|abs < 0.1
              and (head.position.y - route.retry_y)|abs < 0.1
              and origin.x|abs < 0.1 and origin.y|abs < 0.1 %}
            {% for i in range(1, route.retry_exit|length) %}
                G1 X{route.retry_exit[i]} F{route.retry_exit_feeds[i]}
            {% endfor %}
            M400
            FAST_CANCEL_DOCK_FAILURE
        {% else %}
            TURN_OFF_HEATERS
            BASE_PAUSE
            LUGO_EXIT_TRACE TOOL={slot} EX={route.retry_exit[0]} EY={route.retry_y} PX={head.position.x} PY={head.position.y} AXES={head.homed_axes or "none"} OX={origin.x} OY={origin.y}
            _DOCK_PRIME_ROUTE_ERROR
        {% endif %}
    {% endif %}

[gcode_macro _DOCK_PRIME_ROUTE_ERROR]
gcode:
    {action_raise_error("Dock exit position could not be verified. Check the tool and carriage.")}
"""
PRIME_EXIT_BARRIER = 'M400 # LUGOWARE prime exit sensor checkpoint'


def strip_prime_exit_checkpoint(base):
    base = remove_section(base, 'gcode_macro _DOCK_CHECK_BEFORE_EXIT')
    base = remove_section(base, 'gcode_macro _DOCK_PRIME_ROUTE_ERROR')
    barriers = '(?:M400|' + re.escape(PRIME_EXIT_BARRIER) + ')'
    base = re.sub(r'(?m)^[ \t]*' + barriers + r'[ \t]*\n[ \t]*_DOCK_CHECK_BEFORE_EXIT TOOL=[0-3][ \t]*\n',
                  '', base)
    return re.sub(r'(?m)^[ \t]*' + re.escape(PRIME_EXIT_BARRIER) + r'\n', '', base)


def prime_exit_checkpoint(base, auxiliary):
    base = strip_prime_exit_checkpoint(base)
    updated = base
    for slot in range(4):
        dock_name = 'gcode_macro DOCK_TOOL_%d' % slot
        dock = section(updated, dock_name)
        route = section(updated, 'gcode_macro _TOOL_RETRY_DOCK_XY_T%d' % (slot + 1))
        if dock is None or route is None or 'variable_retry_exit_feeds:' not in route[0]:
            return base
        end = r'(?m)^([ \t]+)(FAST_CANCEL_PRIME STATE=end TOOL=%d EXIT_X=[\d.]+)[ \t]*\n' % slot
        end += r'(?=[ \t]+TOOLHEAD_PRIME_COMPLETE EXIT_X=)' if auxiliary else r'(?=[ \t]+G1 X)'
        def insert(match):
            indent, command = match.groups()
            lines = [command, PRIME_EXIT_BARRIER]
            if not auxiliary:
                lines.append('_DOCK_CHECK_BEFORE_EXIT TOOL=%d' % slot)
            return ''.join(indent + line + '\n' for line in lines)
        block, count = re.subn(end, insert, dock[0])
        if count != 1:
            return base
        updated = updated[:dock.start()] + block + updated[dock.end():]
    if not auxiliary:
        updated = updated.rstrip() + '\n\n' + PRIME_EXIT_CHECK
    return updated


PAUSE_RETURN = 'gcode_macro _PAUSE_RETURN_XY'
PAUSE_RETURN_CALL = '_PAUSE_RETURN_XY'
CANCEL_RETURN_CHECK = '_PAUSE_RETURN_XY PARK_SLOT={tool} CANCEL_CHECK=1'


def pause_return_profile(base, enable):
    # Undo our hooks before reapplying them, including the initial on-device patch.
    if section(base, PAUSE_RETURN):
        base = remove_section(base, PAUSE_RETURN)
        base = re.sub(r'(?m)^([ \t]+)TOOLHEAD_PAUSE_PARK TOOL=([0-3])[ \t]*$',
                      r'\1PARK_TOOL_\2', base)
        base = re.sub(r'(?m)^([ \t]+)_PAUSE_RETURN_XY(?: PARK_SLOT=[0-3])?[ \t]*$',
                      r'\1G1 X0 F40000', base)
        base = re.sub(r'(?m)^([ \t]+)_PAUSE_RETURN_XY EMPTY_PATH=1[ \t]*$',
                      r'\1G1 X0 F40000\n\1SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=-1', base)
        base = re.sub(r'(?m)^[ \t]+' + re.escape(CANCEL_RETURN_CHECK) + r'[ \t]*\n', '', base)
    cancel_return = section(base, 'gcode_macro _FAST_CANCEL_RETURN')
    if cancel_return:
        existing = cancel_return[0]
        original = '{% set x_return = 10.0 %}'
        auxiliary = '{% set x_return = 0.0 %}  # Auxiliary cancel return'
        updated = existing.replace(original, auxiliary) if enable else existing.replace(auxiliary, original)
        base = base[:cancel_return.start()] + updated + base[cancel_return.end():]
    if not enable:
        return base

    exits = []
    edits = {}
    for slot in range(4):
        park = section(base, 'gcode_macro PARK_TOOL_%d' % slot)
        route = section(base, 'gcode_macro _TOOL_RETRY_PARK_XY_T%d' % (slot + 1))
        exit_pattern = (r'(?m)^    G1 Y([0-9.]+) F[^\n]+\n    G1 X\S+ F[^\n]+\n'
                        r'    G1 X([0-9.]+) F[^\n]+\n    M400[ \t]*$')
        park_exit = re.search(exit_pattern, park[0]) if park else None
        route_exit = re.search(exit_pattern, route[0]) if route else None
        if (not park_exit or not route_exit or park_exit.groups() != route_exit.groups()
                or 'FAST_CANCEL_PHASE PHASE=empty TOOL=%d' % slot not in park[0]):
            exits = []
            break
        exits.append((float(park_exit[2]), float(park_exit[1])))

    for action in ('T0', 'T1', 'T2', 'T3', 'A1'):
        name = 'gcode_macro PAUSE_ACTION_' + action
        match = section(base, name)
        pattern = r'(?m)^([ \t]+)G1 X0 F40000[ \t]*$'
        args = ' PARK_SLOT=' + action[1] if action.startswith('T') else ' EMPTY_PATH=1'
        if action == 'A1':
            pattern += r'\n[ \t]+SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=-1[ \t]*$'
        if not match:
            return base
        changed, count = re.subn(pattern, lambda m: m[1] + PAUSE_RETURN_CALL + args, match[0])
        if count != 1:
            return base
        if action.startswith('T'):
            slot = action[1]
            changed = re.sub(r'(?m)^([ \t]+)PARK_TOOL_' + slot + r'[ \t]*$',
                             r'\1TOOLHEAD_PAUSE_PARK TOOL=' + slot, changed)
        edits[name] = changed

    cancel_name = 'gcode_macro _FAST_CANCEL_MOTION'
    cancel = section(base, cancel_name)
    if exits and cancel:
        pattern = r'(?m)^(([ \t]+)PARK_TOOL_\{tool\}[^\n]*\n[ \t]+M400[ \t]*\n)(?=[ \t]+\{% endif %\})'
        changed, count = re.subn(pattern, lambda m: m[1] + m[2] + CANCEL_RETURN_CHECK + '\n', cancel[0])
        if count == 1:
            edits[cancel_name] = changed

    for name, body in edits.items():
        match = section(base, name)
        base = base[:match.start()] + body + base[match.end():]
    return base.rstrip() + '\n\n' + pause_return_macro(exits)


def pause_return_macro(exits):
    return """[gcode_macro _PAUSE_RETURN_XY]
gcode:
    {% set sensor = printer['filament_switch_sensor toolhead_sensor'] %}
    {% set tool = printer['gcode_macro TOOL_STATE'] %}
    {% set head = printer.toolhead %}
    {% set origin = printer.gcode_move.homing_origin %}
    {% set empty_path = params.EMPTY_PATH|default(0)|int %}
    {% set slot = params.PARK_SLOT|default(-1)|int %}
    {% set fault_slot = slot if slot >= 0 else (printer.fast_cancel.tool if printer.fast_cancel.phase in ['docking', 'docked', 'priming', 'dock_sensor_hold', 'parking'] else -1) %}
    {% set cancel_check = params.CANCEL_CHECK|default(0)|int %}
    {% set travel_accel = [10000, printer.configfile.settings.printer.max_accel]|min %}
    {% set uncertain = sensor.filament_detected or (sensor.source|default('') == 'PA2 thermistor' and sensor.state != 'disconnected') %}
    {% set route_name = 'gcode_macro _TOOL_RETRY_DOCK_XY_T' ~ (slot + 1) %}
    {% set route = printer[route_name]|default({}) %}
    {% set wait_y = route.retry_y|default(125)|float %}
    {% set x_in_range = head.axis_minimum.x <= origin.x <= head.axis_maximum.x %}
    {% set y_in_range = head.axis_minimum.y <= wait_y + origin.y <= head.axis_maximum.y %}
    {% set exits = PARK_EXIT_COORDINATES %}
    {% set at_park_exit = slot >= 0 and slot < exits|length and printer.fast_cancel.phase == 'empty' and printer.fast_cancel.tool == slot and tool.is_parked|int and (head.position.x - exits[slot][0])|abs < 0.1 and (head.position.y - exits[slot][1])|abs < 0.1 and origin.x|abs < 0.1 and origin.y|abs < 0.1 %}
    {% if 'x' not in head.homed_axes or 'y' not in head.homed_axes or 'z' not in head.homed_axes or not x_in_range %}
        {action_respond_info("Return skipped: position or X0 clearance could not be verified.")}
    {% elif uncertain and at_park_exit %}
        {% if cancel_check %}
            {action_raise_error("Tool still detected after parking; inspect the head.")}
        {% else %}
            TOOLHEAD_FAULT_RETURN TOOL={slot}
        {% endif %}
    {% elif cancel_check %}
        # Normal cancel still verifies detachment before moving Y.
    {% elif printer.fast_cancel.phase not in ['normal', 'empty'] or uncertain or (not tool.is_parked|int and (slot >= 0 or tool.active_tool|int in [0, 1, 2, 3])) %}
        TOOLHEAD_FAULT_RETURN TOOL={fault_slot}
    {% elif not y_in_range %}
        {action_respond_info("Pause return skipped: the tool wait Y is outside axis limits.")}
    {% else %}
        G90
        M204 S{travel_accel}
        G1 X0 Y{wait_y} F30000
        M204 S{head.max_accel}
        M400
        {% if empty_path %}
            SET_GCODE_VARIABLE MACRO=TOOL_STATE VARIABLE=active_tool VALUE=-1
        {% endif %}
    {% endif %}
""".replace('PARK_EXIT_COORDINATES', repr(exits))


def plan_paused_tools(home, assets, base, variant, screen_override, changes):
    if 'SCREEN_MESH_PREPARE' in base:
        from patch_print_controls import end_print_autosave
        base = end_print_autosave(base)
    config = home / 'printer_data/config'
    available = all(section(base, 'gcode_macro _TOOL_RETRY_%s_XY_T%d' % (action, slot))
                    for slot in range(1, 5) for action in ('DOCK', 'PARK'))
    if not available and not paused_tools.installed(home):
        return base
    if available:
        base = paused_tools.configure(base, variant == 'toolhead')
        runtime = assets.parent.parent / 'panels' / 'runtime'
        if (assets.parent/'panels/runtime').is_dir():
            runtime = assets.parent/'panels/runtime'
        for rel in TOOL_CARD_RUNTIME:
            changes[home / 'KlipperScreen' / rel] = runtime_payload(runtime / rel)
        for rel, name in paused_tools.FILES.items():
            data = (assets.parent / 'paused_tool_service' / name).read_bytes()
            ast.parse(data)
            changes[home / rel] = data
    screen_path = config / 'KlipperScreen.conf'
    screen = screen_override if screen_override is not None else screen_path.read_text(encoding='utf-8')
    changes[screen_path] = paused_tools.menu(screen, available).encode()
    for rel in paused_tools.HOOKS:
        path = home / rel
        old = changes[path].decode() if path in changes else path.read_text(encoding='utf-8')
        new = paused_tools.hooks(old, rel, available)
        ast.parse(new)
        changes[path] = new.encode()
    return base


def option_profile(text, name, option, value, required=True):
    block = section(text, name)
    pattern = r'(?m)^([ \t]*' + re.escape(option) + r'[ \t]*[:=][ \t]*)[^#;\r\n]+'
    if block:
        updated, count = re.subn(pattern, lambda m: m[1] + value + re.search(r'[ \t]*$', m[0])[0], block[0])
        if count == 1:
            return text[:block.start()] + updated + text[block.end():]
        if count > 1:
            raise ValueError('Duplicate option: ' + name + ' / ' + option)
    if required:
        raise ValueError('Missing option: ' + name + ' / ' + option)
    return text


AUX_FAN_SAVE = '    {% set part_fan_pwm = (printer.fan.speed|float * 255)|round(0)|int %}\n    M107\n'
AUX_FAN_RESTORE = '    _RESTORE_TOOLCHANGE_PART_FAN TOOL={next_tool} PWM={part_fan_pwm}\n'
AUX_FAN_MACRO = '''[gcode_macro _RESTORE_TOOLCHANGE_PART_FAN]
gcode:
    {% set tc = printer.fast_cancel %}
    {% set tool = params.TOOL|int %}
    {% set pwm = params.PWM|int %}
    {% if 0 < pwm <= 255 and tc.phase == 'docked' and tc.tool == tool and not tc.requested and not tc.cleaning and printer['gcode_macro TOOL_STATE'].active_tool|int == tool %}
        M106 S{pwm}
    {% endif %}'''
DUTY_CHECK = '{% if target > 0 and duty > 0.85 and rise < 5.0 %}'
AUX_DUTY_CHECK = DUTY_CHECK.replace('and duty', 'and (target - temp) > 5.0 and duty')


def auxiliary_print_profile(base, enabled):
    verifier = section(base, 'verify_heater extruder')
    if verifier:
        backup = re.search(r'(?m)^# lugoware_standard_max_error: ([0-9.eE+-]+)\n', verifier[0])
        if enabled and not backup:
            value = re.search(r'(?m)^max_error[ \t]*[:=][ \t]*([0-9.eE+-]+)', verifier[0])
            if not value:
                raise ValueError('Missing nozzle max_error')
            index = verifier.start() + verifier[0].index('\n') + 1
            base = base[:index] + '# lugoware_standard_max_error: ' + value[1] + '\n' + base[index:]
        if enabled or backup:
            base = option_profile(base, 'verify_heater extruder', 'max_error', '400' if enabled else backup[1])
        if not enabled and backup:
            base = base.replace(backup[0], '', 1)
    elif enabled:
        raise ValueError('Missing nozzle heater verification')

    base = remove_section(base, 'gcode_macro _RESTORE_TOOLCHANGE_PART_FAN')
    duty = section(base, 'delayed_gcode duty_guard_check')
    if duty:
        block = duty[0].replace(AUX_DUTY_CHECK, DUTY_CHECK)
        if enabled:
            if block.count(DUTY_CHECK) != 1:
                raise ValueError('Unsupported nozzle duty guard')
            block = block.replace(DUTY_CHECK, AUX_DUTY_CHECK)
        warning = re.compile(r'{% if cnt == (?:6|9) %}')
        block = warning.sub('{% if cnt == 6 %}', block)
        block = block.replace('without temp rise (90 sec)', 'without temp rise (1 min)')
        base = base[:duty.start()] + block + base[duty.end():]
    change = section(base, 'gcode_macro CHANGE_TOOL')
    if enabled and (not change or not duty):
        raise ValueError('Missing toolchange or nozzle duty guard')
    if change:
        block = change[0].replace(AUX_FAN_SAVE, '').replace(AUX_FAN_RESTORE, '')
        if enabled:
            start = '    {% if st.active_tool|int != next_tool %}\n'
            end = r'(?m)^    M220 S\{\(sf \* 100\)\|round\(1\)\}[^\n]*\n'
            if block.count(start) != 1:
                raise ValueError('Unsupported toolchange fan start')
            block = block.replace(start, start + AUX_FAN_SAVE)
            block, count = re.subn(end, lambda m: m[0] + AUX_FAN_RESTORE, block)
            if count != 1:
                raise ValueError('Unsupported toolchange fan restore point')
            block = block.rstrip() + '\n\n' + AUX_FAN_MACRO + '\n\n'
        base = base[:change.start()] + block + base[change.end():]
    return base


def heater_pin(content, name=AUX[1]):
    heater = section(content, name)
    if not heater:
        return None
    found = re.search(r'(?m)^[ \t]*heater_pin[ \t]*[:=][ \t]*([^\s#;]+)', heater[0])
    return found[1] if found else None


def merge_auxiliary_release(content, defaults, preheat_defaults=None):
    # Start with the installed file so device-specific options and sections survive.
    defaults = migrate_auxiliary_section(defaults.rstrip() + '\n')
    fresh = content is None
    content = defaults if fresh else migrate_auxiliary_section(content)
    content = apply_release_tuning(content, defaults, preheat_defaults, fresh=fresh)
    heater = section(defaults, AUX[1])
    if not heater or not section(content, AUX[1]):
        raise ValueError('Missing auxiliary heater section')
    config = configparser.RawConfigParser(inline_comment_prefixes=('#', ';'))
    config.read_string(heater[0])
    pid = {name: config.get(AUX[1], name) for name in TOOLHEAD_PID}
    if pid['control'] != 'pid':
        raise ValueError('Released auxiliary heater must use PID control')
    verifier = 'verify_heater Toolhead'
    max_error = '400'
    block = section(content, verifier)
    if block is None:
        content = content.rstrip() + f'\n\n[{verifier}]\nmax_error: {max_error}\n'
    elif re.search(r'(?m)^[ \t]*max_error[ \t]*[:=]', block[0]):
        content = option_profile(content, verifier, 'max_error', max_error)
    else:
        line = content.index('\n', block.start()) + 1
        content = content[:line] + f'max_error: {max_error}\n' + content[line:]
    for name in ('gcode_macro TOOLHEAD_IDLE_STATE', 'delayed_gcode turn_off_toolhead'):
        macro = section(defaults, name)
        if not macro:
            raise ValueError('Missing auxiliary heater macro: ' + name)
        content = remove_section(content, name).rstrip() + '\n\n' + macro[0]
    return pid_profile(content, AUX[1], pid)


NOZZLE_VERIFY_PATH = Path("klipper/klippy/extras/verify_heater.py")
NOZZLE_DOCK_MONITOR = '''        if self.heater_name == 'extruder' and target > 0.:
            auxiliary = self.printer.lookup_object('toolhead_auxiliary', None)
            adapter = getattr(auxiliary, 'heater_adapter', None)
            monitor = getattr(adapter, 'nozzle_dock_heating_ok', None)
            if monitor is not None:
                dock_ok = monitor(eventtime, temp, target, target - self.hysteresis)
                if dock_ok is False:
                    return self.heater_fault()
                if dock_ok is True:
                    self.approaching_target = self.starting_approach = False
                    self.error = 0.
                    self.last_target = target
                    return eventtime + 1.
'''
PREVIOUS_NOZZLE_DOCK_MONITOR = NOZZLE_DOCK_MONITOR.replace(
    '                    self.error = 0.\n', '', 1)
LEGACY_NOZZLE_DOCK_MONITOR = '''        deferred = False
        if (self.heater_name == 'extruder' and target > 0.
                and temp < target - self.hysteresis
                and not self.approaching_target and self.last_target == target):
            auxiliary = self.printer.lookup_object('toolhead_auxiliary', None)
            adapter = getattr(auxiliary, 'heater_adapter', None)
            defer = getattr(adapter, 'defer_nozzle_hold_fault', None)
            deferred = bool(defer and defer(eventtime, temp, target))
        if deferred != self.dock_hold_deferred:
            logging.info("Nozzle dock maintenance %s at %.1f/%.1fC (error %.1f)",
                         'deferred' if deferred else 'resumed', temp, target, self.error)
            self.dock_hold_deferred = deferred
        if deferred:
            # Preserve pre-existing error; do not carry the cold-tool sag into printing.
            return eventtime + 1.
'''


def patch_nozzle_verifier(source, enabled):
    # Migrate the previous device-only patch without altering unrelated checks.
    source = source.replace(NOZZLE_DOCK_MONITOR, '').replace(PREVIOUS_NOZZLE_DOCK_MONITOR, '')
    if LEGACY_NOZZLE_DOCK_MONITOR in source:
        source = source.replace(LEGACY_NOZZLE_DOCK_MONITOR, '')
        source = source.replace('        self.dock_hold_deferred = False\n', '')
    if not enabled:
        return source
    anchor = '        if temp >= target - self.hysteresis or target <= 0.:\n'
    if source.count(anchor) != 1:
        raise ValueError('Unsupported Klipper nozzle heater verification code')
    return source.replace(anchor, NOZZLE_DOCK_MONITOR + anchor, 1)


DOCK_BLOCK = re.compile(
    r'(?ms)^\[gcode_macro ((?:(?:DOCK|PARK)_(?:TOOL_)?|Prime_Calibrate_)[0-3]'
    r'|_TOOL_RETRY_(?:DOCK|PARK)_XY_T[1-4]|CHANGE_TOOL|PARK_CURRENT|UNPARK'
    r'|PREPARE_ACTION|_PAUSE_RETURN_XY)\][^\n]*\n.*?(?=^\[|^#\*#|\Z)')
DOCK_GUARD = re.compile(r'(?i)\b(?:FAST_CANCEL\w*|_DOCK_CHECK_BEFORE_EXIT|_DOCK_PRIME_ROUTE_ERROR'
                   r'|TOOLHEAD_\w+|CHECK_TOOL_STATE|TURN_OFF_HEATERS|BASE_PAUSE'
                   r'|PRINT_SENSOR_\w+|M400|action_raise_error)\b')


def dock_profile(text):
    tag = re.search(r'(?m)^#\s*FLEX4_([MLW])_V([23])\.', text[:8192])
    if not tag:
        return None
    model, version = tag.groups()
    if '# LUGOWARE_W_LEGACY' in text[:8192]:
        return 'Wlegacy' if model == 'W' and version == '2' else None
    return model + ('standard' if version == '2' else 'toolhead')


def dock_digest(body):
    return hashlib.sha256(body.rstrip().encode()).hexdigest()


def dock_guards(body):
    return [token.upper() for line in body.splitlines()
            for token in DOCK_GUARD.findall(line.split('#', 1)[0].split(';', 1)[0])]


def dock_previous(home, live):
    # Full installation replaces the live file before variant processing.
    for env, suffix in [('LUGOWARE_COMPANY_BACKUP', 'profile-original/printer_data/config'),
                        ('BACKUP_DIR', 'config')]:
        root = Path(os.environ.get(env, ''))
        if (root.parent != home/'lugoware_backups' or root.resolve() != root
                or (env == 'LUGOWARE_COMPANY_BACKUP' and not root.name.startswith('company-'))):
            continue
        path = root/suffix/'printer_base.cfg'
        if path.is_file() and path.resolve() == path:
            return path.read_text(encoding='utf-8-sig')
    return live


# Data only. Never include this file in Klipper or execute local macro text.
def station_error(home):
    messages = {
        'ko': '도킹·파킹 좌표와 속도를 확인하세요',
        'en': 'Check dock and park coordinates and speeds',
        'zh': '请检查取放工具坐标和速度',
        'zh_tw': '請檢查取放工具座標和速度',
        'ja': '着脱位置と速度を確認してください',
        'es': 'Compruebe las coordenadas y velocidades de acople y estacionamiento',
    }
    try:
        text = (home/'printer_data/config/KlipperScreen.conf').read_text(encoding='utf-8-sig')
        languages = re.findall(r'(?mi)^(?:#~#)?[ \t]*language[ \t]*[:=][ \t]*([\w-]+)', text)
    except (OSError, UnicodeError):
        languages = []
    lang = languages[-1] if languages else 'system_lang'
    if lang == 'system_lang':
        lang = os.environ.get('LANG', 'en').split('.')[0]
    lang = lang.lower().replace('-', '_')
    code = lang if lang in messages else lang.split('_')[0]
    return 'tool_position.cfg · ' + messages.get('ja' if code == 'jp' else code, messages['en'])


class LegacyPositions:
    """Bind the reviewed W legacy template to its per-station numeric positions."""
    motion = re.compile(r'(?mi)^[ \t]*G0?[01][ \t]+[^#;\n]*')
    axis = re.compile(r'(?i)(?<!\S)([XY])([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)')
    header = 'Wlegacy.1'

    def require(self, ok, detail):
        if not ok:
            raise ValueError(self.error + ' · ' + detail)

    def moves(self, block):
        result = []
        for line in self.motion.finditer(block):
            tokens = list(self.axis.finditer(line[0]))
            if re.search(r'(?i)(?<!\S)[XY]', self.axis.sub('', line[0])):
                self.require(False, block.splitlines()[0])
            if tokens:
                row = {}
                for token in tokens:
                    key = token[1].lower()
                    self.require(key not in row, block.splitlines()[0])
                    row[key] = (token[2], line.start()+token.start(2), line.start()+token.end(2))
                result.append(row)
        return result

    @staticmethod
    def groups(slot):
        # Zero-based XY move indices, not line numbers. T3's manual pickup
        # intentionally differs from the printing route at three points.
        i = str(slot)
        tool = 'T' + str(slot+1)
        return [
            ('DOCK_TOOL_'+i, 'dock', list(range(65))),
            ('PARK_TOOL_'+i, 'park', list(range(9))),
            ('_TOOL_RETRY_DOCK_XY_'+tool, 'dock', list(range(60))),
            ('_TOOL_RETRY_PARK_XY_'+tool, 'park', list(range(9))),
            ('DOCK_'+i, 'dock', list(range(35))+[58, None, None]),
            ('Prime_Calibrate_'+i, 'dock', [58,59]+list(range(13))+[58,59]),
            ('PARK_'+i, 'park', [{'x':('dock',59),'y':('dock',58)},3,5,6,7,8,None,
                                  0,{'y':('park',2)},3,5,6,7,8,None])]

    def __init__(self, home, source, assets):
        self.error = station_error(home)
        self.path = home/'printer_data/config/tool_position.cfg'
        self.require(not self.path.is_symlink() and self.path.resolve() == self.path, 'path')
        db = json.loads((assets/'dock_retry_paths.json').read_bytes())['installed_stock']
        stock = {n:db['blocks'][h] for n,h in db['profiles']['Wlegacy'].items()}
        edits = {}
        if dock_profile(source) == 'Wlegacy' and not self.path.exists():
            for match in DOCK_BLOCK.finditer(source):
                name = match[1]
                if name in stock and dock_digest(match[0]) not in db['known']['Wlegacy'][name]:
                    self.require(name not in edits, name)
                    edits[name] = match[0]
        self.defaults, self.links, self.values = {}, {}, {}
        for slot in range(4):
            for name, family, indices in self.groups(slot):
                rows = self.moves(stock[name])
                live = self.moves(edits[name]) if name in edits else rows
                self.require(len(rows) == len(indices) == len(live), name)
                links = self.links[name] = []
                for j,(row, actual, index) in enumerate(zip(rows, live, indices)):
                    self.require(row.keys() == actual.keys(), name)
                    link = {}
                    links.append(link)
                    for axis,(raw,_,_) in row.items():
                        ref = index.get(axis) if isinstance(index,dict) else (family,index)
                        group, step = ref or (None,None)
                        key = (group+'_%02d_' % (step+1)+axis) if step is not None else None
                        default = float(raw)
                        station = 'T%d' % (slot+1)
                        if key is None or self.defaults.get((station,key),default) != default:
                            key = '%s_%02d_%s' % (name.lower(),j+1,axis)
                        coord = link[axis] = (station,key)
                        self.defaults[coord] = default
                        val = float(actual[axis][0])
                        if val != default:
                            self.require(self.values.get(coord,val) == val, station+'.'+key)
                            self.values[coord] = val
        for name in ('CHANGE_TOOL', 'PREPARE_ACTION'):
            key = ('common', name.lower()+'_x')
            self.links[name] = [{'x': key}]
            self.defaults[key] = 334.
            if name in edits:
                rows = self.moves(edits[name])
                self.require(len(rows)==1 and set(rows[0])=={'x'}, name)
                self.values[key] = float(rows[0]['x'][0])
        if self.path.exists():
            self.require(self.path.is_file() and self.path.stat().st_size < 65536, 'file')
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read_string(self.path.read_text(encoding='utf-8-sig'))
                self.require(not parser.defaults() and set(parser.sections()) ==
                             {self.header+'.T%d'%n for n in range(1,5)} | {self.header+'.common'}, 'Wlegacy')
                fields = {(s.split('.')[-1],k):v for s in parser.sections() for k,v in parser.items(s)}
                self.require(fields.keys() == self.defaults.keys(), 'T1–T4')
                for coord, raw in fields.items():
                    self.require(re.fullmatch(r'\d+(?:\.\d{1,4})?', raw), '.'.join(coord))
                    self.values[coord] = float(raw)
            except (configparser.Error, UnicodeError) as exc:
                raise ValueError(self.error) from exc
        for coord, original in self.defaults.items():
            val = self.values.setdefault(coord,original)
            # Never cross stations or expand the verified service envelope.
            self.require(abs(val-original) <= 3 and round(val,4) == val
                         and 10 <= val <= (379 if coord[1].endswith('_x') else 255), '.'.join(coord))
        self.ends = {}
        for slot in range(1,5):
            station = 'T%d'%slot
            def read(key):
                return self.values[station,key]
            dock = read('dock_60_x')
            exits = tuple(read('dock_%02d_x'%j) for j in (63,64,65))
            park = read('park_09_x')
            self.require(dock > exits[0] > exits[1] > exits[2] and
                         read('park_06_x') > read('park_08_x') > park, station)
            for j in (10,12,14,16,28,30,32,34):
                self.require(read('dock_%02d_y'%j) > read('dock_%02d_y'%(j+1)), station)
            self.ends[station] = dock, exits, park

    @staticmethod
    def number(v):
        return ('%.4f'%v).rstrip('0').rstrip('.')

    def serialize(self):
        lines = []
        for station in ('common','T1','T2','T3','T4'):
            lines.append('['+self.header+'.'+station+']')
            for (tool,key) in self.defaults:
                if tool == station:
                    lines.append(key+' = '+self.number(self.values[tool,key]))
            lines.append('')
        return '\n'.join(lines).encode()

    @staticmethod
    def digest(block):
        body = block.split('gcode:\n',1)[1].strip()
        return hashlib.sha256('\n'.join(l.strip() for l in body.splitlines()).encode()).hexdigest()

    def render(self, text, changes):
        from install_xy import LEGACY_PINS
        seen = set()
        self.pins = {}
        def update(match):
            name, block = match[1],match[0]
            if name not in self.links:
                return block
            rows = self.moves(block)
            self.require(name not in seen and len(rows)==len(self.links[name]), name)
            seen.add(name)
            retry = name.startswith('_TOOL_RETRY_')
            if retry:
                route = name[len('_TOOL_RETRY_'):]
                self.require(self.digest(block) == LEGACY_PINS[route], name)
            replacements = []
            for row,link in zip(rows,self.links[name]):
                self.require(row.keys()==link.keys(), name)
                for axis,(value,a,b) in row.items():
                    coord = link[axis]
                    self.require(float(value)==self.defaults[coord],name)
                    if self.values[coord] != float(value):
                        replacements.append((a,b,self.number(self.values[coord])))
            for a,b,value in reversed(replacements):
                block = block[:a]+value+block[b:]
            if name in ('CHANGE_TOOL', 'PREPARE_ACTION'):
                return block
            tool = 'T%d'%(int(name[-1]) + (0 if retry else 1))
            dock, exits, park = self.ends[tool]
            if name.startswith('DOCK_TOOL_'):
                block,n = re.subn(r'(?m)(FAST_CANCEL_PRIME STATE=end TOOL=\d EXIT_X=)[\d.]+',
                                   lambda m:m[1]+self.number(exits[0]),block)
                self.require(n==1,name)
            if retry:
                if route.startswith('DOCK'):
                    fields = dict(retry_x=dock,retry_y=self.values[tool,'dock_59_y'],retry_exit=exits)
                else:
                    tail = self.moves(block)[-4:]
                    fields = dict(park_exit=tuple((float(row[axis][0]),feed)
                                  for row,axis,feed in zip(tail,'xyxx',(3000,3000,5000,10000))))
                for key,value in fields.items():
                    block,n = re.subn(r'(?m)^variable_'+key+r':.*$', 'variable_'+key+': '+repr(value),block)
                    self.require(n==1,name)
                self.pins[route] = self.digest(block)
            return block
        text = DOCK_BLOCK.sub(update,text)
        self.require(seen==self.links.keys() and self.pins.keys()==LEGACY_PINS.keys(), 'T1–T4')
        text = re.sub(r'(?m)^([ \t]*EXCLUDE_TOOL_PREPARE [^\n]*\bAPPROACH_X=)[\d.]+',
                      lambda m:m[1]+self.number(self.values['common','change_tool_x']),text)
        if not self.path.exists():
            changes[self.path] = self.serialize()
        return text

    def bind(self, home, changes):
        # Generated only from validated numbers and the pinned factory template.
        path = home/'flex_xy151/route_pins.py'
        self.require(path in changes, 'route_pins')
        changes[path] = ('PINS = %r\nAUX_PINS = {}\nSTATIONS = %r\n'
                         % (self.pins,self.ends)).encode()



def manual_feed_block(name, body):
    if name in ('DOCK_0', 'DOCK_1'):
        return re.sub(r'(?m)^([ \t]*G1 X(?:220|320) )F5000(?=[ \t]*\n\s*G1 X(?:115|165) Y115 F30000\b)',
                      r'\g<1>F15000', body)
    if name == 'Prime_Calibrate_2':
        return re.sub(r'(?m)^([ \t]*G1 X334 Y101 )F40000(?=[ \t]*$)', r'\g<1>F30000', body)
    return body


def manual_feeds(text):
    return DOCK_BLOCK.sub(lambda m: manual_feed_block(m[1], m[0]), text)


class LocalDock:
    def __init__(self, source, key):
        self.key = key
        self.stock = {}
        self.edits = {}
        if not key or dock_profile(source) != key or 'variable_retry_exit_feeds:' not in source:
            return
        db = json.loads((Path(__file__).with_name('toolhead_variant') / 'dock_retry_paths.json').read_bytes())['installed_stock']
        self.stock = {name: db['blocks'][code] for name, code in db['profiles'][key].items()}
        for m in DOCK_BLOCK.finditer(source):
            name, body = m[1], m[0]
            if name not in self.stock or dock_digest(body) in db['known'][key][name]:
                continue
            expected = manual_feed_block(name, self.stock[name])
            if key.endswith('toolhead') and name.startswith('DOCK_TOOL_'):
                expected = clean_aux_dock(expected)
            if dock_digest(body) != dock_digest(expected):
                self.edits[name] = body

    def prepare(self, base):
        # Run the normal installers on canonical inputs. Do not derive trusted
        # calibration fingerprints from local commands or modify the originals.
        if not self.edits or dock_profile(base) != self.key or 'variable_retry_exit_feeds:' not in base:
            return base
        return DOCK_BLOCK.sub(lambda m: self.stock.get(m[1], m[0]), base)

    def merge(self, text):
        if not self.edits or dock_profile(text) != self.key:
            return text

        def restore(m):
            local = self.edits.get(m[1])
            if local is None or dock_guards(local) != dock_guards(m[0]):
                return m[0]
            # Preserve a legacy-to-legacy merge verbatim. Only migrate comments
            # when the destination is the cleaned auxiliary template.
            if (self.key.endswith('toolhead') and m[1].startswith('DOCK_TOOL_')
                    and _DOCK_WAIT_COMMENT not in m[0] and _DOCK_SET_COMMENT not in m[0]):
                local = clean_aux_dock(local)
            return local.rstrip('\n') + m[0][len(m[0].rstrip('\n')):]

        return DOCK_BLOCK.sub(restore, text)


def plan(home, variant, assets, base_override=None, screen_override=None, auxiliary_override=None,
         header_template=None):
    if variant not in VARIANTS:
        raise ValueError('Invalid variant')
    profile = variant
    nozzle_pid = NOZZLE_PID
    toolhead_pid = TOOLHEAD_PID
    config = home / 'printer_data/config'
    header_path = config / 'printer.cfg'
    original_header = header_path.read_bytes().decode('utf-8')
    header = migrate_auxiliary_section(original_header)
    base_path = config / 'printer_base.cfg'
    base = base_override if base_override is not None else base_path.read_text(encoding='utf-8')
    order, model = header_layout(base, variant, header_template)
    legacy = legacy_selected(home, variant, model)
    if legacy:
        legacy_payload(assets)
    elif os.environ.get('LUGOWARE_PROFILE') == 'default' and stored_profile(home) == 'w_legacy':
        # Restore the stock XY directions, PT1000 curve and extruder current.
        base = legacy_electrical(base, False)
        if LEGACY_TAG in base:
            raise ValueError(PROFILE_ERROR)
    key = model and model + ('legacy' if legacy else variant)
    live = base_path.read_text(encoding='utf-8-sig') if base_path.is_file() else ''
    previous_base = dock_previous(home, live)
    positions = LegacyPositions(home, previous_base, assets) if legacy else None
    local = LocalDock(previous_base, key)
    if legacy and dock_profile(base) == 'Wlegacy':
        db = json.loads((assets/'dock_retry_paths.json').read_bytes())['installed_stock']
        templates = {k:db['blocks'][h] for k,h in db['profiles']['Wlegacy'].items()}
        base = DOCK_BLOCK.sub(lambda m:templates.get(m[1],m[0]),base)
    else:
        base = local.prepare(base)
    motion = None
    if key and model in ('M','L','W') and (dock_profile(base) or '[gcode_macro DOCK_TOOL_0]' in base):
        from rack_motion import Motion
        motion = Motion(home, assets, key, previous_base, positions)
        # Rebuild executable recovery paths exclusively from release templates.
        local.edits = {k:v for k,v in local.edits.items() if not k.startswith('_TOOL_RETRY_')}
    marker = home / '.local/share/lugoware/variant.json'
    previous = json.loads(marker.read_text())['variant'] if marker.exists() else None
    if previous is not None and previous not in VARIANTS:
        raise ValueError('Unsupported stored hardware profile')
    experimental = bool(section(header, AUX[0]) or section(base, SENSOR)
                        or '[include toolhead_auxiliary.cfg]' in header)
    changes = {}
    verifier = home / NOZZLE_VERIFY_PATH
    if verifier.is_file():
        current_verifier = verifier.read_text(encoding='utf-8')
        updated_verifier = patch_nozzle_verifier(current_verifier, is_auxiliary(profile))
        if current_verifier != updated_verifier:
            ast.parse(updated_verifier)
            changes[verifier] = updated_verifier.encode()
    if variant == 'standard' and not is_auxiliary(previous) and not experimental:
        organized = organize_printer_header(legacy_header(header) if legacy else header, order, model)
        if organized != original_header:
            changes[header_path] = organized.encode()
        changes[marker] = json.dumps({'variant': variant}).encode()
        new = paused_tools.strip_config(prepare_extrusion_distance(strip_prime_exit_checkpoint(base)))
        new = add_dock_retry(standard_park_preheat(guarded_home_profile(new, False)), assets)
        new = prime_exit_checkpoint(new, False)
        new = pause_return_profile(new, False)
        if legacy:
            new = apply_legacy(new, assets)
            changes[marker] = LEGACY_MARK
        new = plan_paused_tools(home, assets, new, variant, screen_override, changes)
        new = positions.render(manual_feeds(new), changes) if legacy else local.merge(manual_feeds(new))
        if motion:
            new = motion.render(new, changes)
        if motion or local.edits or new != base or legacy or stored_profile(home) == 'w_legacy':
            changes[base_path] = new.encode()
        changes.update(install_design3.plan(home / 'KlipperScreen'))
        from install_xy import integrate
        if legacy:
            integrate(home, changes, model, False, legacy=True)
            positions.bind(home, changes)
        else:
            integrate(home, changes, model, False)
        if motion:
            motion.bind(changes)
        return changes
    auxiliary = config / 'toolhead_auxiliary.cfg'
    if variant == 'toolhead':
        blocks = [section(header, name) for name in AUX]
        if all(blocks):
            content = ''.join(match[0] for match in blocks)
        elif auxiliary.exists():
            content = auxiliary.read_text(encoding='utf-8-sig')
        else:
            content = None
        release_defaults = (assets / 'toolhead_auxiliary.cfg').read_text(encoding='utf-8')
        defaults = auxiliary_override if auxiliary_override is not None else release_defaults
        merged = merge_auxiliary_release(content, defaults, release_defaults)
        if (heater_pin(merged) or '').lstrip('!^~') in ('PC5', 'PA7'):
            raise ValueError('Auxiliary heater pin conflicts with the dual nozzle. Check hardware before installation.')
        # Retire only the old pilot pair on stock installations. Keep the
        # parser and any shorter safety deadline or custom provider settings.
        pilot = section(merged, AUX[0])
        extras = home / 'klipper/klippy/extras'
        if (pilot and extras.is_dir() and not list(extras.glob('lugo_verified_prime*'))
                and 'lugo_verified_prime' not in header + base + merged):
            pair = r'(?mi)^drop_recovery:[ \t]*true[ \t]*\ndrop_observe_seconds:[ \t]*10(?:\.0+)?[ \t]*\n'
            merged = merged[:pilot.start()] + re.sub(pair, '', pilot[0]) + merged[pilot.end():]
        check_auxiliary_pin(merged)
        changes[auxiliary] = merged.encode()
    for name in AUX:
        header = remove_section(header, name)
    if variant == 'standard':
        # SAVE_CONFIG may have written heater PID into the generated trailer.
        header = re.sub(r'(?ms)^#\*# \[heater_generic Toolhead\]\n.*?(?=^#\*# \[|\Z)', '', header)
    header = re.sub(r'(?m)^\[include toolhead_auxiliary.cfg\]\s*\n', '', header)
    if variant == 'toolhead':
        header = '[include toolhead_auxiliary.cfg]\n' + header
    changes[header_path] = organize_printer_header(
        nozzle_header_profile(header, variant, nozzle_pid, toolhead_pid), order, model).encode()
    if legacy:
        changes[header_path] = legacy_header(changes[header_path].decode()).encode()
    if variant == 'toolhead':
        names = [m[1] for m in HEADER_SECTION.finditer(changes[header_path].decode().partition('#*#')[0])]
        if names.count(AUXILIARY_INCLUDE) != 1:
            raise ValueError('Expected one active include for toolhead_auxiliary.cfg')
    base = strip_prime_exit_checkpoint(base)
    base = toolchange_profile(paused_tools.strip_config(prepare_extrusion_distance(base)), variant, assets)
    base = prime_exit_checkpoint(base, variant == 'toolhead')
    if variant == 'toolhead' or is_auxiliary(previous):
        base = auxiliary_print_profile(base, variant == 'toolhead')
    base = pause_return_profile(base, variant == 'toolhead')
    patches = json.loads((assets / 'ui_patches.json').read_text(encoding='utf-8'))
    for rel, edits in patches.items():
        if install_design3.managed(rel):
            continue  # Profile-neutral phase-1 UI is installed after hardware hooks.
        path = home / rel
        old = path.read_text(encoding='utf-8')
        if rel == 'KlipperScreen/panels/tool_prepare.py' and 'from ks_includes.lugo_tool_cards import ' in old:
            continue  # Shared panel already queries current state before preparation motions.
        try:
            new = patch_ui(old, edits, variant)
        except ValueError as exc:
            raise ValueError('%s: %s' % (rel, exc)) from exc
        ast.parse(new)
        changes[path] = new.encode()
    if legacy:
        base = apply_legacy(base, assets)
    base = plan_paused_tools(home, assets, base, variant, screen_override, changes)
    result = positions.render(manual_feeds(base), changes) if legacy else local.merge(manual_feeds(base))
    changes[base_path] = (motion.render(result, changes) if motion else result).encode()
    if variant == 'toolhead':
        for name in TOOLHEAD_MODULES:
            data = (assets / name).read_bytes()
            ast.parse(data)
            changes[home / 'klipper/klippy/extras' / name] = data
        for lang, value in json.loads((assets / 'translations.json').read_text(encoding='utf-8')).items():
            path = home / 'KlipperScreen/ks_includes/screen_locales' / (lang + '.json')
            catalog = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            catalog['Not attached'] = value
            changes[path] = json.dumps(catalog, ensure_ascii=False, indent=2).encode()
    index = home / 'mainsail/index.html'
    text = index.read_text(encoding='utf-8')
    text = re.sub(r'<script\b[^>]*\bsrc=["\'][^"\']*lugoware-toolhead-temperature\.js[^"\']*["\'][^>]*>\s*</script>', '', text)
    if variant == 'toolhead':
        if '</body>' not in text:
            raise ValueError('Unsupported Mainsail index')
        text = text.replace('</body>', '<script defer src="./lugoware-toolhead-temperature.js?v=1.2.58"></script></body>')
        source = (assets / 'lugoware-toolhead-temperature.js').read_bytes()
        catalog = json.loads((assets / 'notice_locales.json').read_text(encoding='utf-8'))
        changes[home / 'mainsail/lugoware-toolhead-temperature.js'] = source.replace(
            b'/* LUGOWARE_NOTICE_DATA */ null', json.dumps(catalog, ensure_ascii=True).encode())
    changes[index] = text.encode()
    # Unused module files/auxiliary cfg remain for rollback, but no config loads
    # them in standard mode. The Mainsail script is likewise not included.
    changes.update(install_design3.plan(home / 'KlipperScreen'))
    changes[marker] = json.dumps({'variant': profile}).encode()
    from install_xy import integrate
    if legacy:
        changes[marker] = LEGACY_MARK
        integrate(home, changes, model, False, legacy=True)
        positions.bind(home, changes)
    else:
        integrate(home, changes, model, is_auxiliary(profile))
    if motion:
        motion.bind(changes)
    return changes


def desired_mode(path):
    # Only these public web assets require nginx access. Never relax secrets,
    # printer configs, backups or the company's restrictive process umask.
    if (path.parent.name == 'mainsail' or (os.environ.get('MAINSAIL_DIR') and
            path.parent == Path(os.environ['MAINSAIL_DIR']))) and path.name in (
            'index.html', 'lugoware-toolhead-temperature.js', 'lugoware-xy.js'):
        return 0o644
    return stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600


def commit(changes, backup):
    # Do not manufacture file events for already-current config/UI files.
    changes = {p: data for p, data in changes.items()
               if not p.is_file() or p.read_bytes() != data
               or (os.name == 'posix' and stat.S_IMODE(p.stat().st_mode) != desired_mode(p))}
    backup.mkdir(parents=True, exist_ok=False)
    previous = {p: p.read_bytes() if p.exists() else None for p in changes}
    previous_modes = {p: stat.S_IMODE(p.stat().st_mode) if p.exists() else None for p in changes}
    manifest = []
    for i, (path, data) in enumerate(previous.items()):
        manifest.append({'path': str(path), 'backup': str(i) if data is not None else None,
                         'mode': previous_modes[path]})
        if data is not None:
            (backup / str(i)).write_bytes(data)
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    touched = []
    try:
        for index, (path, data) in enumerate(changes.items()):
            path.parent.mkdir(parents=True, exist_ok=True)
            # A staging file inside config produces a move_file notification.
            # Mainsail's move handler appends it even if the destination exists.
            # Stage in our unwatched backup directory: rename remains atomic,
            # while Moonraker emits create_file (Mainsail's idempotent upsert).
            if path.parent.stat().st_dev != backup.stat().st_dev:
                raise ValueError('Variant backup and destination must share a filesystem')
            tmp = backup / ('.variant-stage-' + str(index))
            tmp.write_bytes(data)
            tmp.chmod(desired_mode(path))
            os.replace(tmp, path)
            touched.append(path)
    except Exception:
        for path in reversed(touched):
            if previous[path] is None:
                path.unlink()
            else:
                path.write_bytes(previous[path])
                path.chmod(previous_modes[path])
        raise


def apply(home, variant, backup, base_override=None):
    assets = Path(__file__).with_name('toolhead_variant')
    repo = home / 'lugoware_config'
    auxiliary_path = model_cfg_path(repo, variant, None, 'toolhead_auxiliary.cfg')
    auxiliary = auxiliary_path.read_text(encoding='utf-8-sig') if auxiliary_path else None
    template_path = model_cfg_path(repo, variant, None if is_auxiliary(variant) else 'printer_header.cfg',
                                'printer_header_toolhead.cfg')
    template = template_path.read_text(encoding='utf-8-sig') if template_path and template_path.is_file() else None
    changes = plan(home, variant, assets, base_override, auxiliary_override=auxiliary,
                   header_template=template)
    commit(changes, backup)


def restore(backup):
    """Restore the files and modes saved by a completed commit."""
    entries = json.loads((backup / 'manifest.json').read_text())
    for index, entry in enumerate(reversed(entries)):
        path = Path(entry['path'])
        if entry['backup'] is None:
            path.unlink(missing_ok=True)
            continue
        temporary = backup / ('.variant-restore-' + str(index))
        temporary.write_bytes((backup / entry['backup']).read_bytes())
        temporary.chmod(entry['mode'])
        os.replace(temporary, path)


def preflight(home, variant, assets, screen_upgrade_pending=None):
    """Check package integrity and non-replaced UI before system mutations."""
    if legacy_selected(home, variant, os.environ.get('LUGOWARE_BRANCH','FLEX4_W').split('_')[-1]):
        legacy_payload(assets)
        live = home/'printer_data/config/printer_base.cfg'
        LegacyPositions(home, dock_previous(home, live.read_text(encoding='utf-8-sig') if live.is_file() else ''), assets)
    live = home/'printer_data/config/printer_base.cfg'
    branch = os.environ.get('LUGOWARE_BRANCH','').split('_')[-1]
    if live.is_file() and branch in ('M','L','W'):
        from rack_motion import Motion
        previous_base = dock_previous(home,live.read_text(encoding='utf-8-sig'))
        legacy = legacy_selected(home,variant,branch)
        positions = LegacyPositions(home,previous_base,assets) if legacy else None
        Motion(home,assets,branch+('legacy' if legacy else variant),previous_base,positions)
    install_design3.plan(home / 'KlipperScreen')
    patches = json.loads((assets / 'ui_patches.json').read_text(encoding='utf-8'))
    json.loads((assets / 'translations.json').read_text(encoding='utf-8'))
    json.loads((assets / 'dock_retry_paths.json').read_text(encoding='utf-8'))
    for name in TOOLHEAD_MODULES:
        ast.parse((assets / name).read_bytes())
    verifier = home / NOZZLE_VERIFY_PATH
    if is_auxiliary(variant) and verifier.is_file():
        ast.parse(patch_nozzle_verifier(verifier.read_text(encoding='utf-8'), True))
    for name in paused_tools.FILES.values():
        ast.parse((assets.parent / 'paused_tool_service' / name).read_bytes())
    for name in ('toolhead_auxiliary.cfg', 'lugoware-toolhead-temperature.js'):
        if not (assets / name).read_bytes():
            raise ValueError('Empty variant package asset: ' + name)
    marker = home / '.local/share/lugoware/variant.json'
    previous = json.loads(marker.read_text())['variant'] if marker.exists() else None
    if previous is not None and previous not in VARIANTS:
        raise ValueError('Invalid stored hardware profile; inspect variant.json')
    header = migrate_auxiliary_section((home / 'printer_data/config/printer.cfg').read_text(encoding='utf-8'))
    experimental = bool(section(header, AUX[0]) or '[include toolhead_auxiliary.cfg]' in header)
    if variant == 'standard' and not is_auxiliary(previous) and not experimental:
        return
    if variant == 'toolhead':
        auxiliary = home / 'printer_data/config/toolhead_auxiliary.cfg'
        content = auxiliary.read_text(encoding='utf-8-sig') if auxiliary.is_file() else header
        if (heater_pin(content) or '').lstrip('!^~') in ('PC5', 'PA7'):
            raise ValueError('Auxiliary heater pin conflicts with the dual nozzle. Check hardware before installation.')
    if is_auxiliary(variant):
        variant = 'toolhead'
    if screen_upgrade_pending is None:
        import subprocess
        from upgrade_klipperscreen import MIN_VERSION
        from upgrade_klipper import version_key
        screen = home / 'KlipperScreen'
        version = subprocess.check_output(['git', '-C', str(screen), 'describe', '--tags', '--long', '--dirty'], text=True).strip()
        gitdir = Path(subprocess.check_output(['git', '-C', str(screen), 'rev-parse', '--absolute-git-dir'], text=True).strip())
        screen_upgrade_pending = (version_key(version) < MIN_VERSION or (gitdir/'lugoware-screen-pending').exists())
    if screen_upgrade_pending:
        # Old UI will be replaced by the pinned baseline before final validation.
        print('Variant preflight: pinned screen upgrade will run before UI checks.')
        return
    for rel, edits in patches.items():
        if install_design3.managed(rel):
            continue  # Profile-neutral phase-1 UI is installed after hardware hooks.
        # The common installer supplies these files before applying the variant.
        if rel in ('KlipperScreen/panels/tool_prepare.py', 'klipper/klippy/extras/fast_cancel.py',
                   'klipper/klippy/extras/lugo_tool_temperature.py'):
            continue
        path = home / rel
        if not path.is_file():
            raise ValueError('Missing UI file before installation: ' + rel)
        try:
            ast.parse(patch_ui(path.read_text(encoding='utf-8'), edits, variant))
        except (ValueError, SyntaxError) as exc:
            raise ValueError('Preflight failed for %s: %s; no variant files changed' % (rel, exc)) from exc


def capture(home, backup):
    """Save machine-specific experimental PID before the common header refresh."""
    cfg = home / 'printer_data/config'
    header = migrate_auxiliary_section((cfg / 'printer.cfg').read_text(encoding='utf-8'))
    blocks = [section(header, name) for name in AUX]
    changes = {}
    if all(blocks):
        captured = ''.join(m[0] for m in blocks)
        check_auxiliary_pin(captured)
        changes[cfg / 'toolhead_auxiliary.cfg'] = captured.encode()
        changes[home / '.local/share/lugoware/variant.json'] = json.dumps({'variant': 'toolhead'}).encode()
    if changes:
        commit(changes, backup)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--variant', choices=VARIANTS)
    parser.add_argument('--capture', action='store_true')
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--backup', type=Path, required=True)
    args = parser.parse_args()
    home = Path.home()
    if args.preflight:
        from install_xy import preflight as xy_preflight
        xy_preflight(home)
        preflight(home, args.variant or selected(home), Path(__file__).with_name('toolhead_variant'))
        print('M5P variant preflight passed')
        raise SystemExit(0)
    if args.capture:
        capture(home, args.backup)
        raise SystemExit(0)
    apply(home, args.variant or selected(home), args.backup)
    print('M5P variant applied: ' + (args.variant or selected(home)))
