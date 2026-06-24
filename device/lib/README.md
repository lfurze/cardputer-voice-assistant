# Vendored device libraries

These are **third‑party** MicroPython drivers, vendored here so the device firmware is reproducible. They are not part of this project's own code and retain their upstream licenses. Replace with upstream versions if you prefer.

| File | What it is | Source |
|---|---|---|
| `st7789py.py` | Pure‑Python ST7789 display driver | russhughes' `st7789py_mpy` (MIT) |
| `vga1_8x16.py` | 8×16 bitmap font for the driver | russhughes' font collection (MIT) |
| `keyboard.py` | Cardputer **ADV** keyboard logic (key maps, event converter) | M5 UIFlow / `TheRealHaoLiu/cardputer-adv-micropython` (`m5stack/libs`) |
| `tca8418.py` | TCA8418 I²C key‑matrix expander driver | same M5 ADV repo |
| `asciimap.py` | ADV key → ASCII mapping tables | same M5 ADV repo |
| `boot.py` | Stock MicroPython boot stub | generic |

Notes:
- `term.py` flat‑imports from `keyboard.py` and uses `tca8418.py` only indirectly — the working TCA8418 configuration is done manually in `term.py` because the vendor driver's register abstraction mis‑writes the config (see [../../docs/HARDWARE.md](../../docs/HARDWARE.md)).
- The display driver is used with a custom rotation table for the ADV's panel offsets.
