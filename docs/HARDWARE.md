# Hardware

The device is an **M5Stack Cardputer ADV** — an ESP32‑S3 handheld with a QWERTY keyboard, a small colour LCD, a microphone and a speaker. The "ADV" revision differs from the original Cardputer in several ways (notably the keyboard controller and the audio codec), so drivers written for the original don't all work.

> Everything below was determined empirically by poking peripherals over the MicroPython REPL / `/exec` endpoint and reading back results. Pin numbers are GPIOs.

## Firmware

- **MicroPython v1.28.0**, generic `ESP32_GENERIC_S3` build, flashed at `0x0`.
- **Not** UIFlow2 (it reserves USB for its IDE protocol and blocks a programmable REPL) and **not** the factory PikaScript. The factory firmware is recoverable via M5Burner if ever wanted.
- The build includes `machine.I2S` and `ssl`/`mbedtls` (with SNI) — both essential here.
- Heap: **~128 KB free, no PSRAM available to MicroPython.** This is the single most important constraint in the whole project — it's why audio is streamed, not buffered.

### Entering download mode (to flash)
Hold **BtnGO**, tap **BtnRST**, release **BtnGO** (all three controls are on the top edge: BtnRST, on/off switch, BtnGO). Screen goes black = bootloader. Then `esptool --before no-reset` works. After flashing, tap **BtnRST** by hand — esptool's RTS reset doesn't reboot this chip.

## Display — ST7789 (SPI)

| Signal | GPIO |
|---|---|
| MOSI | 35 |
| SCLK | 36 |
| DC | 34 |
| CS | 37 |
| RST | 33 |
| Backlight | 38 (PWM) |

Panel is 135×240 native; used in landscape as **240×135**. Quirks: `offset_x=52, offset_y=40`, colour inversion **on**. Custom rotation table (for the `st7789py` pure‑python driver):

```
((0x00,135,240,52,40,False),(0x60,240,135,40,52,False),
 (0xC0,135,240,52,40,False),(0xA0,240,135,40,52,False))   # use rotation=1 → 240×135
```

The chat/terminal UI renders an 8×8 font into a one‑row RGB565 framebuffer and blits row‑by‑row (30 columns × 16 rows of text).

## Keyboard — TCA8418 (I²C)

The ADV uses a **TCA8418** I²C key‑matrix expander — *not* the original Cardputer's 74HC138 matrix.

- Address **`0x34`** on **I²C(0)**, SDA=**8**, SCL=**9** (+ an interrupt line).
- The vendor driver's bit‑register abstraction mis‑configures it. Write the registers manually:
  - `KP_GPIO`: `0x1D=0x7F`, `0x1E=0xFF`, `0x1F=0x00` (rows R0–6, cols C0–7)
  - `EVTMODE`: `0x20=0x7F`, `0x21=0xFF`, `0x22=0x00` — **push events to FIFO; this was the missing piece**
  - `CFG`: `0x01=0x01`
- The TCA8418 does **not** auto‑increment its register pointer — read config registers one byte at a time.
- Read events: count = `reg 0x03 & 0x0F`; pop = `reg 0x04` (bit7 = press, low 7 bits = `row*10 + col + 1`).
- Key positions used: **OPT** = (3,1) [push‑to‑talk], **Shift** = (2,1), **FN** = (2,0), **Ctrl** = (3,0). FN+arrows/ESC/DEL via combos; **FN+T** toggles chat/terminal.

## Audio — ES8311 codec (I²C + I²S)

One codec at I²C **`0x18`** (chip‑id regs `0xFD=0x83`, `0xFE=0x11`) handles both mic and speaker. They share the **I²S_NUM_1** peripheral — you can't capture and play at the same time.

| Signal | GPIO | Notes |
|---|---|---|
| BCK | 41 | bit clock (shared) |
| WS | 43 | word select (shared) |
| Mic data in | 46 | I²S RX |
| Speaker data out | 42 | I²S TX |

MCLK is derived from BCLK, so there's no separate MCLK pin.

**Microphone (ES8311 ADC)** — I²C init writes to `0x18`:
`(0x00,0x80)(0x01,0xBA)(0x02,0x18)(0x0D,0x01)(0x0E,0x02)(0x14,0x1A)(0x17,0xBF)(0x1C,0x6A)`
then `I2S(1, sck=Pin(41), ws=Pin(43), sd=Pin(46), mode=I2S.RX, bits=16, format=I2S.MONO, rate=16000, ibuf=8192)`.
Mic PGA gain is reg `0x14` (here `0x1A`). The 8 KB I²S input buffer keeps ~0.25 s of audio flowing while the network connection is being opened, so little speech is lost at the start of a turn.

**Speaker (ES8311 DAC)** — I²C init:
`(0x00,0x80)(0x01,0xB5)(0x02,0x18)(0x0D,0x01)(0x12,0x00)(0x13,0x10)(0x32,0xBF)(0x37,0x08)`
then `I2S(1, sck=Pin(41), ws=Pin(43), sd=Pin(42), mode=I2S.TX, bits=16, format=I2S.MONO, rate=16000, ibuf=8192)`.

## Other peripherals

- **IMU:** BMI270 at I²C `0x69` (id `0x24`). Present, not currently used.
- The I²C(0) scan shows `0x18` (codec), `0x34` (keyboard), `0x69` (IMU).

## Networking

- 2.4 GHz Wi‑Fi only (no 5 GHz). Relevant for phone hotspots — see [REMOTE-ACCESS.md](REMOTE-ACCESS.md).
- TLS client capability via `mbedtls` with SNI — confirmed by a live handshake test (`tests/tlscheck.py`).
