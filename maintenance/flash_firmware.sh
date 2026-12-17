#!/bin/bash
# Called with Klipper already stopped by apply.sh.
set -euo pipefail
ASSET_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
KLIPPER_DIR=${KLIPPER_DIR:-"$HOME/klipper"}
python3 "$ASSET_DIR/verify_firmware.py" "$ASSET_DIR/../firmware"
FLASH_DEVICE=$(python3 "$ASSET_DIR/usb_identity.py" before "$1")
test -c "$FLASH_DEVICE"
# SSH login may predate a dialout group repair. Re-enter only as the same user.
if [[ ${LUGOWARE_SYSTEM_ONLY:-0} != 1 && ( ! -r "$FLASH_DEVICE" || ! -w "$FLASH_DEVICE" ) ]]; then
    [[ ${LUGOWARE_FRESH_GROUPS:-0} != 1 ]] || exit 1
    exec sudo -H -u "$(id -un)" -- env LUGOWARE_FRESH_GROUPS=1 BACKUP_DIR="${BACKUP_DIR:-}" \
        KLIPPER_DIR="${KLIPPER_DIR:-}" bash "${BASH_SOURCE[0]}" "$@"
fi
mkdir -p "$KLIPPER_DIR/out"
if [[ -f "$KLIPPER_DIR/out/klipper.bin" ]]; then
    cp -p "$KLIPPER_DIR/out/klipper.bin" "${BACKUP_DIR:?}/klipper.bin"
fi
install -m 644 "$ASSET_DIR/../firmware/firmware.bin" "$KLIPPER_DIR/out/klipper.bin"
if [[ ${LUGOWARE_SYSTEM_ONLY:-0} == 1 ]]; then
    python3 "$ASSET_DIR/service_dfu.py" "$1" stm32g0b1xx
    exit 0
fi
cd "$KLIPPER_DIR"
# Same uploader as STM32 make flash, without its build dependencies replacing
# the supplied image. M5P: STM32G0B1, USB, 8 KiB bootloader.
python3 "$ASSET_DIR/run_flash.py" python3 scripts/flash_usb.py -t stm32g0b1 -d "$FLASH_DEVICE" \
    -s 0x08002000 out/klipper.bin
echo '전송 단계 완료. 실제 MCU 연결 및 버전을 확인해야 합니다.'
