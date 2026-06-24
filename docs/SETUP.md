# Setup

Building the whole thing from scratch: the Mac services, the device firmware + code, and (optionally) remote access. Assumes macOS on the Mac side and an M5Stack Cardputer ADV.

> Replace the placeholders that came from sanitizing this repo: `YOUR_HOME_SSID`, `YOUR_HOME_PASSWORD`, `YOUR_HOTSPOT_SSID`, `YOUR_HOTSPOT_PASSWORD`, `CHANGE_ME_SHARED_TOKEN`, `YOUR-MACHINE.tailNNNN.ts.net`, the LAN IPs in `HOSTS`, and `YOUR_USERNAME` in the launchd plists.

---

## 1. Mac mini — dependencies

```bash
# Python deps (this build uses Homebrew's python3; --break-system-packages because it's externally managed)
/opt/homebrew/bin/python3 -m pip install --break-system-packages \
    claude-agent-sdk mlx-whisper piper-tts numpy

brew install ffmpeg            # used by the `say` TTS fallback path
```

- **Claude Code CLI** must be installed and logged in: run `claude` once and `claude login`. The agent uses your **subscription** — no `ANTHROPIC_API_KEY` needed (and if one is set in the service's environment it would switch to per‑token billing, so leave it unset).
- **Piper voice:** download `en_GB-alan-medium.onnx` (+ its `.json`) into `~/.cardputer/voices/`. Any Piper voice works; point `VOICE_PATH` in `stt_server.py` at it.
- **Whisper:** `mlx-whisper` pulls `whisper-large-v3-turbo` on first use.

## 2. Mac mini — files and secret

```bash
mkdir -p ~/.cardputer/agent ~/.cardputer/voices
cp mini/stt_server.py mini/pty_bridge.py mini/tmux.conf ~/.cardputer/
cp mini/agent/CLAUDE.md ~/.cardputer/agent/

# the shared secret the device must send (any string; keep it private)
echo 'CHANGE_ME_SHARED_TOKEN' > ~/.cardputer/voice_token.txt

# the agent's save folder (so it never writes to TCC-protected Desktop/Documents/Downloads)
mkdir -p ~/sync/projects/tools/cardputer   # the agent's save folder (matches SYS_PROMPT in stt_server.py)
```

`stt_server.py` reads the token from `~/.cardputer/voice_token.txt` (falling back to the hard‑coded constant). Edit the `SYS_PROMPT` if you want to change the save folder, voice rules, or confirm‑gate behaviour.

## 3. Mac mini — services (launchd)

```bash
cp mini/launchd/com.example.cardputer-stt.plist    ~/Library/LaunchAgents/
cp mini/launchd/com.example.cardputer-bridge.plist ~/Library/LaunchAgents/
# edit the plists: replace YOUR_USERNAME in the paths, and fix the python path / ProgramArguments if needed

launchctl load ~/Library/LaunchAgents/com.example.cardputer-stt.plist
launchctl load ~/Library/LaunchAgents/com.example.cardputer-bridge.plist
# restart after edits:
launchctl kickstart -k gui/$(id -u)/com.example.cardputer-stt
```

Logs go to `~/.cardputer/stt.log` and `~/.cardputer/bridge.log`. On a healthy start `stt.log` shows:

```
[stt] warm claude starting
[stt] warm claude connected
[stt] whisper warm
[stt] piper warm
[stt] voice assistant listening on 2324 (token-gated, reply on same conn)
```

### Smoke‑test the Mac side without the device
`tests/chunkcheck.py` speaks the protocol over the LAN (synthesizes a question with `say`, streams it, prints the reply). Expect a transcript + reply + audio byte count in ~4–5 s.

## 4. Device — flash MicroPython

1. Enter download mode: hold **BtnGO**, tap **BtnRST**, release **BtnGO** (screen goes black).
2. Flash generic **MicroPython v1.28 (ESP32_GENERIC_S3)** at `0x0` with `esptool --before no-reset`.
3. Tap **BtnRST** to boot.

(Tooling: `python3 -m venv venv && venv/bin/pip install esptool mpremote`.)

## 5. Device — configure and copy code

Edit `device/term.py`:

```python
NETWORKS = (("YOUR_HOME_SSID", "YOUR_HOME_PASSWORD"),
            ("YOUR_HOTSPOT_SSID", "YOUR_HOTSPOT_PASSWORD"))   # tried in order, in-range wins
HOSTS = ("192.168.1.10", "192.168.1.11")                      # your Mac's LAN IP(s)
FUNNEL_HOST = "YOUR-MACHINE.tailNNNN.ts.net"                  # see REMOTE-ACCESS.md
TOKEN = b"CHANGE_ME_SHARED_TOKEN"                             # must match voice_token.txt
```

Copy everything to the board:

```bash
P=/dev/cu.usbmodemXXXX
mpremote connect $P fs cp device/term.py :term.py
mpremote connect $P fs cp device/main.py :main.py
for f in device/lib/*.py; do mpremote connect $P fs cp "$f" ":$(basename $f)"; done
mpremote connect $P reset
```

The device boots, scans Wi‑Fi, joins a known network, tries the LAN tmux bridge, and lands in the **chat view** showing `READY`.

## 6. Use it

- **Hold OPT**, speak, release. The transcript appears as `YOU`, the reply as `CC`, and plays through the speaker.
- **FN+T** flips to the tmux terminal (only attached when the LAN bridge is reachable).
- State‑changing requests get a spoken proposal first — answer **"yes"** to proceed.

## 7. Remote access (optional)

To use it away from home, set up the Tailscale Funnel — see **[REMOTE-ACCESS.md](REMOTE-ACCESS.md)**.

---

## Updating the device later

`mpremote` interrupts the running program automatically, so re‑pushing is just:

```bash
mpremote connect $P fs cp device/term.py :term.py && mpremote connect $P reset
```

If the board is mid‑task, give it a moment; `mpremote` sends Ctrl‑C first.
