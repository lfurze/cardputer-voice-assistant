# IDEAS — maxing out the Cardputer

> A "what if it worked…?" document. No code here, no commitments — just the map of
> where this thing could go. Read it as a menu, not a plan.

## The premise

The Rabbit R1 failed for a specific reason worth naming, because *this* project is the
inverse of it. The R1 shipped a beautiful thin client wired to a "Large Action Model"
cloud that couldn't actually do the things the keynote promised. The hardware was fine;
the brain behind it was vapour. People held a lovely orange box that couldn't reliably
order a pizza.

We have the opposite problem — in a good way. Our brain is **Claude Code running on a
Mac that can genuinely act**: read and write files, run commands, drive the calendar,
search email, hit MCP servers, control the machine. The brain is real and already
shipping. What's thin is the *surface* — right now it's one gesture (hold OPT, talk) and
one screen (a scrolling chat). 

So the question this doc asks isn't "can the AI do anything useful?" — it provably can.
It's **"how much of that capability can we surface through a $40 pocket device?"** That
reframes every feature below into the same shape:

> **a backend capability on the mini  +  a thin way to trigger/see it on the device.**

The device stays dumb on purpose (128 KB of RAM enforces that discipline). Almost every
idea here is mostly a mini-side change with a small device-side surface. That's the whole
trick the R1 got backwards.

---

## Reality check first — what the hardware will and won't allow

Before the wishlist, the hard limits. Every idea below is graded against these.

| Constraint | Number | What it rules in / out |
|---|---|---|
| Free heap, no PSRAM | ~128 KB | No buffering audio/images on-device. Everything large must **stream**. Already the core design constraint. |
| Screen | 240×135 px ST7789, ~30×16 chars at the 8×16 font | Fine for text, status, simple menus, tiny sparklines. Not for photos or rich UI. |
| Input | TCA8418 QWERTY-ish matrix + OPT/FN modifiers | Plenty of keys for menus, shortcuts, a launcher. We currently use ~3. |
| Audio | ES8311 codec — mic **and** speaker | Full duplex in principle → barge-in, wake word, interpreter mode all physically possible. |
| Camera | **none** | No on-device vision. Any "look at this" feature must borrow a camera elsewhere (Mac webcam, phone, a Grove cam unit). |
| Extras (ADV) | IR TX, RTC, MicroSD slot, Grove port, battery, IMU | Each is a feature surface we currently use **zero** of. See "Hardware we're not touching yet". |
| Network | LAN + Tailscale Funnel (TLS) | Already global. Latency is the tax: ~4–5 s LAN, ~10 s warm funnel. |
| Power | small LiPo | Always-listening / wake word costs battery. Push-to-talk is cheap. |

The honest summary: **the device is a microphone, a speaker, a keyboard and a postage-stamp
screen with a TLS socket to a Mac that can do anything.** Design accordingly.

---

## Tier 0 — finish the loop we have

Polish before features. These make the *current* experience feel like a product instead
of a demo, and several unlock everything downstream.

- **Conversation memory across turns.** Right now each turn is fairly self-contained. The
  warm agent already persists — lean into it so "and the other one?" works. Mostly free;
  it's the SDK client we already keep hot.
- **Barge-in / interrupt.** Hold OPT while it's speaking → stop the TTS, start listening.
  The ES8311 is full-duplex and the SDK has `interrupt()`. High value, low cost, very
  "real assistant".
- **Latency budget on screen.** A tiny `4.8s` next to the reply. Makes regressions
  obvious and is weirdly satisfying. Trivial.
- **Confidence / "did I hear that right".** Show the transcript *before* acting on
  destructive things, not just after. Ties into the existing confirm gate.
- **Error states that speak.** Network down, funnel cold, token rejected — say it out
  loud in one line instead of `SYS err…`. We already learned this lesson once (the memory
  crash); generalise it.

---

## Tier 1 — menus and on-device UI

We have a whole keyboard and use almost none of it. A little structure turns "one magic
button" into "a device".

- **FN-menu / command palette.** Hold FN → a list overlays the chat: `Mode ▸`, `Network ▸`,
  `Voice ▸`, `Reboot`, `Battery`. Arrow keys + Enter. The screen is small but a 6-item
  list at 8×16 fits fine. This is the backbone for everything else here.
- **App launcher / modes.** The device is currently one app. Make it a shell that can
  launch *modes*: Assistant (default), Terminal (FN+T, exists), Translator, Recorder,
  Remote (IR), Notes. Each mode reuses the same socket and screen primitives.
- **Quick-prompts / macros.** Number keys 1–9 mapped to canned prompts you say a lot —
  "what's on my calendar today", "any important new email", "status of the papers
  tracker". Press a key instead of talking. Great for noisy rooms.
- **History scrollback.** PgUp/PgDn through the last N exchanges instead of only the live
  tail. Cheap, just a ring buffer of lines we already render.
- **Settings that persist.** Voice on/off, mode default, preferred network — written to a
  small file on flash (or the SD card) so a reboot doesn't reset you.

---

## Tier 2 — the Rabbit dream, done properly

The R1's keynote promises, mapped onto what Claude-on-a-Mac can *actually* deliver. This
is the heart of the "what if it worked" exercise.

| R1 promised… | …here it becomes | Feasible? |
|---|---|---|
| **Large Action Model** (do tasks across apps) | The agent already has tools + MCP (Gmail, Calendar, Todoist, Airtable, WordPress, Discord). "Add a task", "what's my week look like", "draft a reply to X" already work in principle. | ✅ This is the one the R1 *couldn't* do and we basically can. |
| **Teach mode** (record a workflow, replay it) | Define a named macro by voice: "remember this as 'morning brief': read calendar, summarise important email, list overdue tasks." Stored on the mini, recalled by name or a number key. | ✅ Mini-side; it's prompt+tool orchestration, not screen-scraping. |
| **Interpreter / translation** | Hold OPT, speak English → hear it back in French (and vice-versa). Full-duplex audio makes a two-way mode realistic. Whisper transcribes, Claude translates, Piper (multi-voice) speaks. | ✅ Genuinely strong fit. A flagship feature. |
| **Music control** | "Play X", "skip", "what is this" → AppleScript to Music/Spotify on the mini, or an MCP. Voice in, status on the tiny screen. | ✅ Easy; it's just another tool on the mini. |
| **Ride / food ordering** | Possible only where there's an API/MCP/web automation. Honestly the weakest R1 promise and the same for us — skip unless an MCP exists. | ⚠️ Skip / low priority. |
| **Vision ("look at this")** | No camera on the device. *But* the mini has a webcam, and "describe what the Mac sees" or "read this document on the desk" via the Mac camera is doable. True handheld vision needs a Grove camera unit. | ⚠️ Borrow the Mac's camera, or add hardware. |
| **Rabbit memory / notes** | "Note that…" → appended to a markdown file in `~/sync`. "What did I note about the mortgage?" → searched and read back. The mini already lives in the sync folder. | ✅ Trivial and very useful. |
| **Rabbithole terminal** | We already have it — FN+T tmux bridge. | ✅ Shipped. |
| **Always-listening / wake word** | "Hey Claude" instead of holding OPT. Doable with on-device VAD or a tiny wake-word model, but costs battery and adds false-trigger risk. | ⚠️ Possible; power-hungry. Push-to-talk may just be *better*. |

The takeaway: **the features the R1 fumbled (real actions, memory, translation) are exactly
the ones our architecture is good at.** The ones it also couldn't really do (ride-hailing,
on-device vision) are the ones we'd also struggle with. We're not chasing a broken dream —
we're picking up the half that was always achievable.

---

## Tier 3 — hardware we're not touching yet

The ADV has a pile of peripherals we use zero of. Each is a feature surface.

- **IR transmitter → universal remote.** "Turn off the TV", "volume up". The Cardputer can
  blast IR codes directly (no mini needed) — or store device codes on the mini and have
  voice select them. A genuinely great offline fallback feature.
- **MicroSD card → on-device recording + storage.** Stream the mic to SD as well as the
  socket = a voice recorder / dictaphone that works with *no network at all*, syncing
  transcripts when it's back on wifi. Also the natural home for settings, macros, IR codes,
  cached replies.
- **RTC → alarms, reminders, scheduled briefings.** "Wake me at 6", "remind me in 20
  minutes" — the mini schedules, but the device can also fire local alarms offline. Pairs
  with the existing `schedule`/cron tooling on the mini for "read me my morning brief at
  7am" without me asking.
- **IMU → gestures.** Shake to cancel, tilt to scroll history, flip-to-mute. Gimmicky but
  cheap and fun, and shake-to-interrupt is actually useful.
- **Battery gauge.** Show charge in the status bar; warn before it dies mid-sentence.
- **Grove port → sensors / camera.** The expansion path. A Grove camera unit is the only
  realistic route to *handheld* vision; a Grove environmental sensor turns it into a
  "what's the temperature in the next room" thing for an off-grid or remote setup.

---

## Tier 4 — ambient & proactive

The current device is reactive (you press, it answers). The mini is always on and already
runs scheduled agents. So the device can become a **glanceable endpoint for a proactive
assistant.**

- **Push to the device.** The mini decides something's worth saying — an important email
  arrived, a build finished, a calendar event in 10 minutes — and pushes a line to the
  screen (and optionally speaks it). The socket's already bidirectional.
- **Morning brief on a schedule.** Tie into the mini's cron/`schedule` tooling: at 7am the
  device chimes and reads calendar + email + tasks. The R1's "rabbit mode" but real.
- **Standing watches.** "Tell me if anything from a specific contact lands today." The mini
  watches; the device is how you hear about it.
- **Discord/bot bridge.** The mini already runs the always-on Discord Claude bot. The
  Cardputer could be a *physical* head for it — same brain, pocket interface.

---

## Tier 5 — wild / "because we can"

- **Two devices, one brain.** A second Cardputer = a walkie-talkie where the other end is
  Claude relaying between two people, or just a second room's endpoint.
- **Offline degraded mode.** No network → IR remote + SD recorder + RTC alarms still work.
  The device shouldn't be a brick without wifi.
- **Personality / voices per mode.** Alan for assistant, a different Piper voice for
  alarms, a French voice in interpreter mode. Cheap, surprisingly characterful.
- **"Magic" capture.** Hold OPT + a key to capture whatever's on the Mac screen *right now*
  and ask about it — the Mac-side answer to the R1's magic camera, using the Mac as the eye.
- **A real boot/brand screen.** Tiny detail, big "it's a product" energy.

---

## A rough order, if we ever build any of it

Sequenced by *value ÷ effort*, leaning on what the architecture already makes cheap:

1. **Tier 0 polish** — barge-in, conversation memory, spoken errors. Makes today feel real.
2. **FN command palette + modes** (Tier 1) — the scaffolding everything else hangs off.
3. **Notes + macros/teach-mode** (Tier 2) — huge utility, pure mini-side prompt work.
4. **Interpreter mode** (Tier 2) — the flagship "whoa" feature, and a great fit.
5. **IR remote + SD recorder** (Tier 3) — first real use of the hardware; offline value.
6. **Proactive push + morning brief** (Tier 4) — turns a gadget into a habit.
7. Everything in Tier 5 when bored.

---

## The one-line thesis

The Rabbit R1 was a thin client waiting for a brain that never arrived. **This is a thin
client already wired to a brain that works** — so every feature is just deciding how to
surface a capability the mini already has. The constraint isn't intelligence. It's 128 KB
of RAM, one small screen, and good taste about what's worth a button.
