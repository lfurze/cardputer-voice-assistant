# The Journey

How this went from "can this little keyboard even talk to a computer" to a voice assistant you can use from a phone hotspot in another country. Roughly chronological. The fixes are more interesting than the features, so they're called out.

---

## Phase 0 — Getting a foothold on the hardware

The Cardputer ADV ships with M5Stack's **UIFlow2** firmware, which reserves the USB port for its own IDE protocol and refuses to give you a programmable REPL. Worse, `esptool` couldn't software‑reset this particular chip into the bootloader over native USB.

**Fix:** flash stock **MicroPython v1.28.0** (`ESP32_GENERIC_S3`) at `0x0`. The trick to enter download mode is mechanical — **hold BtnGO, tap BtnRST, release BtnGO** (the on/off‑switch method is unreliable). After flashing, esptool's "hard reset via RTS" doesn't reboot this chip either; you tap BtnRST by hand.

With a real Python REPL, the first useful artifact was a **headless HTTP command server** in `/flash/main.py`: `POST /exec` runs arbitrary MicroPython and returns the output, with state persisted across calls. That `/exec` endpoint became the workbench for everything that followed — bring up a peripheral by POSTing code at it, read back what happened, no blind flashing.

## Phase 1 — Waking up the screen and keyboard

The display is an **ST7789** on SPI. Getting a correct, non‑mirrored, right‑coloured image needed custom rotation tables (the panel has odd offsets: `offset_x=52, offset_y=40`, inverted). Landscape ends up 240×135.

The keyboard was the first real fight. The Cardputer **ADV** uses a **TCA8418** I²C key‑matrix expander (`0x34`) — *not* the original Cardputer's 74HC138 matrix. The vendor's driver has a bit‑register abstraction that **mis‑writes the configuration**. The breakthrough was writing the registers manually:

- `KP_GPIO` rows/cols, and crucially `EVTMODE` (`0x20/0x21/0x22`) to push key events into the FIFO — *that* was the missing piece.
- The TCA8418 does **not** auto‑increment its register pointer, so you read config registers one byte at a time.
- Decode events: count = `reg 0x03 & 0x0F`, pop = `reg 0x04` (bit7 = press, low 7 bits = `row*10+col+1`).

An I²C scan also turned up `0x18` (an audio codec) and `0x69` (an IMU) — both of which mattered later.

## Phase 2 — An on‑device terminal, then a real terminal

First a self‑contained terminal: type Python on the device keyboard, it runs on‑device, output renders to the screen. Useful, but the screen is 30×16 characters — cramped.

Then the better idea: make the Cardputer a **thin client for a terminal running on the Mac mini**. The ESP32 can't do SSH, so instead:

- **Mac side:** `pty_bridge.py` — a TCP server (port 2323) that wires the socket to an isolated `tmux` session (`tmux -L cardputer`). Runs as a launchd service so it's always up.
- **Device side:** `term.py` became a small ANSI/VT100 emulator — it renders the tmux session to the ST7789 and sends keystrokes back. Validated offline by feeding it real shell output and diffing the screen buffer against `tmux capture-pane`.

Now you could boot the Cardputer and be looking at a live shell on the Mac. You could even type `claude` and run Claude Code on it — at 30×16, heroically cramped, but real.

## Phase 3 — Audio: the part everyone says is hard

The mystery codec at I²C `0x18` turned out to be an **ES8311**. The generic MicroPython firmware *does* include `machine.I2S`. After a pile of register pokes, the microphone produced a live, non‑silent 16 kHz signal:

- **Mic (ES8311 ADC):** a specific init sequence over I²C, then `I2S(1, sck=41, ws=43, sd=46, mode=RX, 16-bit mono, 16 kHz)`.
- **Speaker (ES8311 DAC):** a different init sequence, `I2S(1, sck=41, ws=43, sd=42, mode=TX, ...)`. (Same I²S peripheral, different data pin and config — you can't RX and TX at once.)

## Phase 4 — Push‑to‑talk dictation

The first voice feature: hold **OPT** → capture the mic and stream 16 kHz PCM over Wi‑Fi to a new Mac service on port 2324 → transcribe with **`mlx-whisper`** (`whisper-large-v3-turbo`, kept warm in memory) → type the transcript into the tmux session via `tmux send-keys` (no auto‑Enter, so you review before running). A red square in the corner meant "recording." On‑device speech‑to‑text is impossible on an ESP32, so the Mac does it.

## Phase 5 — From dictation to assistant

OPT got upgraded from "type what I said" to a full round trip: transcribe → `claude -p` (headless Claude Code, acting on the Mac) → **Piper** neural TTS → stream the reply audio back to the device, which plays it through the ES8311 speaker. Replies came back in a British male voice (`en_GB-alan-medium`).

Two design choices landed here and stuck:

- **Model = Haiku**, for latency.
- **A soft confirmation gate.** A system prompt makes the agent state its intent and ask for "yes" before any state‑changing action; read‑only questions answer directly. It's *soft* (prompt discipline, not an enforced permission tool), but it works.

**The first nasty bug:** continuity for the "yes" used `claude -p --continue`, run in `~/sync`. That collided with a live interactive Claude Code session in the same directory and **hung for 180 seconds**. Fix: give the voice agent its own isolated working directory (`~/.cardputer/agent`, with its own `CLAUDE.md`). Lesson: never point a headless `--continue` at a directory that has live sessions.

## Phase 6 — The screen should show the conversation

The tmux terminal was "basically hopeless" for Claude Code's full TUI at 30×16. So the screen was repurposed: instead of a terminal, it became a **voice chat view** — a status bar (`READY` / `REC` / `THINKING` / `SPEAK`) plus scrolling `YOU` / `CC` lines.

The catch: the transcript text only existed on the Mac. So the reply protocol grew a **text frame** — `4‑byte length | "heard ␞ reply" | audio` — sent before the audio, so the device can show both sides of the turn and then play the sound. The tmux terminal didn't go away; it moved to **FN+T** (toggle), kept alive in the background so flipping to it is instant. Validated end‑to‑end by impersonating the device over the sockets.

## Phase 7 — Killing the cold start (the warm agent)

Every `claude -p` invocation cold‑started the whole CLI — Node, MCP servers, the lot — on **every turn**. The fix was a **persistent, warm Claude agent**: the Python [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python)'s `ClaudeSDKClient`, held open in a dedicated asyncio loop thread, with turns serialized through it. The cold start is paid **once at boot**; every turn after is just inference.

Three things were verified by direct test rather than trusted:

- **Auth.** Some docs claim the SDK *requires* an `ANTHROPIC_API_KEY`. It does not — it drives the same `claude` CLI, which uses your **subscription** login. No API key, same billing as `claude -p`. (Confirmed by running a turn with the key unset.)
- **Context.** The single persistent conversation keeps state, so a follow‑up "yes" still confirms the prior proposal — this cleanly replaces the old `--continue`.
- **The honest latency result.** The cold start turned out to be a *smaller* part of the lag than estimated. For trivial read‑only queries, warm ≈ cold, because the time is dominated by Whisper (~2.5 s) + Haiku inference (~3.5 s), not the process spawn. **Where warm genuinely wins is the confirm flow** — the old path cold‑started the CLI *twice* (once to propose, once for the "yes"); the warm path pays neither.

## Phase 8 — The macOS privacy trap

Testing "create a file on my desktop" through the live service: turn one proposed fine; turn two ("yes") **hung for 86 seconds** and the file never appeared. In isolation, writing to `/tmp` worked in ~4 s. The difference: **`~/Desktop` is a macOS TCC‑protected folder**, and the background (launchd) agent has no way to get the privacy approval prompt, so the write blocks forever.

There were two possible fixes — grant Full Disk Access (a GUI chore, broad), or **redirect**. We chose redirect: the system prompt now gives the agent a save folder (`~/sync/projects/tools/cardputer`) and tells it to **never** touch Desktop/Documents/Downloads. Ask for the desktop and it cheerfully puts the file in the save folder and tells you so. Bonus: the save folder is synced across devices. Verified: "save shopping.txt on my desktop" → proposes the cardputer folder, "yes" creates it in ~5 s, no hang.

## Phase 9 — Working away from home

The goal: use it on a phone hotspot, anywhere. Two hard constraints shaped everything:

- **Starlink is CGNAT** — no public IP, so no port forwarding. Anything that reaches in has to be *dialed out* from the Mac.
- **The ESP32 can't run Tailscale/WireGuard**, so the Cardputer can't join the tailnet. It's a plain TCP client on whatever Wi‑Fi it lands on.

And one architectural blocker: the reply used a **reverse connection** (the Mac dialing back to the device on port 2325). That can't survive NAT. So the protocol was collapsed to **one connection** — the device opens a socket, the Mac replies on that same socket.

Transport chosen: **Tailscale Funnel** (free; the Mac already runs Tailscale). `--tls-terminated-tcp=443` exposes the voice service publicly at `your-machine.ts.net:443`, TLS‑terminated and forwarded to local port 2324. Funnel routes by **SNI**, so the client must send the hostname in the TLS handshake.

The crucial unknown — **can the ESP32 do TLS with SNI?** A probe on the device confirmed it: the MicroPython firmware has `ssl` with `mbedtls`, `wrap_socket(..., server_hostname=...)`, and a real handshake to a public HTTPS host succeeded. Funnel was viable.

To keep this safe, since the funnel is public and the agent runs with permissions bypassed, the device must lead every connection with a **shared‑secret token** or the Mac drops it instantly. And the device boot logic gained an **"away mode"**: if the LAN tmux bridge is unreachable, it no longer falls back to a recovery HTTP server — it stays in the voice UI and routes over the funnel. The full remote path verified end‑to‑end through the public endpoint.

Wi‑Fi also became **multi‑network**: the device scans and joins whichever known SSID is in range — home network at home, phone hotspot away. (Gotcha: iPhone hotspots default to 5 GHz; the ESP32 is 2.4 GHz‑only, so you must enable **"Maximize Compatibility"** or the device can't even see it.)

## Phase 10 — The out‑of‑memory crash, and the streaming rewrite

First real‑device test of the away build, *at home*: **"err memory allocation"** on the screen, twice. The redesign for remote had switched the device from streaming the mic live to **buffering the whole recording** and sending it in one shot (which had seemed cleaner for TLS). But a check showed the board has only **~128 KB of free heap and no PSRAM** — a few seconds of 16 kHz audio (160 KB+) doesn't fit, and the `join()` to assemble it doubled the peak. `MemoryError`.

The fix went back to **streaming**, but in a form that works over TLS too: the device streams the mic in small **length‑framed chunks** (`[len][chunk] … [0,0]=end`) over the one connection, and the Mac — which has gigabytes — reassembles them. Chunk framing needs no half‑close, so it behaves identically over plain TCP (LAN) and TLS (Funnel). Fixed, tiny memory footprint. Re‑verified: **LAN ~4.5 s, Funnel ~9.8 s** (warm; the first request after an idle period is slower while the Tailscale relay warms up, then it's fast again).

---

## Things that bit us, distilled

| Symptom | Cause | Fix |
|---|---|---|
| No REPL over USB | UIFlow reserves the port | Flash stock MicroPython |
| Keyboard silent | Vendor driver mis‑writes TCA8418 config | Write registers manually; enable EVTMODE FIFO |
| `claude -p` hangs 180 s | `--continue` collided with a live session in the same dir | Isolated working directory |
| File‑write hangs 86 s | macOS TCC blocks background writes to Desktop/Documents/Downloads | Redirect saves to a non‑protected synced folder |
| Per‑turn cold start | `claude -p` reboots the CLI every turn | Persistent warm `ClaudeSDKClient` |
| Reply can't reach device when away | Reverse connection (Mac → device) dies behind NAT | One connection; reply on the same socket |
| Can't reach the Mac at all when away | Starlink CGNAT, ESP32 can't run Tailscale | Tailscale Funnel (TLS, dialed out from the Mac) |
| `err memory allocation` | Buffering whole clip in 128 KB heap | Stream the mic in length‑framed chunks |
| ESP32 can't see iPhone hotspot | Hotspot defaults to 5 GHz | iPhone → "Maximize Compatibility" (2.4 GHz) |

See **[TROUBLESHOOTING.md](TROUBLESHOOTING.md)** for the operational version of this table.
