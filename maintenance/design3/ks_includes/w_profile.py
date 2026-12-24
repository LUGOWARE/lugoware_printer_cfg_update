from pathlib import Path
import json

LABELS = {
    "ko": [
        "기기 프로필",
        "표준형(구버전)",
        "프로필 확인 필요"
    ],
    "en": [
        "Machine profile",
        "Standard (legacy)",
        "Check machine profile"
    ],
    "jp": [
        "機種プロファイル",
        "標準型（旧仕様）",
        "プロファイルを確認してください"
    ],
    "zh_CN": [
        "设备配置",
        "标准型（旧版）",
        "请检查设备配置"
    ],
    "es": [
        "Perfil de máquina",
        "Estándar (versión anterior)",
        "Revisa el perfil de la máquina"
    ]
}


def w_profile(home, model='W', auxiliary=False):
    marker = home / '.local/share/lugoware/variant.json'
    base = home / 'printer_data/config/printer_base.cfg'
    try:
        data = json.loads(marker.read_bytes()) if marker.exists() else {}
        tagged = False
        if base.exists():
            with base.open(encoding='utf-8-sig') as f:
                tagged = '# LUGOWARE_W_LEGACY' in f.read(2048).splitlines()
        if not isinstance(data, dict):
            return 'invalid'
        if 'profile' not in data and not tagged:
            return 'default'
        if tagged and model == 'W' and not auxiliary and data == {
                'model':'W', 'variant':'standard', 'profile':'w_legacy'}:
            return 'w_legacy'
    except (OSError, ValueError):
        pass
    return 'invalid'


def profile_label(panel, model='W'):
    state = w_profile(Path.home(), model)
    if state == 'default':
        return ''
    lang = panel._config.get_main_config().get('language','en').replace('-', '_').split('_')[0]
    labels = LABELS.get({'ja':'jp','zh':'zh_CN'}.get(lang,lang), LABELS['en'])
    return labels[0] + ' · ' + labels[1 if state=='w_legacy' else 2]
