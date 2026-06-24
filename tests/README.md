# Diagnostic scripts

The throwaway‑but‑useful scripts written while building this. They double as a test suite — each one isolates a layer so you can find where something breaks. They read the shared secret from `~/.cardputer/voice_token.txt`.

| Script | Runs on | What it checks |
|---|---|---|
| `chunkcheck.py` | Mac | Full voice round trip over the **LAN**, speaking the real chunk‑streamed protocol (synthesizes a question with `say`, streams it to `127.0.0.1:2324`, prints transcript + reply + audio size). The fastest way to confirm the Mac side works without the device. |
| `funneltest.py` | Mac | Same round trip but through the **public Tailscale Funnel** over TLS — exactly what the device does from a phone hotspot. Set the funnel host inside it. |
| `tlscheck.py` | **Device** (via `mpremote run`) | Confirms the MicroPython firmware can do **TLS + SNI** (does a real handshake to a public HTTPS host). This is the capability the funnel transport depends on. |
| `memcheck.py` | **Device** (via `mpremote run`) | Prints `gc.mem_free()` / `gc.mem_alloc()` — how the ~128 KB / no‑PSRAM heap limit was discovered (the reason audio is streamed, not buffered). |

Run the device ones with:

```bash
mpremote connect /dev/cu.usbmodemXXXX run tests/tlscheck.py
```

(`mpremote run` executes the file on the board and prints output without persisting it; it interrupts the running program, so reset afterwards.)

> These were the actual instruments used to validate each phase — e.g. `tlscheck.py` is what proved Funnel was even possible, and `memcheck.py` is what turned "err memory allocation" from a mystery into a one‑line root cause.
