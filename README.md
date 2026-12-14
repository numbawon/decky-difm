# DI.FM Player for Decky Loader

Stream [DI.FM](https://www.di.fm) premium channels on your Steam Deck from the Quick Access Menu. Playback runs in the
plugin's backend, so the music keeps going when you close the panel or launch a game. In Desktop Mode a small `difm`
command controls the same player.

> **Unofficial.** Not affiliated with or endorsed by DI.FM / AudioAddict. It uses their public channel list and the
> premium stream playlists that your own listen key unlocks. Those endpoints are not a documented API and may change.
> You need an active **DI.FM Premium** subscription.

<p align="center">
  <img src="assets/screenshot-player.png" width="270" alt="Now playing with volume, sleep timer and favorite">
  <img src="assets/screenshot-channels.png" width="270" alt="Channel list with artwork">
  <img src="assets/screenshot-settings.png" width="270" alt="Settings: stream quality, resume, key tools">
</p>

## Features
* Browse and search all DI.FM channels (with artwork), favorites pinned to the top
* Now-playing artist and title
* Volume, stream quality (MP3 320, AAC 128, AAC-HE 64), sleep timer (15 min to 90 min)
* Auto-reconnect when the stream drops, optional resume of the last channel at startup
* Desktop Mode control through the `difm` CLI
* Shows up as an MPRIS media player: media keys, KDE/desktop media controls and Decky's *Music Control* can play/stop,
  change channel (next/previous cycle through your favorites) and set volume, with artist/title/art metadata
* Your listen key stays on the device: stored with mode 600, never sent anywhere but DI.FM, redacted from logs

## Install
Not in the Decky store. Install manually:

1. Decky Loader → Settings → General → enable **Developer mode**.
2. Developer → **Install plugin from URL**, and paste the zip from the
   [latest release](https://github.com/numbawon/decky-difm/releases/latest):
   `https://github.com/numbawon/decky-difm/releases/latest/download/decky-difm.zip`
3. Open the plugin in the Quick Access Menu and enter your listen key
   (di.fm → Settings → Player Settings → *Listen key*).

Requires `ffplay` (part of ffmpeg, included in SteamOS) and `pactl` (PipeWire/PulseAudio, included).

## Desktop Mode / terminal
The backend keeps running in Desktop Mode. Link the CLI once:

```
ln -s ~/homebrew/plugins/decky-difm/bin/difm ~/.local/bin/difm
```

```
difm list [text]       list or search channels
difm play trance       play a channel (key or name)
difm vol 40            set volume
difm sleep 30          stop after 30 minutes (0 cancels)
difm status | stop
difm key               set the listen key (hidden prompt)
difm test              check that DI.FM accepts the key
```

The listen key can also be placed in `~/.config/decky-difm/listen_key`.

## Privacy
The plugin talks only to `api.audioaddict.com` and `listen.di.fm`/DI.FM stream hosts. There is no telemetry.

## Development
```
pnpm install && pnpm run build    # builds dist/index.js
```
Backend: `main.py` (asyncio, `ffplay` subprocess, unix socket at `/run/user/<uid>/decky-difm.sock`). Frontend: `src/index.tsx`.
A release zip is built by the GitHub Action on every `v*` tag.

## AI assistance
This project was written with the help of an AI coding assistant (Claude, run through Hermes Agent) and tested by hand on a
Steam Deck. It is therefore not eligible for the Decky plugin store, whose rules exclude AI-written code.

## License
GPL-3.0-or-later. Portions derived from the decky-plugin-template are BSD 3-Clause; see [LICENSE](LICENSE).
