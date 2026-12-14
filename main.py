"""DI.FM Player - Decky Loader plugin backend.

Plays DI.FM premium streams in the background with ffplay (no window), controlled either from the
Quick Access Menu (Game Mode) or from a small unix-socket CLI (`bin/difm`, works in Desktop Mode too, because
the plugin_loader service keeps running there).

The listen key is stored only in this plugin's settings file (mode 600), is never returned to the frontend and
is redacted from logs.
"""
import asyncio
import json
import os
import re
import shutil
import signal
import time
import urllib.error
import urllib.request
from typing import Any, Optional

import decky  # type: ignore

try:
    from helpers import get_ssl_context  # type: ignore  # provided by Decky
except Exception:  # pragma: no cover
    get_ssl_context = None

API = "https://api.audioaddict.com/v1/di"
LISTEN = "https://listen.di.fm"
UA = "decky-difm/0.1"
STREAM_NAME = "decky-difm"

QUALITIES = {
    "premium_high": "MP3 320 kbps",
    "premium": "AAC 128 kbps",
    "premium_medium": "AAC-HE 64 kbps",
}
DEFAULT_SETTINGS = {
    "quality": "premium_high",
    "volume": 60,
    "favorites": [],
    "last_channel": None,
    "resume_on_boot": False,
}

CHANNEL_CACHE_TTL = 24 * 3600
NOW_PLAYING_INTERVAL = 15


def _redact(text: str, key: Optional[str]) -> str:
    if key:
        text = text.replace(key, "<key>")
    return re.sub(r"(listen_key=)[^&\s]+", r"\1<key>", text)


def _clean_env() -> dict:
    """Environment for child processes.

    Decky is a PyInstaller bundle, so its LD_LIBRARY_PATH points at bundled libs that break system binaries.
    """
    uid = os.getuid()
    runtime = f"/run/user/{uid}"
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": decky.DECKY_USER_HOME,
        "XDG_RUNTIME_DIR": runtime,
        "PULSE_SERVER": f"unix:{runtime}/pulse/native",
        "LANG": "C.UTF-8",
        "SDL_VIDEODRIVER": "dummy",
        # gives ffplay's PipeWire stream a recognisable node name so its volume can be adjusted live
        "PIPEWIRE_PROPS": "{ node.name=%s }" % STREAM_NAME,
    }


def _set_pdeathsig():
    """Child gets SIGTERM if the backend dies, so no orphaned ffplay keeps playing."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


class Plugin:
    # ------------------------------------------------------------------ lifecycle
    async def _main(self):
        self.loop = asyncio.get_event_loop()
        self.settings_path = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "difm.json")
        self.cache_path = os.path.join(decky.DECKY_PLUGIN_RUNTIME_DIR, "channels.json")
        os.makedirs(decky.DECKY_PLUGIN_SETTINGS_DIR, exist_ok=True)
        os.makedirs(decky.DECKY_PLUGIN_RUNTIME_DIR, exist_ok=True)
        self.settings = self._load_settings()
        self.listen_key: Optional[str] = self._load_key()

        self.channels: list = []
        self.channels_ts = 0.0
        self.now_playing: dict = {}
        self.state = "stopped"  # stopped | connecting | playing | error
        self.error: Optional[str] = None
        self.channel: Optional[dict] = None
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.sink_input: Optional[int] = None
        self.want_play = False
        self.supervisor: Optional[asyncio.Task] = None
        self.stderr_tail: list = []
        self.mpris = None
        self.sleep_at: Optional[float] = None
        self.sleep_task: Optional[asyncio.Task] = None

        self.bg_tasks = [self.loop.create_task(self._now_playing_loop())]
        self.sock_path = f"/run/user/{os.getuid()}/decky-difm.sock"
        self.server = None
        try:
            if os.path.exists(self.sock_path):
                os.unlink(self.sock_path)
            self.server = await asyncio.start_unix_server(self._handle_client, path=self.sock_path)
            os.chmod(self.sock_path, 0o600)
        except Exception as e:
            decky.logger.warning(f"control socket unavailable: {e}")

        try:  # desktop/media-key integration; optional, never fatal
            from difm_mpris import MprisServer  # type: ignore

            self.mpris = MprisServer(self)
            await self.mpris.start()
        except Exception as e:
            import traceback

            decky.logger.warning(f"MPRIS unavailable: {e}\n{traceback.format_exc()}")
            self.mpris = None

        await self._refresh_channels(force=False)
        decky.logger.info("DI.FM Player ready (key set: %s)", bool(self.listen_key))
        if self.settings.get("resume_on_boot") and self.settings.get("last_channel") and self.listen_key:
            await self.play(self.settings["last_channel"])

    async def _unload(self):
        await self._stop_playback()
        self._cancel_sleep()
        if self.mpris:
            await self.mpris.stop()
        for t in self.bg_tasks:
            t.cancel()
        if self.server:
            self.server.close()
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        decky.logger.info("DI.FM Player unloaded")

    async def _uninstall(self):
        await self._unload()

    # ------------------------------------------------------------------ settings & key
    def _load_settings(self) -> dict:
        data = dict(DEFAULT_SETTINGS)
        try:
            with open(self.settings_path) as f:
                data.update({k: v for k, v in json.load(f).items() if k in DEFAULT_SETTINGS})
        except FileNotFoundError:
            pass
        except Exception as e:
            decky.logger.warning(f"settings unreadable, using defaults: {e}")
        return data

    def _save_settings(self):
        tmp = self.settings_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.settings, f, indent=2)
        os.replace(tmp, self.settings_path)

    @property
    def key_file(self) -> str:
        return os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "listen_key")

    def _load_key(self) -> Optional[str]:
        """Key comes from the plugin's own 600 file, or ~/.config/decky-difm/listen_key (easy to paste in Desktop Mode)."""
        for path in (self.key_file, os.path.join(decky.DECKY_USER_HOME, ".config", "decky-difm", "listen_key")):
            try:
                key = open(path).read().strip()
                if key:
                    return key
            except OSError:
                continue
        return None

    def _write_key(self, key: str):
        fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
        os.chmod(self.key_file, 0o600)

    # ------------------------------------------------------------------ http helpers
    def _http_get(self, url: str, timeout: float = 15.0) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        ctx = get_ssl_context() if get_ssl_context else None
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.read()

    async def _get(self, url: str, timeout: float = 15.0) -> bytes:
        return await self.loop.run_in_executor(None, lambda: self._http_get(url, timeout))

    # ------------------------------------------------------------------ channels & now playing
    async def _refresh_channels(self, force: bool):
        if not force and self.channels and time.time() - self.channels_ts < CHANNEL_CACHE_TTL:
            return
        if not force:
            try:
                with open(self.cache_path) as f:
                    cached = json.load(f)
                if time.time() - cached["ts"] < CHANNEL_CACHE_TTL:
                    self.channels, self.channels_ts = cached["channels"], cached["ts"]
                    return
            except Exception:
                pass
        try:
            raw = json.loads(await self._get(f"{API}/channels"))
            chans = []
            for c in raw:
                img = (c.get("images") or {}).get("default") or c.get("asset_url") or ""
                img = img.split("{")[0]
                if img.startswith("//"):
                    img = "https:" + img
                chans.append(
                    {
                        "key": c["key"],
                        "name": c["name"],
                        "desc": c.get("description_short", ""),
                        "img": (img + "?size=200x200") if img else "",
                    }
                )
            chans.sort(key=lambda c: c["name"].lower())
            self.channels, self.channels_ts = chans, time.time()
            with open(self.cache_path, "w") as f:
                json.dump({"ts": self.channels_ts, "channels": chans}, f)
        except Exception as e:
            decky.logger.warning(f"channel list refresh failed: {e}")

    async def _now_playing_loop(self):
        while True:
            try:
                if self.state in ("playing", "connecting") and self.channel:
                    data = json.loads(await self._get(f"{API}/currently_playing"))
                    self.now_playing = {d["channel_key"]: d.get("track") for d in data if d.get("channel_key")}
                    await self._emit()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                decky.logger.debug(f"now playing poll failed: {e}")
            await asyncio.sleep(NOW_PLAYING_INTERVAL)

    # ------------------------------------------------------------------ state
    def _snapshot(self) -> dict:
        track = None
        if self.channel and self.state == "playing":
            t = self.now_playing.get(self.channel["key"])
            if t:
                track = {"artist": t.get("display_artist", ""), "title": t.get("display_title", "")}
        return {
            "has_key": bool(self.listen_key),
            "state": self.state,
            "error": self.error,
            "channel": self.channel,
            "track": track,
            "volume": self.settings["volume"],
            "quality": self.settings["quality"],
            "qualities": QUALITIES,
            "favorites": self.settings["favorites"],
            "resume_on_boot": self.settings["resume_on_boot"],
            "sleep_at": self.sleep_at,
            "ffplay_ok": shutil.which("ffplay", path=_clean_env()["PATH"]) is not None,
        }

    async def _emit(self):
        snap = self._snapshot()
        if self.mpris:
            try:
                self.mpris.update(snap)
            except Exception as e:
                decky.logger.debug(f"mpris update failed: {e}")
        try:
            await decky.emit("difm_state", snap)
        except Exception:
            pass

    # ------------------------------------------------------------------ MPRIS controller (see py_modules/difm_mpris.py)
    def _cycle_channel(self, step: int) -> Optional[str]:
        favs = set(self.settings["favorites"])
        pool = [c["key"] for c in self.channels if c["key"] in favs] or [c["key"] for c in self.channels]
        if not pool:
            return None
        cur = self.channel["key"] if self.channel else None
        if cur in pool:
            return pool[(pool.index(cur) + step) % len(pool)]
        return pool[0] if step > 0 else pool[-1]

    async def mpris_play(self):
        key = (self.channel or {}).get("key") or self.settings.get("last_channel") or self._cycle_channel(1)
        if key:
            await self.play(key)

    async def mpris_stop(self):
        await self.stop()

    async def mpris_next(self):
        key = self._cycle_channel(1)
        if key:
            await self.play(key)

    async def mpris_previous(self):
        key = self._cycle_channel(-1)
        if key:
            await self.play(key)

    async def mpris_set_volume(self, volume: float):
        await self.set_volume(int(round(volume * 100)))

    async def _set_state(self, state: str, error: Optional[str] = None):
        self.state, self.error = state, error
        await self._emit()

    # ------------------------------------------------------------------ playback
    async def _resolve_urls(self, channel_key: str) -> list:
        """PLS for the chosen quality; its entries already carry the listen key."""
        quality = self.settings["quality"]
        url = f"{LISTEN}/{quality}/{channel_key}.pls?listen_key={self.listen_key}"
        try:
            text = (await self._get(url)).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise PermissionError("DI.FM rejected the listen key (is premium active?)")
            raise
        urls = re.findall(r"^File\d+=(\S+)", text, re.M)
        if not urls:
            raise RuntimeError("no stream URLs returned")
        return urls

    async def _spawn(self, url: str):
        self.stderr_tail = []
        self.proc = await asyncio.create_subprocess_exec(
            "ffplay",
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "warning",
            "-nostats",
            "-volume",
            "100",
            url,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=_clean_env(),
            preexec_fn=_set_pdeathsig,
        )
        self.loop.create_task(self._drain_stderr(self.proc))

    async def _drain_stderr(self, proc):
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    return
                self.stderr_tail = (self.stderr_tail + [line.decode("utf-8", "replace").strip()])[-8:]
        except Exception:
            return

    async def _pactl(self, *args) -> str:
        p = await asyncio.create_subprocess_exec(
            "pactl",
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=_clean_env(),
        )
        out, _ = await asyncio.wait_for(p.communicate(), 5)
        return out.decode("utf-8", "replace")

    async def _apply_volume(self):
        """ffplay has no live volume control, so adjust its PipeWire/Pulse sink-input."""
        if not self.proc or self.proc.returncode is not None:
            return
        try:
            data = json.loads(await self._pactl("-f", "json", "list", "sink-inputs"))
            for si in data:
                props = si.get("properties", {})
                # PIPEWIRE_PROPS (see _clean_env) names our stream; ffplay exposes no process id property
                if props.get("node.name") == STREAM_NAME or str(props.get("application.process.id")) == str(self.proc.pid):
                    self.sink_input = si["index"]
                    await self._pactl("set-sink-input-volume", str(si["index"]), f"{self.settings['volume']}%")
                    return
        except Exception as e:
            decky.logger.debug(f"apply volume failed: {e}")

    async def _supervise(self, channel: dict):
        backoff = 2
        url_idx = 0
        while self.want_play:
            await self._set_state("connecting")
            try:
                urls = await self._resolve_urls(channel["key"])
            except PermissionError as e:
                self.want_play = False
                await self._set_state("error", str(e))
                return
            except Exception as e:
                await self._set_state("connecting", f"stream lookup failed: {e}")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            await self._spawn(urls[url_idx % len(urls)])
            started = time.time()
            waiter = self.loop.create_task(self.proc.wait())
            try:
                await asyncio.wait_for(asyncio.shield(waiter), 3.0)
            except asyncio.TimeoutError:
                pass
            if self.proc.returncode is None:
                backoff = 2
                await self._set_state("playing")
                for _ in range(10):  # wait for the sink-input to appear, then set the volume
                    await self._apply_volume()
                    if self.sink_input is not None:
                        break
                    await asyncio.sleep(0.5)
                await waiter
            rc = self.proc.returncode
            tail = _redact(" | ".join(self.stderr_tail), self.listen_key)
            if not self.want_play:
                return
            decky.logger.warning(f"ffplay exited rc={rc}: {tail}")
            self.sink_input = None
            if re.search(r"\b40[13]\b|Unauthorized|Forbidden", tail):
                self.want_play = False
                await self._set_state("error", "Stream refused the listen key")
                return
            url_idx += 1
            lived = time.time() - started
            await self._set_state("connecting", "stream interrupted, reconnecting")
            await asyncio.sleep(backoff if lived < 10 else 1)
            backoff = min(backoff * 2, 30)

    async def _kill_proc(self):
        proc, self.proc = self.proc, None
        self.sink_input = None
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                proc.kill()
            except ProcessLookupError:
                pass

    def _cancel_sleep(self):
        self.sleep_at = None
        task, self.sleep_task = self.sleep_task, None
        if task:
            task.cancel()

    async def _stop_playback(self):
        self._cancel_sleep()
        self.want_play = False
        sup, self.supervisor = self.supervisor, None
        if sup:
            sup.cancel()
            try:
                await sup
            except (asyncio.CancelledError, Exception):
                pass
        await self._kill_proc()
        await self._set_state("stopped")

    # ------------------------------------------------------------------ public API (frontend / CLI)
    async def get_state(self) -> dict:
        return self._snapshot()

    async def get_channels(self, force: bool = False) -> list:
        await self._refresh_channels(force=bool(force))
        return self.channels

    async def play(self, channel_key: str) -> dict:
        if not self.listen_key:
            await self._set_state("error", "Set your DI.FM listen key first")
            return self._snapshot()
        if shutil.which("ffplay", path=_clean_env()["PATH"]) is None:
            await self._set_state("error", "ffplay not found. Install ffmpeg (SteamOS: it ships with the system).")
            return self._snapshot()
        await self._refresh_channels(force=False)
        channel = next((c for c in self.channels if c["key"] == channel_key), None)
        if channel is None:
            await self._set_state("error", f"Unknown channel: {channel_key}")
            return self._snapshot()
        sleep_left = (self.sleep_at - time.time()) if self.sleep_at else 0  # keep a running timer across channel changes
        await self._stop_playback()
        self.channel = channel
        self.settings["last_channel"] = channel_key
        self._save_settings()
        self.want_play = True
        if sleep_left > 1:
            self._arm_sleep(sleep_left)
        self.supervisor = self.loop.create_task(self._supervise(channel))
        await self._set_state("connecting")
        return self._snapshot()

    async def stop(self) -> dict:
        await self._stop_playback()
        return self._snapshot()

    async def set_volume(self, volume: int) -> dict:
        self.settings["volume"] = max(0, min(100, int(volume)))
        self._save_settings()
        await self._apply_volume()
        await self._emit()
        return self._snapshot()

    async def set_quality(self, quality: str) -> dict:
        if quality in QUALITIES:
            self.settings["quality"] = quality
            self._save_settings()
            if self.want_play and self.channel:  # restart on the new quality
                await self.play(self.channel["key"])
        await self._emit()
        return self._snapshot()

    async def set_listen_key(self, key: str) -> dict:
        key = (key or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{8,64}", key):
            await self._set_state("error", "That doesn't look like a listen key")
            return self._snapshot()
        self._write_key(key)
        self.listen_key = key
        await self._set_state("stopped")
        return self._snapshot()

    async def clear_listen_key(self) -> dict:
        await self._stop_playback()
        try:
            os.unlink(self.key_file)
        except OSError:
            pass
        self.listen_key = self._load_key()  # may still come from ~/.config/decky-difm/listen_key
        await self._emit()
        return self._snapshot()

    async def toggle_favorite(self, channel_key: str) -> dict:
        favs = list(self.settings["favorites"])
        if channel_key in favs:
            favs.remove(channel_key)
        else:
            favs.append(channel_key)
        self.settings["favorites"] = favs
        self._save_settings()
        await self._emit()
        return self._snapshot()

    async def set_sleep_timer(self, minutes: int) -> dict:
        """Stop playback after N minutes (0 = off)."""
        self._cancel_sleep()
        minutes = max(0, min(int(minutes), 24 * 60))
        if minutes and self.want_play:
            self._arm_sleep(minutes * 60)
        await self._emit()
        return self._snapshot()

    def _arm_sleep(self, seconds: float):
        self.sleep_at = time.time() + seconds

        async def _later():
            await asyncio.sleep(seconds)
            decky.logger.info("sleep timer elapsed, stopping")
            self.sleep_task = None  # so _stop_playback does not cancel this very task
            await self._stop_playback()

        self.sleep_task = self.loop.create_task(_later())

    async def test_key(self) -> dict:
        """Ask DI.FM whether the stored listen key is accepted. Never returns the key."""
        if not self.listen_key:
            return {"ok": False, "message": "No listen key set"}
        try:
            urls = json.loads(await self._get(f"{API}/listen/premium_high/trance?listen_key={self.listen_key}"))
        except urllib.error.HTTPError as e:
            return {"ok": False, "message": f"DI.FM answered HTTP {e.code}"}
        except Exception as e:
            return {"ok": False, "message": _redact(f"Could not reach DI.FM: {e}", self.listen_key)}
        # a valid key is echoed into the premium stream URLs; without one they stay public
        if any(self.listen_key in u for u in urls):
            return {"ok": True, "message": "Listen key accepted"}
        return {"ok": False, "message": "DI.FM did not accept the key (premium expired or wrong key?)"}

    async def set_resume_on_boot(self, enabled: bool) -> dict:
        self.settings["resume_on_boot"] = bool(enabled)
        self._save_settings()
        await self._emit()
        return self._snapshot()

    # ------------------------------------------------------------------ control socket (CLI / Desktop Mode)
    async def _handle_client(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            req = json.loads(line.decode())
            cmd = req.get("cmd")
            if cmd == "status":
                res: Any = self._snapshot()
            elif cmd == "channels":
                await self._refresh_channels(force=False)
                res = self.channels
            elif cmd == "play":
                res = await self.play(req["channel"])
            elif cmd == "stop":
                res = await self.stop()
            elif cmd == "volume":
                res = await self.set_volume(req["value"])
            elif cmd == "set_key":
                res = await self.set_listen_key(req["key"])
            elif cmd == "test_key":
                res = await self.test_key()
            elif cmd == "sleep":
                res = await self.set_sleep_timer(req["minutes"])
            else:
                res = {"error": f"unknown command {cmd}"}
            writer.write((json.dumps(res) + "\n").encode())
            await writer.drain()
        except Exception as e:
            try:
                writer.write((json.dumps({"error": str(e)}) + "\n").encode())
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()
