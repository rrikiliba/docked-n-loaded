# Docked n Loaded

Decky Loader plugin for Steam Deck handhelds with an eGPU. Each game gets its own iGPU and eGPU config profiles, environment variables, backups and optional "save config back on exit", switched automatically by the `docked-n-loaded.py` launch wrapper.

## Features

- Per-game `igpu.conf` and `egpu.conf` profiles, swapped on launch based on detected GPUs.
- Optional save-back on exit, with automatic profile backups, diff viewer and restore.
- Per-game and global environment variables for iGPU/eGPU mode.
- Config file location via Ludusavi manifest detection, file browser or manual path.
- External/non-Steam games: shortcut lookup, manual AppID support and no Proton warning once the config path is set.
- Launch wrapper status and install/uninstall controls.

## Install

1. Build the plugin (see Development) and deploy it to Decky Loader, or use the project's `deploy.sh` on the Steam Deck.
2. Open the plugin settings (gear icon) and install `docked-n-loaded.py` from the Script and folders page.
3. Select a game in the quick access menu, initialize it, fill in its profiles and set its config file path.
4. Add the wrapper launch option from the plugin, or manually add `~/docked-n-loaded.py %command%` to the game's Steam launch options.

The wrapper resolves the AppID from `--app-id`, `DOCKED_APP_ID`, `SteamAppId`, `SteamGameId`, `STEAM_COMPAT_DATA_PATH`, or Steam's `shortcuts.vdf` (for non-Steam shortcuts). An existing manual config path is used as-is even when no Proton prefix is present.

## Development

Requires Node.js and `pnpm`.

```bash
pnpm install
pnpm run build
```

The frontend is bundled into `dist/`. Backend code is `main.py`; the launch wrapper is `bin/docked-n-loaded.py`.

## License

BSD-3-Clause. Original Decky plugin template attribution is preserved in `LICENSE`.
