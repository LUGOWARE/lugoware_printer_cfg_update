# Release policy

- `lugoware_config` display versions come from the `FLEX4_<model>_V...` header in `printer_base.cfg` at the corresponding Git revision. Do not assign a system version to config.
- `lugoware_system` has an independent version, starting at `1.2.1`. Increment its patch version once per future published system update unless the owner specifies another version. After patch 99, increment the minor version and start at patch 1 (for example, 1.3.99 becomes 1.4.1). Installing or reinstalling does not increment it.
- Replace release notes with only the changes in that release; do not append older release content. Use concise customer-facing Korean, English and Simplified Chinese.
- Keep equivalent system releases aligned across GitHub M5P/M8P and Gitee M5P. Preserve repository-specific exclusions.
- Config-only publishing must preserve the existing system version and notes.
- Preserve each installed TMC driver's configured run and hold currents in installer and config updates unless the owner explicitly requests a current change. Keep implicit hold-current defaults.
