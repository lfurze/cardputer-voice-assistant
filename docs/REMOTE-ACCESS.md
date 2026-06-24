# Remote Access (away from home)

The goal: hold OPT and talk to your Mac from anywhere — a café, a hotel, the other side of the world — over a phone hotspot. This page explains the constraints, the chosen design (Tailscale Funnel), and the setup.

## The constraints that shaped the design

1. **Starlink (and most home internet behind CGNAT) has no public IP.** You can't port‑forward to the Mac. Anything that reaches in has to be **dialed out** from the Mac.
2. **The ESP32 can't run Tailscale/WireGuard.** So the Cardputer can't join your tailnet — it's a plain TCP client on whatever Wi‑Fi it's on.
3. **The reply originally used a reverse connection** (Mac → device). That can't traverse NAT. Fixed by collapsing to **one connection** with the reply on the same socket (see [PROTOCOL.md](PROTOCOL.md)).

Given (1) and (2), the transport has to be something the Mac dials *out* to, that the device can then reach over plain TLS. That's **Tailscale Funnel**.

## How Funnel is used

`tailscale funnel --tls-terminated-tcp=443 tcp://localhost:2324` exposes the voice service at a **public** address — `your-machine.tailNNNN.ts.net:443` — with Tailscale terminating TLS at its edge and forwarding the decrypted bytes to local port 2324. Funnel routes incoming connections by the **SNI hostname** in the TLS handshake, which is why the device must send `server_hostname`.

```
Cardputer (phone hotspot) ──TLS:443 (SNI=your-machine.ts.net)──▶ Tailscale Funnel edge
                                                                        │ (TLS terminated)
                                                                        ▼
                                                          Mac mini  localhost:2324  (stt_server)
```

The ESP32 connects with `ssl.wrap_socket(sock, server_hostname=FUNNEL_HOST)`. The MicroPython firmware's `mbedtls` does TLS + SNI — verified with a live handshake (`tests/tlscheck.py`).

## Setup

### 1. Enable Funnel on your tailnet (one‑time, GUI)
The first `tailscale funnel` run prints a consent URL like `https://login.tailscale.com/f/funnel?node=...`. Open it while logged into your tailnet (you must be the tailnet owner/admin). This also provisions the HTTPS certificate Funnel needs.

### 2. Bring up the funnel on the Mac
```bash
tailscale funnel --bg --tls-terminated-tcp=443 tcp://localhost:2324
tailscale funnel status     # should show:  tcp://your-machine.tailNNNN.ts.net:443 (TLS terminated, Funnel on)
```
This persists across reboots (tailscaled stores the config). To remove it: `tailscale funnel --tls-terminated-tcp=443 off`.

### 3. Point the device at it
In `device/term.py`: `FUNNEL_HOST = "your-machine.tailNNNN.ts.net"` (and `FUNNEL_PORT = 443`).

### 4. Verify end‑to‑end (without leaving home)
`tests/funneltest.py` connects to the **public** funnel endpoint over TLS, sends the token + audio, and prints the reply — exactly what the device does from a hotspot. It even works run from the Mac itself (it routes out to the Tailscale edge and back).

## Connecting the device away from home (phone hotspot)

The device knows multiple Wi‑Fi networks (`NETWORKS` in `term.py`) and joins whichever is in range — home network at home, phone hotspot away. No manual switching.

**Procedure away from home:**
1. iPhone: **Settings → Personal Hotspot → On**, and **Maximize Compatibility ON**.
2. Tap **BtnRST** on the Cardputer so it rescans and joins the hotspot.
3. Hold **OPT** and talk.

> ⚠️ **The 2.4 GHz gotcha.** iPhone hotspots default to 5 GHz. The ESP32 is **2.4 GHz‑only** and won't even *see* a 5 GHz hotspot. "Maximize Compatibility" forces 2.4 GHz — without it, nothing connects.

The device tries the LAN first and falls back to the funnel automatically, so the *same* device and gesture work at home and away.

## Latency

- **LAN:** ~4–5 s end‑to‑end (Whisper + Haiku + TTS dominate).
- **Funnel, warm:** ~9–10 s. The first request after an idle period can take ~25–30 s while the Tailscale relay warms up, then it's fast again.

## Security

This is the part to think about before turning it on.

- **The funnel endpoint is public.** Anyone on the internet can open a TLS connection to it.
- **The agent runs with `bypassPermissions`** — it can run commands on your Mac.
- **What protects it:**
  - A **shared‑secret token** that the device must send as the very first bytes; without it, the Mac drops the connection before reading anything else.
  - **TLS** encrypts the link (terminated at the Tailscale edge).
  - The **soft confirmation gate** — state‑changing actions are proposed and require a spoken "yes".
- **What this is *not*:** the token is a single static secret sent in cleartext *inside* the TLS tunnel (fine on the wire, but it's symmetric and shared). There's no per‑request auth, rate limiting, or rotation. Anyone who obtains the token can drive the agent. This is a **personal‑device threat model** — acceptable for one owner with one secret, not for anything multi‑user or high‑value.
- **To shut remote access off entirely:** `tailscale funnel --tls-terminated-tcp=443 off`. The LAN path keeps working.
- **Rotate the secret** by changing `~/.cardputer/voice_token.txt` on the Mac and `TOKEN` in `term.py`, then restarting the service and reflashing the device.
