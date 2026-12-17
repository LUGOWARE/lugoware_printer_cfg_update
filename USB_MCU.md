# USB MCU verification

The installer checks the primary Klipper USB device and its physical port. A confirmed factory 12345 controller requires conversion even if Klipper reports READY and the firmware version matches. Only one controller of the target type should be connected. An ambiguous device, an unrelated address or an unverified port stops installation.

If the board already identifies as LUGOLABS and the primary configuration still references the factory 12345 address, the installer repairs that address after the printer stops. A factory board in place of a configured LUGOLABS board must pass the firmware and port checks before startup.

Mainsail and KlipperScreen use lugoware_system. For factory boards the worker checks tty access, the CB2 plugdev rule and dfu-util before stopping Klipper. Only the same physical port in STM32 DFU mode with actual write permission can receive the checked application image. No automatic retry after writing starts. Keep power and USB connected until LUGOLABS, configuration, version and READY are confirmed. On failure inspect the log and DFU state before any retry. Use the matching SSH installer if permissions are missing. Already converted boards need no identity write.

SSH install.sh checks the verified board, dialout and plugdev membership, dfu-util, udev and the STM32 DFU rule before firmware work. Missing tools are installed with apt, missing memberships are appended and a missing DFU rule is added only for 0483:df11. Existing masks or conflicting rules need operator review. No blanket chmod or USB retrigger is used. With no flash planned, setup failures produce a warning and keep the working board. The system worker never provisions permissions. An existing SSH shell may need a fresh login for new groups.
