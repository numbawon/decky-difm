import {
  ButtonItem,
  DropdownItem,
  PanelSection,
  PanelSectionRow,
  SliderField,
  TextField,
  ToggleField,
  staticClasses,
} from "@decky/ui";
import { addEventListener, removeEventListener, callable, definePlugin, toaster } from "@decky/api";
import { useEffect, useMemo, useState } from "react";
import { FaHeart, FaMusic, FaPlay, FaRegHeart, FaStop } from "react-icons/fa";

type Channel = { key: string; name: string; desc: string; img: string };
type DifmState = {
  has_key: boolean;
  state: "stopped" | "connecting" | "playing" | "error";
  error: string | null;
  channel: Channel | null;
  track: { artist: string; title: string } | null;
  volume: number;
  quality: string;
  qualities: Record<string, string>;
  favorites: string[];
  resume_on_boot: boolean;
  sleep_at: number | null;
  ffplay_ok: boolean;
};

const getState = callable<[], DifmState>("get_state");
const getChannels = callable<[force: boolean], Channel[]>("get_channels");
const play = callable<[channel_key: string], DifmState>("play");
const stop = callable<[], DifmState>("stop");
const setVolume = callable<[volume: number], DifmState>("set_volume");
const setQuality = callable<[quality: string], DifmState>("set_quality");
const setListenKey = callable<[key: string], DifmState>("set_listen_key");
const clearListenKey = callable<[], DifmState>("clear_listen_key");
const toggleFavorite = callable<[channel_key: string], DifmState>("toggle_favorite");
const setResumeOnBoot = callable<[enabled: boolean], DifmState>("set_resume_on_boot");
const setSleepTimer = callable<[minutes: number], DifmState>("set_sleep_timer");
const testKey = callable<[], { ok: boolean; message: string }>("test_key");

const SLEEP_OPTIONS = [
  { data: 0, label: "Off" },
  { data: 15, label: "15 min" },
  { data: 30, label: "30 min" },
  { data: 60, label: "1 hour" },
  { data: 90, label: "90 min" },
];

const runKeyTest = async () => {
  const r = await testKey();
  toaster.toast({ title: "DI.FM Player", body: r.message });
  return r;
};

const MAX_ROWS = 40;

// the dropdown is narrow: short labels there, the full description underneath
const SHORT_QUALITY: Record<string, string> = { premium_high: "MP3 320", premium: "AAC 128", premium_medium: "AAC 64" };

function Content() {
  const [st, setSt] = useState<DifmState | null>(null);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [query, setQuery] = useState("");
  const [keyInput, setKeyInput] = useState("");
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    getState().then(setSt).catch(() => undefined);
    getChannels(false).then(setChannels).catch(() => undefined);
    const listener = addEventListener<[DifmState]>("difm_state", (s) => setSt(s));
    const tick = setInterval(() => setNow(Date.now()), 15000);
    return () => {
      removeEventListener("difm_state", listener);
      clearInterval(tick);
    };
  }, []);

  const rows = useMemo(() => {
    if (!st) return [];
    const q = query.trim().toLowerCase();
    const favs = new Set(st.favorites);
    const matches = channels.filter(
      (c) => !q || c.name.toLowerCase().includes(q) || c.key.includes(q) || c.desc.toLowerCase().includes(q)
    );
    // favorites first, then alphabetical (channels are already sorted)
    return [...matches.filter((c) => favs.has(c.key)), ...matches.filter((c) => !favs.has(c.key))];
  }, [channels, query, st]);

  if (!st) {
    return (
      <PanelSection>
        <PanelSectionRow>Loading…</PanelSectionRow>
      </PanelSection>
    );
  }

  const active = st.state === "playing" || st.state === "connecting";
  const isFav = !!st.channel && st.favorites.includes(st.channel.key);
  const sleepLeftMin = st.sleep_at ? Math.max(1, Math.ceil((st.sleep_at * 1000 - now) / 60000)) : 0;
  const status =
    st.state === "playing" ? "Playing" : st.state === "connecting" ? "Connecting…" : st.state === "error" ? "Error" : "Stopped";

  return (
    <>
      {!st.ffplay_ok && (
        <PanelSection title="Missing dependency">
          <PanelSectionRow>
            <div style={{ color: "#ff6b6b", fontSize: 12 }}>
              ffplay (part of ffmpeg) was not found. DI.FM Player needs it to play audio.
            </div>
          </PanelSectionRow>
        </PanelSection>
      )}
      {!st.has_key && (
        <PanelSection title="Set up">
          <PanelSectionRow>
            <div style={{ fontSize: 12, opacity: 0.8 }}>
              Enter your DI.FM premium listen key (di.fm → Settings → Player Settings → Listen key). It is stored only on this
              device.
            </div>
          </PanelSectionRow>
          <PanelSectionRow>
            <TextField label="Listen key" bIsPassword value={keyInput} onChange={(e) => setKeyInput(e.target.value)} />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={keyInput.trim().length < 8}
              onClick={async () => {
                const s = await setListenKey(keyInput);
                setSt(s);
                if (s.has_key) {
                  setKeyInput("");
                  runKeyTest();
                }
              }}
            >
              Save key
            </ButtonItem>
          </PanelSectionRow>
          {st.error && (
            <PanelSectionRow>
              <div style={{ color: "#ff6b6b", fontSize: 12 }}>{st.error}</div>
            </PanelSectionRow>
          )}
        </PanelSection>
      )}

      {st.has_key && (
        <PanelSection title="Now playing">
          <PanelSectionRow>
            <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
              {st.channel?.img ? (
                <img src={st.channel.img} style={{ width: 56, height: 56, borderRadius: 6, objectFit: "cover" }} />
              ) : (
                <FaMusic size={32} />
              )}
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 600 }}>{st.channel ? st.channel.name : "Nothing selected"}</div>
                <div style={{ fontSize: 12, opacity: 0.8, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {st.state === "playing" && st.track ? `${st.track.artist} – ${st.track.title}` : status}
                </div>
              </div>
            </div>
          </PanelSectionRow>
          {st.error && (
            <PanelSectionRow>
              <div style={{ color: st.state === "error" ? "#ff6b6b" : "#ffd166", fontSize: 12 }}>{st.error}</div>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              disabled={!active && !st.channel}
              onClick={async () => setSt(active ? await stop() : await play(st.channel!.key))}
            >
              {active ? (
                <>
                  <FaStop /> Stop
                </>
              ) : (
                <>
                  <FaPlay /> Play
                </>
              )}
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <SliderField
              label="Volume"
              value={st.volume}
              min={0}
              max={100}
              step={5}
              showValue
              onChange={async (v: number) => setSt(await setVolume(v))}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <DropdownItem
              label="Sleep timer"
              description={sleepLeftMin ? `Stops in ${sleepLeftMin} min` : undefined}
              rgOptions={SLEEP_OPTIONS}
              selectedOption={SLEEP_OPTIONS.find((o) => o.data >= sleepLeftMin && sleepLeftMin > 0)?.data ?? 0}
              onChange={async (o) => setSt(await setSleepTimer(o.data as number))}
            />
          </PanelSectionRow>
          {st.channel && (
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={async () => setSt(await toggleFavorite(st.channel!.key))}>
                {isFav ? <FaHeart color="#ff5c7a" /> : <FaRegHeart />} {isFav ? "Favorited" : "Add to favorites"}
              </ButtonItem>
            </PanelSectionRow>
          )}
        </PanelSection>
      )}

      {st.has_key && (
        <PanelSection title="Channels">
          <PanelSectionRow>
            <TextField label="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
          </PanelSectionRow>
          {rows.slice(0, MAX_ROWS).map((c) => (
            <PanelSectionRow key={c.key}>
              <ButtonItem
                layout="below"
                description={c.desc}
                onClick={async () => setSt(await play(c.key))}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 0 }}>
                  {c.img ? (
                    <img src={c.img} loading="lazy" style={{ width: 32, height: 32, borderRadius: 4, objectFit: "cover", flexShrink: 0 }} />
                  ) : (
                    <FaMusic size={24} style={{ flexShrink: 0 }} />
                  )}
                  <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {st.channel?.key === c.key && active ? "▶ " : ""}
                    {c.name}
                  </span>
                  {st.favorites.includes(c.key) && <FaHeart color="#ff5c7a" size={12} style={{ flexShrink: 0 }} />}
                </div>
              </ButtonItem>
            </PanelSectionRow>
          ))}
          {rows.length > MAX_ROWS && (
            <PanelSectionRow>
              <div style={{ fontSize: 12, opacity: 0.7 }}>
                Showing {MAX_ROWS} of {rows.length}. Use search to narrow down.
              </div>
            </PanelSectionRow>
          )}
          {rows.length === 0 && (
            <PanelSectionRow>
              <div style={{ fontSize: 12, opacity: 0.7 }}>{channels.length ? "No matches." : "Loading channels…"}</div>
            </PanelSectionRow>
          )}
        </PanelSection>
      )}

      {st.has_key && (
        <PanelSection title="Settings">
          <PanelSectionRow>
            <DropdownItem
              label="Stream quality"
              description={st.qualities[st.quality]}
              rgOptions={Object.keys(st.qualities).map((data) => ({ data, label: SHORT_QUALITY[data] ?? data }))}
              selectedOption={st.quality}
              onChange={async (o) => setSt(await setQuality(o.data as string))}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ToggleField
              label="Resume last channel at startup"
              checked={st.resume_on_boot}
              onChange={async (v: boolean) => setSt(await setResumeOnBoot(v))}
            />
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => runKeyTest()}>
              Test listen key
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={async () => setSt(await clearListenKey())}>
              Remove listen key
            </ButtonItem>
          </PanelSectionRow>
        </PanelSection>
      )}
    </>
  );
}

export default definePlugin(() => ({
  name: "DI.FM Player",
  titleView: <div className={staticClasses.Title}>DI.FM Player</div>,
  content: <Content />,
  icon: <FaMusic />,
  // Music keeps playing from the backend when the panel is closed or the plugin UI reloads, so nothing to tear down here.
  onDismount() {},
}));
