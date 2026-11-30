"""Read effective Klipper heater wiring; never write pins or energize heaters."""
import re


def heater_profile(settings):
    cfg = {str(k).lower(): v for k, v in settings.items()}
    nozzle = cfg.get('extruder', {}).get('heater_pin', '')
    if nozzle == 'multi_pin:dual_hotend_heater':
        pins = cfg.get('multi_pin dual_hotend_heater', {}).get('pins', [])
        pins = [p.strip() for p in pins.split(',')] if isinstance(pins, str) else list(pins)
        if len(pins) != 2 or len(set(pins)) != 2:
            raise ValueError('Nozzle dual-heater pin configuration is missing or invalid')
        mode = 'dual'
    else:
        pins, mode = [nozzle], 'single'
    if not all(isinstance(p, str) and re.fullmatch(r'!?([A-Za-z_][\w]*:)?P[A-Z]\d+', p) for p in pins):
        raise ValueError('Unsupported nozzle heater pin configuration')
    aux = cfg.get('heater_generic toolhead', {}).get('heater_pin')
    canonical = lambda p: p.lstrip('!').removeprefix('mcu:').upper()
    if aux and canonical(aux) in {canonical(p) for p in pins}:
        raise ValueError('Nozzle and toolhead heaters share an output pin')
    return {'schema': 1, 'mode': mode, 'nozzle_pins': pins,
            'toolhead_pin': aux, 'selector': 'dual_hotend_heater' if mode == 'dual' else None}
