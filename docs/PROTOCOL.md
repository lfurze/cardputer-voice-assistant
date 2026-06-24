# Wire Protocol

One TCP connection per turn (plain TCP on the LAN, TLS through the Tailscale Funnel). The device opens it, streams audio up, and reads the reply back on the **same** socket. Designed so it behaves identically over plain TCP and TLS — no TCP half‑close is used.

All multi‑byte integers are **big‑endian**. Audio is **16 kHz, mono, signed 16‑bit little‑endian PCM** (`s16le`) throughout.

## Device → Mac (request)

```
┌──────────────┬────────┬──────────────────────────────────────────────┬──────────────┐
│ TOKEN        │ MODE   │  audio, as a sequence of length-framed chunks  │ END MARKER   │
│ (N bytes)    │ (1)    │  repeated:  [CHUNKLEN(2)] [pcm bytes]           │  0x00 0x00   │
└──────────────┴────────┴──────────────────────────────────────────────┴──────────────┘
```

1. **TOKEN** — the shared secret, raw bytes (e.g. 16 ASCII hex chars). Sent first, before anything else. If it doesn't match, the Mac closes the connection immediately. This is the only authentication; it matters because the Funnel endpoint is public and the agent acts with permissions bypassed.
2. **MODE** — one byte naming what the Mac should do with the speech, chosen by the device's current screen: `'A'` = **Assistant** (Whisper → the acting Claude agent), `'T'` = **Translator** (Whisper auto‑detect → a translation‑only Claude → language‑appropriate `say` voice), `'N'` = **Note** (Whisper → appended to a markdown file, spoken "Noted."). Unknown/absent bytes default to `'A'` for backward compatibility.
3. **Audio chunks** — while OPT is held, the device repeatedly sends a 2‑byte big‑endian length followed by that many PCM bytes (~2 KB per chunk). A chunk length is never zero during streaming.
4. **END MARKER** — a chunk length of `0x0000` signals end‑of‑audio. The device sends this when OPT is released.

The Mac reassembles the chunks into one PCM buffer (it has the RAM; the device does not — this is why audio is streamed rather than buffered on the device).

## Mac → Device (reply, on the same socket)

```
┌──────────────┬───────────────────────────────┬───────────────────────┐
│ TXTLEN (4)   │  text = "heard" 0x1E "reply"   │  reply audio (s16le)  │
└──────────────┴───────────────────────────────┴───────────────────────┘
                                                          │
                                              connection closed = end of audio
```

1. **TXTLEN** — 4‑byte big‑endian length of the text block.
2. **text** — UTF‑8, two fields separated by `0x1E` (ASCII record separator): the transcript of what the Mac heard, then Claude's reply. The device shows these as the `YOU` and `CC` lines.
3. **reply audio** — Piper's synthesized speech as raw PCM, streamed until the Mac closes the socket. The device plays it on the ES8311 DAC and treats EOF (read returns empty) as end‑of‑audio.

## Worked example

```
device → mac:  "CHANGE_ME_SHARED_TOKEN"            # token
device → mac:  41                                  # MODE 'A' (assistant)
device → mac:  00 08  <2048 bytes pcm>             # chunk (len 2048)
device → mac:  00 08  <2048 bytes pcm>             # chunk
                 ...                                 # while OPT held
device → mac:  00 00                               # end marker (OPT released)

mac   → device: 00 00 00 2b                        # TXTLEN = 43
mac   → device: "What time is it?" 1E "It's 8:48 PM."
mac   → device: <~63 KB pcm>                       # reply audio
mac   → device: (closes socket)                    # end of audio
```

## Notes & invariants

- **No half‑close.** Earlier designs used the device half‑closing its write side to signal end‑of‑audio, plus a *separate* reverse connection (Mac→device) for the reply. Both break: half‑close is unreliable over TLS, and a reverse connection can't traverse NAT. The explicit `[0,0]` marker + same‑socket reply replaced them.
- **Timeouts.** The Mac uses a 60 s socket timeout. The idle gap between "audio uploaded" and "reply starts" (while Whisper + Claude run, up to tens of seconds) is normal; it doesn't trip the timeout because no socket op is pending during it.
- **Sanity caps.** The Mac stops reassembling at ~8 MB of audio (~4 minutes) as a guard.
- **Too short.** If the reassembled audio is under ~4 KB, the Mac replies "I didn't catch that."
- **Transport selection** is the device's: try the LAN hosts first (fast at home), fall back to a TLS connection to the Funnel host (works anywhere). Either way the byte protocol above is identical.

## Reference implementations

- Mac side: `mini/stt_server.py` → `handle()`, `_recvn()`, `write_reply()`.
- Device side: `device/term.py` → `_rec_start()`, `_rec_tick()`, `_finish()`, `_play_conn()`, `_recvn()`, `_sendall()`.
- A standalone client that speaks the protocol (useful for testing without the device): `tests/chunkcheck.py` (LAN) and `tests/funneltest.py` (through the Funnel).
