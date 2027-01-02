#!/bin/bash
# Run by install.sh after the model configuration has been installed.
set -euo pipefail
ASSET_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
BACKUP_DIR=${BACKUP_DIR:-"$HOME/lugoware_backups/$(date +%Y%m%d-%H%M%S)-$$"}
export BACKUP_DIR KLIPPER_DIR
status() {
    echo "$*"
    if [[ ${LUGOWARE_SHOW_STATUS:-0} == 1 ]]; then
        printf '%s\n' "$*" >&3
    fi
}
stage='설치 준비'
trap 'status "[실패] $stage — 상세 내용은 install.log를 확인하세요."' ERR

if [[ $EUID -eq 0 ]]; then
    echo '일반 SSH 사용자로 실행하세요. 필요한 작업에만 sudo를 사용합니다.' >&2
    exit 1
fi
test -f "$KLIPPER_DIR/klippy/extras/multi_pin.py"
command -v python3 >/dev/null
command -v systemctl >/dev/null
command -v crontab >/dev/null
python3 "$ASSET_DIR/verify_firmware.py" "$ASSET_DIR/../firmware"
sudo -v
systemctl cat KlipperScreen.service >/dev/null
sudo python3 "$ASSET_DIR/logo_guard.py" check

# Refuse to stop Klipper during a print, pause, or active heating.
# A Klipper error state is allowed so firmware mismatch can be repaired.
python3 "$ASSET_DIR/check_idle.py"
python3 "$ASSET_DIR/upgrade_klipper.py" --check
python3 "$ASSET_DIR/patch_prompts.py" "${KLIPPERSCREEN_DIR:-$HOME/KlipperScreen}/ks_includes/widgets/prompts.py" --check
mkdir -p "$BACKUP_DIR"
usb_plan="$BACKUP_DIR/usb-plan.json"
firmware_action=$(python3 "$ASSET_DIR/firmware_action.py" "$ASSET_DIR/../firmware/firmware.bin" "$usb_plan")
if [[ $firmware_action == flash ]]; then
    command -v dfu-util >/dev/null
    test -f "$KLIPPER_DIR/scripts/flash_usb.py"
fi
if [[ ${1:-} == --check ]]; then
    exit 0
fi

stage='Klipper 버전 업데이트'
status '[확인] Klipper 버전 및 중단된 CB2 MCU 업데이트 확인'
python3 "$ASSET_DIR/upgrade_klipper.py"

mkdir -p "$BACKUP_DIR"
cp -p "$KLIPPER_DIR/klippy/extras/multi_pin.py" "$BACKUP_DIR/multi_pin.py"
python3 - "$ASSET_DIR/multi_pin.py" <<'PY'
import ast, pathlib, sys
ast.parse(pathlib.Path(sys.argv[1]).read_text())
PY

if [[ ${LUGOWARE_SYSTEM_ONLY:-0} != 1 ]]; then
    sudo install -d -m 755 /opt/lugoware/screen-restart
    sudo install -m 644 "$ASSET_DIR/screen_restart_schedule.py" /opt/lugoware/screen-restart/schedule.py
elif [[ ! -f /opt/lugoware/screen-restart/schedule.py ]]; then
    status '[안내] 재시작 사전 알림 예약은 최신 SSH 설치 명령을 한 번 실행해야 활성화됩니다.'
fi
# Back up cron before changing anything. Never erase an unreadable crontab.
if sudo LC_ALL=C crontab -l > "$BACKUP_DIR/root.crontab" 2> "$BACKUP_DIR/cron.stderr"; then
    :
elif ! grep -qi 'no crontab for' "$BACKUP_DIR/cron.stderr"; then
    cat "$BACKUP_DIR/cron.stderr" >&2
    exit 1
fi
python3 - "$BACKUP_DIR/root.crontab" "$BACKUP_DIR/root.crontab.new" <<'PY'
import pathlib, re, sys
source, dest = map(pathlib.Path, sys.argv[1:])
lines = source.read_text().splitlines()
# Replace only this exact recurring task, preserving all unrelated jobs.
pattern = r'^\s*0\s+\*/6\s+\*\s+\*\s+\*\s+/(?:usr/)?bin/systemctl\s+restart\s+KlipperScreen(?:\.service)?\s*(?:#.*)?$'
lines = [line for line in lines if not re.match(pattern, line)]
lines = [line for line in lines if '/opt/lugoware/screen-restart/schedule.py' not in line]
lines.append('59 5,11,17,23 * * * /usr/bin/python3 -I /opt/lugoware/screen-restart/schedule.py')
dest.write_text('\n'.join(lines) + '\n')
PY

python3 "$ASSET_DIR/usb_identity.py" prestop "$usb_plan"
# Legacy service-restricted root policy cannot install the new schedule.
# Preserve its exact existing crontab instead of requesting an unsupported change.
if [[ ${LUGOWARE_SYSTEM_ONLY:-0} == 1 && ! -f /opt/lugoware/screen-restart/schedule.py ]]; then
    cp "$BACKUP_DIR/root.crontab" "$BACKUP_DIR/root.crontab.new"
fi

mkdir -p "$HOME/.local/share/lugoware"
printf '{"reason":"installer stopped Klipper"}\n' > "$HOME/.local/share/lugoware/maintenance-stopped.json"
sudo systemctl stop klipper
# An interrupted/failed installation leaves Klipper stopped, with backups intact.
stage='히터 테스트 코드 설치'
status '[진행] 히터 테스트 코드 설치 (실행 검증은 재시작 후 진행)'
bash "$ASSET_DIR/setup_multi_pin.sh"
stage='KlipperScreen 재시작 예약'
status '[진행] KlipperScreen 재시작 예약 설정'
# The service updater refreshes the root-owned script through cron-ensure.
# The schedule line itself can be identical across releases.
if [[ ${LUGOWARE_SYSTEM_ONLY:-0} == 1 && -f /opt/lugoware/screen-restart/schedule.py ]] &&
        ! cmp -s "$ASSET_DIR/screen_restart_schedule.py" /opt/lugoware/screen-restart/schedule.py; then
    sudo crontab "$BACKUP_DIR/root.crontab.new"
elif cmp -s "$BACKUP_DIR/root.crontab" "$BACKUP_DIR/root.crontab.new"; then
    status '[건너뜀] KlipperScreen 재시작 예약: 이미 적용됨'
else
    sudo crontab "$BACKUP_DIR/root.crontab.new"
fi
sudo crontab -l > "$BACKUP_DIR/root.crontab.verified"
cmp "$BACKUP_DIR/root.crontab.new" "$BACKUP_DIR/root.crontab.verified"
systemctl is-active --quiet cron.service
systemctl is-enabled --quiet cron.service
status '[확인 완료] KlipperScreen: 매일 0·6·12·18시 재시작 예약 및 cron 서비스 확인'
stage='로고 보호'
status '[진행] 로고 보호 설정 및 부팅 이미지 갱신'
if sudo python3 "$ASSET_DIR/logo_guard.py" verify >/dev/null 2>&1; then
    status '[건너뜀] 로고 보호: 이미 적용됨'
else
    sudo python3 "$ASSET_DIR/logo_guard.py" install
fi
sudo python3 "$ASSET_DIR/logo_guard.py" verify
status '[확인 완료] 로고 보호: 백업 일치·자동 복원 등록·부팅 이미지 갱신 완료'
stage='펌웨어 업로드'
if [[ $firmware_action == flash ]]; then
    status '[진행] 펌웨어 업로드'
    bash "$ASSET_DIR/flash_firmware.sh" "$usb_plan"
else
    status "[건너뜀] M5P 펌웨어: USB 확인 ($firmware_action)"
fi

python3 "$ASSET_DIR/usb_identity.py" finish "$usb_plan"
sudo systemctl start klipper
# A previous failed attempt may have left the service stopped. Always start it
# after flashing and verify the actual flashed MCU, not just the process state.
stage='펌웨어 연결 및 버전 검증'
status '[검증] Klipper 연결 및 실제 MCU 펌웨어 버전 확인'
if [[ $firmware_action == keep ]]; then
    python3 "$ASSET_DIR/wait_ready.py" --ready-only
else
    python3 "$ASSET_DIR/wait_ready.py" "$ASSET_DIR/../firmware/firmware.bin"
fi
python3 "$ASSET_DIR/usb_identity.py" verify "$usb_plan"
if [[ -f "$BACKUP_DIR/motion-runtime-deferred" ]]; then
    status "$(cat "$BACKUP_DIR/motion-runtime-deferred")"
elif [[ -f "$BACKUP_DIR/sensor-runtime-deferred" ]]; then
    status '[센서 점검 대기] USB 경로 확인, 런타임 검증 보류'
else
    status '[확인 완료] 펌웨어 정책 검증 및 Klipper READY'
fi
stage='히터 테스트 코드 실행 검증'
python3 "$ASSET_DIR/verify_multi_pin.py" "$KLIPPER_DIR"
[[ -f "$BACKUP_DIR/sensor-runtime-deferred" || -f "$BACKUP_DIR/motion-runtime-deferred" ]] || status '[확인 완료] 히터 점검: 설치된 히터 구성에 맞는 실행 조건 검증'
stage='KlipperScreen 여러 줄 안내 패치'
status '[진행] KlipperScreen prompts.py 패치 및 문법 검사'
bash "$ASSET_DIR/apply_prompts.sh"
status '[확인 완료] KlipperScreen: prompt_text 누적 패치 및 문법 검증'
status '※ 실제 히터 출력과 재부팅 화면은 별도 확인이 필요합니다.'
trap - ERR
echo "펌웨어, 히터 테스트 확장, 6시간 간격 KlipperScreen 재시작 설정 적용 완료. 백업: $BACKUP_DIR"

rm -f "$HOME/.local/share/lugoware/maintenance-stopped.json"
