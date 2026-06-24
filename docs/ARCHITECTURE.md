# Architecture

## Two halves

The system is split across the **Cardputer** (a thin client — captures audio, plays audio, draws the screen) and the **Mac mini** (does all the heavy lifting — speech recognition, the LLM agent, and text‑to‑speech). The ESP32 is far too small to run any of the AI parts; its job is I/O and networking.

```
┌─────────────────────────────── Cardputer ADV (ESP32-S3, MicroPython) ───────────────────────────────┐
│                                                                                                      │
│  ES8311 mic ──I2S RX──▶ term.py ──────────┐                                                           │
│  TCA8418 keyboard ────▶ (OPT = PTT)        │  one TCP (LAN) / TLS (Funnel) connection                 │
│  ST7789 display ◀────── Chat view          ├────────────────────────────────────────────────┐        │
│  ES8311 speaker ◀─I2S TX─ playback         │                                                  │        │
└────────────────────────────────────────────┼──────────────────────────────────────────────────┼────────┘
                                              │                                                  │
                            token + audio chunks ▼                            text + reply audio ▲
┌─────────────────────────────────────────────┼──────────────────────────────────────────────────┼────────┐
│  Mac mini (macOS, launchd services)          │                                                  │        │
│                                              ▼                                                  │        │
│  stt_server.py  :2324  ── handle() ── token check ── reassemble PCM ──▶ mlx-whisper ──▶ text     │        │
│                                                                              │                  │        │
│                                                            warm Claude Agent SDK (Haiku) ◀──────┘        │
│                                                              (acts on the Mac, confirm-first)            │
│                                                                              │                           │
│                                                                          Piper TTS ──▶ reply audio ──────┘
│                                                                                                          │
│  pty_bridge.py  :2323  ── tmux -L cardputer  (the FN+T terminal, LAN only)                               │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## Components

### Device — `device/term.py`
The single client program. Responsibilities:

- **Wi‑Fi** — `wifi()` scans and joins the first in‑range known network (`NETWORKS`): home, then phone hotspot.
- **Push‑to‑talk** — `_rec_start` / `_rec_tick` / `_rec_stop` / `_finish`. On OPT‑down it inits the mic and opens the connection; while held it streams mic chunks; on OPT‑up it sends the end‑marker and reads the reply.
- **Connection** — `_open_conn()` tries the LAN hosts first, then falls back to a TLS connection to the Tailscale Funnel.
- **Chat view** — the `Chat` class renders the status bar + `YOU`/`CC`/`SYS` lines to the ST7789.
- **Terminal** — a full VT100 emulator (`Term` class) that renders the Mac's tmux session; reachable with **FN+T** when the LAN bridge is up.
- **Playback** — `_play_conn` reads the reply frame, updates the chat, and streams the audio to the ES8311 DAC.

`device/main.py` is the boot entry: it tries `term.run()`, and only if Wi‑Fi never comes up does it fall back to a tiny recoverable HTTP server (so the board is never bricked on the network).

### Mac — `mini/stt_server.py` (port 2324)
The voice service. One `handle()` per connection:

1. Read and verify the **shared‑secret token**; drop the connection otherwise.
2. Reassemble the **chunk‑streamed** audio into a PCM buffer.
3. `transcribe()` → `mlx-whisper` (`whisper-large-v3-turbo`, warmed at startup).
4. `ask_claude()` → the **warm agent** (see below).
5. `tts_pcm()` → Piper neural TTS (`en_GB-alan-medium`, 22050→16000 Hz resample; `say` as a fallback).
6. `write_reply()` → send the text frame + audio back on the same socket.

### Mac — the warm Claude agent (`WarmClaude` in `stt_server.py`)
A persistent `ClaudeSDKClient` (Claude Agent SDK) living in a dedicated asyncio‑loop thread, so the CLI cold start is paid once at boot. Turns are serialized through it with a lock. Key options:

- `system_prompt = {"type": "preset", "preset": "claude_code", "append": SYS_PROMPT}` — full Claude Code behaviour plus our safety/voice rules.
- `permission_mode = "bypassPermissions"` — acts unattended.
- `model = "haiku"`, `cwd = ~/.cardputer/agent`, `cli_path` set explicitly so launchd's minimal PATH still finds the CLI.
- **Auth:** the bundled `claude` CLI's subscription login — no API key.

The single long‑lived conversation is what makes the **confirm‑first gate** work: the "yes" turn lands in the same context as the proposal.

### Mac — `mini/pty_bridge.py` (port 2323)
A TCP↔tmux bridge for the **FN+T terminal**. An isolated tmux server (`tmux -L cardputer`, config in `tmux.conf`) starting in `~/sync`. LAN‑only by choice. Independent of the voice path.

### Process management — `mini/launchd/`
Two LaunchAgents (`RunAtLoad` + `KeepAlive`) keep the services running and restart them on crash:

- `com.example.cardputer-stt.plist` → `stt_server.py`
- `com.example.cardputer-bridge.plist` → `pty_bridge.py`

## Data flow, one turn

```
OPT down ─▶ mic on + open conn + send TOKEN
   │
   ├─ (held) mic → [len][chunk] → conn  ………  streamed live, ~2 KB at a time
   │
OPT up ──▶ send [0,0] end-marker ─▶ wait on same socket
                                        │
                       Mac: token ok → reassemble PCM → Whisper → warm Claude → Piper
                                        │
   chat YOU/CC + speaker ◀── [txtlen][heard␞reply][audio] ◀── Mac writes reply, closes
```

## Why these choices

- **All AI on the Mac.** The ESP32 can't run Whisper/an LLM/neural TTS. The device is deliberately dumb.
- **One connection, request→response.** A reverse connection (Mac→device) is simpler on a LAN but dies behind NAT. One outbound connection works everywhere.
- **Streaming, not buffering.** 128 KB of RAM can't hold seconds of audio; stream it and reassemble on the Mac.
- **Chunk framing over half‑close.** TLS doesn't do TCP half‑close cleanly, so an explicit `[0,0]` end‑marker is used instead — identical behaviour on LAN and Funnel.
- **A warm persistent agent.** Removes the per‑turn CLI cold start and gives free conversation continuity for the confirm gate.
- **Subscription auth.** Reuses the existing `claude` login; no API key to manage or bill.

See **[PROTOCOL.md](PROTOCOL.md)** for the exact bytes and **[REMOTE-ACCESS.md](REMOTE-ACCESS.md)** for the networking.
