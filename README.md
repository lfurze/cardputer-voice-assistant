# Cardputer Voice Assistant

> Hold a button on a pocket keyboard, talk to your Mac, and hear Claude answer — at home or anywhere in the world.

A hands-free voice remote for [Claude Code](https://claude.com/claude-code) running on a Mac mini, built on an [M5Stack Cardputer ADV](https://docs.m5stack.com/) (an ESP32‑S3 handheld with a screen, keyboard, mic and speaker). Hold **OPT**, speak, and the device streams your voice to the Mac, which transcribes it, runs it through a warm Claude agent that can actually *do things on the machine*, speaks the reply back in a British voice, and shows the transcript on the little screen.

It works on your home Wi‑Fi over the LAN, and — through a Tailscale Funnel — from a phone hotspot on the other side of the planet, all with the same hold‑to‑talk gesture.

```
        ┌──────────────────────────┐                 ┌─────────────────────────────────────┐
        │   Cardputer ADV (ESP32)  │                 │            Mac mini (always on)     │
        │                          │   1 TCP/TLS     │                                     │
        │  mic ──▶ I2S ──▶ stream ─┼──── conn ──────▶│  stt_server.py (:2324)              │
        │  [OPT held]              │  token + audio  │   ├─ mlx-whisper  (speech → text)   │
        │                          │                 │   ├─ Claude Agent SDK (warm, Haiku) │
        │  screen ◀── chat view ◀──┼──── reply ──────┤   │    └─ acts on the Mac, confirms │
        │  speaker ◀── I2S ◀── pcm │  text + audio   │   └─ Piper TTS    (text → speech)   │
        └──────────────────────────┘                 └─────────────────────────────────────┘
              LAN at home  ·  Tailscale Funnel (TLS) when away
```

---

## What it does

- **A home menu of modes.** The device boots to a launcher you drive with the number keys (or `;`/`.` + Enter): **Assistant**, **Translator**, **Notes**, **Terminal**, **Settings**. Backtick (`` ` ``) returns to the menu from any voice mode.
- **Push‑to‑talk voice control.** In any voice mode, hold **OPT**, speak, release. That's the whole interface.
- **Real actions, not just answers** (Assistant). The Mac side runs a Claude Code agent with tools — it can read files, run commands, create notes, check things. Read‑only questions are answered directly.
- **Live translation** (Translator). Speak English or French; the Mac auto‑detects, translates the other way, and speaks the result back in a language‑appropriate voice (Thomas for French, etc.). A second warm Claude does the translating.
- **Voice notes** (Notes). Dictate a thought; it's appended, timestamped, to a markdown file in your sync folder. The reply is just "Noted."
- **A soft confirmation gate.** Before anything that changes state (create / edit / delete / send / install / run), the assistant says what it's about to do and waits for you to say *"yes"*. Read‑only requests skip the gate.
- **Conversation on the screen.** Voice modes show a scrolling chat — `YOU` (what it heard) and `CC` (the reply) — plus a status bar (`READY` / `REC` / `THINKING` / `SPEAK`) with the mode name. **Terminal** is a full tmux client over the LAN when you're home.
- **British voice.** Replies are spoken with a warm neural TTS voice (Piper `en_GB-alan-medium`).
- **Works away from home.** Off your home network, the device joins your phone hotspot and reaches the Mac through a Tailscale Funnel — no port forwarding, works behind Starlink/CGNAT.
- **Warm and fast.** A persistent Claude agent keeps the model "hot" so there's no multi‑second cold start on every turn. ~4–5 s end‑to‑end on the LAN.

## How it works (one turn)

1. You hold **OPT**. The device powers up the ES8311 mic, opens one connection to the Mac (LAN first, Tailscale Funnel as fallback), and sends a shared‑secret token.
2. While held, it **streams** the microphone to the Mac in small length‑framed chunks (the ESP32 has only ~128 KB of RAM, so it can't buffer the whole clip — see [the journey](docs/JOURNEY.md)).
3. You release. The device sends an end‑marker and waits on the same socket.
4. The Mac transcribes the audio with `mlx-whisper`, feeds the text to a **warm persistent Claude agent**, and gets a short spoken‑style reply (proposing first if the action changes state).
5. The Mac sends back a single frame: the transcript + the reply text, then the reply audio.
6. The device shows `YOU`/`CC` on screen and plays the audio through the ES8311 speaker.

## Repository layout

```
cardputer-voice-assistant/
├── README.md               ← you are here
├── docs/
│   ├── JOURNEY.md          The full build story — every iteration, dead-end, and fix
│   ├── ARCHITECTURE.md     Components, data flow, design decisions
│   ├── PROTOCOL.md         The exact wire protocol (framing, token, reply)
│   ├── HARDWARE.md         Cardputer ADV pinout, ES8311 / TCA8418 / ST7789, firmware
│   ├── SETUP.md            Build it yourself: mini services, device flash, end to end
│   ├── REMOTE-ACCESS.md    Tailscale Funnel, CGNAT, TLS on the ESP32, multi-network Wi-Fi
│   └── TROUBLESHOOTING.md  Every failure mode we hit and how to fix it
├── mini/                   Mac side
│   ├── stt_server.py       The voice service (STT → Claude → TTS), port 2324
│   ├── pty_bridge.py       tmux terminal bridge, port 2323
│   ├── tmux.conf           isolated tmux server config
│   ├── agent/CLAUDE.md     context for the voice agent's working dir
│   └── launchd/            the two LaunchAgents that keep the services alive
├── device/                 Cardputer side (MicroPython)
│   ├── term.py             the client: chat UI + push-to-talk + terminal
│   ├── main.py             boot entry / recoverable HTTP fallback
│   └── lib/                vendored third-party drivers (display, keyboard, codec)
└── tests/                  diagnostic scripts used while building (LAN, funnel, TLS, memory)
```

## Quick start

Full instructions are in **[docs/SETUP.md](docs/SETUP.md)**. The short version:

**Mac side**
1. `pip install --break-system-packages claude-agent-sdk mlx-whisper piper-tts numpy` (plus `ffmpeg`)
2. Install the Claude Code CLI and `claude login` (the agent uses your subscription — no API key).
3. Put a shared secret in `~/.cardputer/voice_token.txt`.
4. Drop the `mini/launchd/*.plist` files in `~/Library/LaunchAgents/` and `launchctl load` them.

**Device side**
1. Flash MicroPython v1.28 (generic ESP32‑S3) to the Cardputer.
2. Edit `device/term.py` — set `NETWORKS` (your Wi‑Fi), `TOKEN` (matching the file above), `FUNNEL_HOST`, and `HOSTS` (your Mac's LAN IPs).
3. Copy `device/term.py`, `device/main.py`, and `device/lib/*` to the board with `mpremote`.

**Remote (optional)**
- `tailscale funnel --bg --tls-terminated-tcp=443 tcp://localhost:2324` on the Mac → see [docs/REMOTE-ACCESS.md](docs/REMOTE-ACCESS.md).

## A note on the build

This project was built end‑to‑end in a series of live sessions with Claude Code, going from "can this ESP32 even capture a microphone" to a globally‑reachable voice assistant. The interesting part isn't just the final code — it's the path: UIFlow fighting us for the USB port, a keyboard driver that mis‑wrote its own registers, a reverse‑connection that couldn't survive NAT, a macOS privacy prompt that hung the agent for 86 seconds, and an out‑of‑memory crash that forced a rewrite from buffering to streaming. **[docs/JOURNEY.md](docs/JOURNEY.md)** tells the whole story.

## Security note

The voice agent runs with permissions bypassed so it can act unattended, and when remote access is on it's reachable from the public internet through the funnel. Two things keep that sane: a **shared‑secret token** the device must send before the Mac will listen, and the **soft confirmation gate** for state‑changing actions. TLS encrypts the remote link. This is a personal‑device threat model — read the trade‑offs in [docs/REMOTE-ACCESS.md](docs/REMOTE-ACCESS.md#security) before exposing it.

## License

MIT — see [LICENSE](LICENSE). Vendored drivers under `device/lib/` retain their own upstream licenses; see [device/lib/README.md](device/lib/README.md).
