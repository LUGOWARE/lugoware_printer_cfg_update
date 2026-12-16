# USB MCU verification

The installer checks the primary Klipper USB device and its physical port. A compatible working board keeps its existing serial on ordinary updates. Only one controller of the target type should be connected. An ambiguous device, an unrelated address or an unverified port stops installation.

If the board already identifies as LUGOLABS and the primary configuration still references the factory 12345 address, the installer repairs that address after the printer stops. A factory board in place of a configured LUGOLABS board must pass the firmware and port checks before startup.

For a confirmed factory 12345 board that is already connected and READY, service personnel can request conversion with LUGOWARE_REPAIR_USB=1 on the normal SSH installer. Use the correct board release and bootloader. Do not use this option to replace custom firmware. The installer backs up a changed configuration as printer.before-serial.cfg in the installation backup. Check the final Klipper READY result and USB path before printing.

The standalone flash.sh service entry also requests factory serial conversion. The system updater does not request it.
