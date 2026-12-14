# Changelog

## 0.3.1
- Sleep timer dropdown labels shortened so they no longer truncate
- Channel rows stay on one line: long names end with an ellipsis, the favorite heart no longer wraps
- Stream quality dropdown uses short labels (MP3 320, AAC 128, AAC 64) with the full name shown underneath

## 0.3.0
- MPRIS support: shows up as a media player in Desktop Mode / Decky "Music Control"; media keys, play/pause/stop, next/previous (favorites), volume, now-playing metadata
- Bundles `dbus-next` (MIT) in `py_modules/`

## 0.2.1
- Favorites use an open/filled heart (button in Now playing, heart marker in the channel list)

## 0.2.0
- Sleep timer, channel artwork in the list, "Test listen key" button
- Clear error when `ffplay` is missing
- `difm sleep` and `difm test` CLI commands
- GPL-3.0-or-later license, CI build and release zip

## 0.1.0
- First working version: QAM player, background playback, favorites, quality selection, `difm` CLI
