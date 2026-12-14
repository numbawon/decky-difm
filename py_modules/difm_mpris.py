"""MPRIS (org.mpris.MediaPlayer2) interface for DI.FM Player.

Lets desktop shells, media keys and Decky plugins such as "Music Control" see and control the player.
Radio semantics: Pause == Stop (a live stream cannot be paused), Next/Previous cycle through favorites
(or through all channels when none are favorited).
"""
import asyncio
import os
import sys
from typing import Any, Optional

# Prefer the vendored (patched) dbus_next over any copy in the system site-packages: Decky's bundled Python lacks
# xml.etree, which an unpatched dbus_next needs at import time.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path[:1]:
    sys.path.insert(0, _HERE)
for _name in [m for m in sys.modules if m == "dbus_next" or m.startswith("dbus_next.")]:
    del sys.modules[_name]

from dbus_next import Variant
from dbus_next.aio import MessageBus
from dbus_next.constants import PropertyAccess
from dbus_next.service import ServiceInterface, dbus_property, method

BUS_NAME = "org.mpris.MediaPlayer2.decky_difm"
OBJECT_PATH = "/org/mpris/MediaPlayer2"
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"


class _Root(ServiceInterface):
    def __init__(self):
        super().__init__("org.mpris.MediaPlayer2")

    @method()
    def Raise(self):
        return

    @method()
    def Quit(self):
        return

    @dbus_property(access=PropertyAccess.READ)
    def CanQuit(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def CanRaise(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def HasTrackList(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Identity(self) -> "s":
        return "DI.FM Player"

    @dbus_property(access=PropertyAccess.READ)
    def DesktopEntry(self) -> "s":
        return ""

    @dbus_property(access=PropertyAccess.READ)
    def SupportedUriSchemes(self) -> "as":
        return []

    @dbus_property(access=PropertyAccess.READ)
    def SupportedMimeTypes(self) -> "as":
        return []


class _Player(ServiceInterface):
    def __init__(self, owner: "MprisServer"):
        super().__init__("org.mpris.MediaPlayer2.Player")
        self.o = owner
        self.status = "Stopped"
        self.volume = 0.6
        self.metadata: dict = {"mpris:trackid": Variant("o", NO_TRACK)}
        self.can_go = False
        self.can_play = False

    # --- methods -----------------------------------------------------------------
    @method()
    async def Next(self):
        await self.o.ctl.mpris_next()

    @method()
    async def Previous(self):
        await self.o.ctl.mpris_previous()

    @method()
    async def Pause(self):
        await self.o.ctl.mpris_stop()

    @method()
    async def PlayPause(self):
        if self.status == "Playing":
            await self.o.ctl.mpris_stop()
        else:
            await self.o.ctl.mpris_play()

    @method()
    async def Stop(self):
        await self.o.ctl.mpris_stop()

    @method()
    async def Play(self):
        await self.o.ctl.mpris_play()

    @method()
    def Seek(self, offset: "x"):
        return

    @method()
    def SetPosition(self, track_id: "o", position: "x"):
        return

    @method()
    def OpenUri(self, uri: "s"):
        return

    # --- properties ---------------------------------------------------------------
    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> "s":
        return self.status

    @dbus_property()
    def LoopStatus(self) -> "s":
        return "None"

    @LoopStatus.setter
    def LoopStatus(self, val: "s"):
        return

    @dbus_property()
    def Rate(self) -> "d":
        return 1.0

    @Rate.setter
    def Rate(self, val: "d"):
        return

    @dbus_property()
    def Shuffle(self) -> "b":
        return False

    @Shuffle.setter
    def Shuffle(self, val: "b"):
        return

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> "a{sv}":
        return self.metadata

    @dbus_property()
    def Volume(self) -> "d":
        return self.volume

    @Volume.setter
    def Volume(self, val: "d"):
        self.volume = max(0.0, min(1.0, val))
        asyncio.get_event_loop().create_task(self.o.ctl.mpris_set_volume(self.volume))

    @dbus_property(access=PropertyAccess.READ)
    def Position(self) -> "x":
        return 0

    @dbus_property(access=PropertyAccess.READ)
    def MinimumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def MaximumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def CanGoNext(self) -> "b":
        return self.can_go

    @dbus_property(access=PropertyAccess.READ)
    def CanGoPrevious(self) -> "b":
        return self.can_go

    @dbus_property(access=PropertyAccess.READ)
    def CanPlay(self) -> "b":
        return self.can_play

    @dbus_property(access=PropertyAccess.READ)
    def CanPause(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanSeek(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def CanControl(self) -> "b":
        return True


class MprisServer:
    """`ctl` must provide async mpris_play/stop/next/previous/set_volume(float 0..1)."""

    def __init__(self, ctl: Any):
        self.ctl = ctl
        self.bus: Optional[MessageBus] = None
        self.player = _Player(self)
        self.root = _Root()

    async def start(self):
        address = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path=/run/user/{os.getuid()}/bus"
        self.bus = await MessageBus(bus_address=address).connect()
        self.bus.export(OBJECT_PATH, self.root)
        self.bus.export(OBJECT_PATH, self.player)
        await self.bus.request_name(BUS_NAME)

    async def stop(self):
        if self.bus:
            self.bus.disconnect()
            self.bus = None

    def update(self, snap: dict):
        """Called with every state snapshot; emits PropertiesChanged for what actually changed."""
        if not self.bus:
            return
        p = self.player
        ch = snap.get("channel")
        state = snap.get("state")
        status = "Playing" if state in ("playing", "connecting") else ("Paused" if ch else "Stopped")
        meta: dict = {"mpris:trackid": Variant("o", NO_TRACK)}
        if ch:
            track = snap.get("track") if state == "playing" else None
            meta = {
                "mpris:trackid": Variant("o", f"/org/decky_difm/channel/{ch['key']}"),
                "xesam:title": Variant("s", (track or {}).get("title") or ch["name"]),
                "xesam:artist": Variant("as", [(track or {}).get("artist") or "DI.FM"]),
                "xesam:album": Variant("s", ch["name"]),
            }
            if ch.get("img"):
                meta["mpris:artUrl"] = Variant("s", ch["img"])
        volume = max(0.0, min(1.0, snap.get("volume", 60) / 100.0))
        can_play = bool(snap.get("has_key"))
        changed: dict = {}
        if status != p.status:
            p.status = status
            changed["PlaybackStatus"] = Variant("s", status)
        if {k: v.value for k, v in meta.items()} != {k: v.value for k, v in p.metadata.items()}:
            p.metadata = meta
            changed["Metadata"] = Variant("a{sv}", meta)
        if abs(volume - p.volume) > 1e-6:
            p.volume = volume
            changed["Volume"] = Variant("d", volume)
        if can_play != p.can_play:
            p.can_play = can_play
            p.can_go = can_play
            changed["CanPlay"] = Variant("b", can_play)
            changed["CanGoNext"] = Variant("b", can_play)
            changed["CanGoPrevious"] = Variant("b", can_play)
        if changed:
            p.emit_properties_changed(changed)
