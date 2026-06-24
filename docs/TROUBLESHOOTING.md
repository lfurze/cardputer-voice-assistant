# Troubleshooting

Failure modes we actually hit, with fixes. See [JOURNEY.md](JOURNEY.md) for the stories behind them.

## Device

**Screen says `err memory allocation`**
The device ran out of heap (it has ~128 KB, no PSRAM). This happens if the code tries to *buffer* the whole recording instead of streaming it. The shipped code streams the mic in length‑framed chunks for exactly this reason — if you've modified the recording path, make sure you're not accumulating the clip in RAM. Check free heap with `tests/memcheck.py` (`gc.mem_free()`).

**Screen says `no link to mini`**
`_open_conn()` couldn't reach the Mac on the LAN *or* the funnel. Check: is `stt_server` running (`launchctl list | grep cardputer`)? Are the `HOSTS` IPs correct? If away, is the funnel up (`tailscale funnel status`) and `FUNNEL_HOST` right?

**Screen says `voice failed`**
The connection opened but the turn errored (token rejected, or the link dropped mid‑reply). Verify `TOKEN` in `term.py` matches `~/.cardputer/voice_token.txt` on the Mac.

**Device won't join the iPhone hotspot**
The ESP32 is 2.4 GHz‑only; iPhone hotspots default to 5 GHz. Turn on **Settings → Personal Hotspot → Maximize Compatibility**, then tap BtnRST so the device rescans.

**Device boots to an HTTP server instead of the chat view**
`term.run()` only falls back to the recovery HTTP server when **Wi‑Fi fails entirely**. If it's there, no known network was in range — check `NETWORKS`. (When Wi‑Fi is up but the *LAN bridge* is just unreachable, that's normal "away mode" — voice still works via the funnel; only the FN+T terminal is unavailable.)

**No REPL over USB / can't flash**
If it's still on UIFlow, it reserves USB. Enter download mode (hold BtnGO, tap BtnRST, release BtnGO) and flash stock MicroPython. After flashing, tap BtnRST by hand — RTS reset doesn't reboot this chip.

**Keyboard does nothing after a driver change**
The TCA8418 needs its `EVTMODE` registers set to push events to the FIFO, and its register pointer doesn't auto‑increment. See [HARDWARE.md](HARDWARE.md#keyboard--tca8418-i²c).

## Mac side

**A turn hangs for a long time (then "that took too long")**
Most likely the agent tried to write to a **macOS TCC‑protected folder** (Desktop / Documents / Downloads). The background service can't get the privacy prompt, so the file write blocks. The shipped `SYS_PROMPT` tells the agent to save to `~/sync/projects/tools/cardputer` and never touch those folders. If you changed the prompt, restore that rule. (Alternative: grant Full Disk Access to the python that runs the service — broader, and not needed if you use the redirect.)

**The "yes" doesn't act on the proposal**
The confirm gate relies on the persistent agent keeping one conversation. If the agent reconnected between the proposal and the "yes" (e.g. after a timeout), the context is lost. Just say the whole request again.

**Replies sound hallucinated (e.g. wrong time)**
Haiku sometimes answers from "knowledge" instead of running a tool — it's probabilistic about reaching for tools. For things that need a real lookup, phrase it as an action ("run date and tell me the time").

**`stt.log` shows `bad/no token, dropping`**
Something connected without the right token. If it's your device, fix `TOKEN`/`voice_token.txt`. If it's not, that's the gate doing its job on the public funnel.

**Warm agent won't connect at boot (`warm claude connect failed`)**
The `claude` CLI isn't found or isn't logged in under the service's environment. `cli_path` is set explicitly in `WarmClaude` for launchd's minimal PATH — make sure it points at your `claude` binary, and that `claude login` has been run for that user.

**Agent suddenly billing per token**
An `ANTHROPIC_API_KEY` is set in the service's environment, overriding the subscription login. Unset it.

## Remote / Tailscale

**`Funnel is not enabled on your tailnet`**
Open the consent URL the command prints (`https://login.tailscale.com/f/funnel?node=...`) as the tailnet owner. One‑time.

**Funnel up but the device can't connect**
Funnel routes by SNI — the device must send `server_hostname=FUNNEL_HOST`. Confirm `FUNNEL_HOST` exactly matches the `tailscale funnel status` hostname. Also confirm the firmware actually does TLS+SNI with `tests/tlscheck.py`.

**First remote request is very slow (~30 s), then fast**
Normal — the Tailscale relay path warms up on first use after idle. Subsequent requests are ~10 s.

## Quick diagnostics

| Want to check | Run |
|---|---|
| Mac side works (LAN, full protocol) | `tests/chunkcheck.py` |
| Remote path works (public funnel, TLS) | `tests/funneltest.py` |
| Device firmware does TLS+SNI | `tests/tlscheck.py` (on the device via `mpremote run`) |
| Device free heap | `tests/memcheck.py` (on the device via `mpremote run`) |
| Service health | `tail -f ~/.cardputer/stt.log` |
| Funnel status | `tailscale funnel status` |
