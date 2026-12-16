# USB MCU verification

The installer checks the primary Klipper USB device and its physical port. A confirmed factory 12345 controller requires conversion even if Klipper reports READY and the firmware version matches. Only one controller of the target type should be connected. An ambiguous device, an unrelated address or an unverified port stops installation.

If the board already identifies as LUGOLABS and the primary configuration still references the factory 12345 address, the installer repairs that address after the printer stops. A factory board in place of a configured LUGOLABS board must pass the firmware and port checks before startup.

Run the matching board’s install.sh via SSH while idle. No repair flag is required. A successful conversion requires LUGOLABS on the same USB port, the updated primary configuration and Klipper READY. Existing compatible LUGOLABS boards skip the write. The backup directory contains printer.before-serial.cfg if the address changed.

The standalone flash.sh also converts 12345. The restricted system update service stops before DFU when flashing is required. Run the SSH installer once, then use ordinary system updates.
