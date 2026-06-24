# Cardputer ADV - menu-driven client for the mini voice service + tmux bridge.
# Home menu -> modes: Assistant (Claude), Translator, Notes (all push-to-talk),
# Terminal (tmux), Settings. One screen object is "current"; keyboard + render route to it.
import socket, time, framebuf, network, struct, math, ssl
from machine import Pin, SPI, I2C, I2S
import st7789py as st7789
import keyboard as kbd

STT_PORT = 2324                                    # mini voice service (LAN), also Funnel target
FUNNEL_HOST = "YOUR-MACHINE.tailNNNN.ts.net"   # Tailscale Funnel public name (TLS 443 -> mini:2324)
FUNNEL_PORT = 443
TOKEN = b"CHANGE_ME_SHARED_TOKEN"                         # shared secret; sent first or the mini drops us
MIN_BYTES = 4000

# Known wifi networks, tried in order (whichever is in range wins): home, then phone hotspot.
# NOTE: the iPhone hotspot needs "Maximize Compatibility" ON (forces 2.4GHz; ESP32 is 2.4GHz-only).
NETWORKS = (("YOUR_HOME_SSID", "YOUR_HOME_PASSWORD"), ("YOUR_HOTSPOT_SSID", "YOUR_HOTSPOT_PASSWORD"))

HOSTS = ("192.168.1.10", "192.168.1.11")   # mini (wired, wifi); tmux bridge on 0.0.0.0
PORT = 2323
COLS, ROWS = 30, 16
CW, CH = 8, 8
SWAP = True   # framebuf RGB565 -> panel byte order

# Home menu: (label, screen-key). Number keys 1..N jump straight in.
MENU_ITEMS = (("Assistant", "assistant"), ("Translator", "translator"),
              ("Notes", "note"), ("Terminal", "terminal"), ("Settings", "settings"))
# voice screen config: key -> (right-label, mode-byte, intro hint)
VOICE_CFG = {
    "assistant":  ("ASSIST", b"A", "hold OPT to talk. ` = menu"),
    "translator": ("TRANS",  b"T", "hold OPT: speak EN or FR. ` = menu"),
    "note":       ("NOTE",   b"N", "hold OPT to dictate a note. ` = menu"),
}

_cur = None      # current screen object
_vs = None       # current Voice screen (push-to-talk target), or None
_bridge = None   # tmux bridge socket, or None (away from home)

def rgb(r, g, b):
    v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return ((v >> 8) | (v << 8)) & 0xFFFF if SWAP else v

PAL = [rgb(0,0,0),rgb(180,0,0),rgb(0,180,0),rgb(180,150,0),rgb(0,0,200),rgb(180,0,180),
       rgb(0,180,180),rgb(190,190,190),rgb(90,90,90),rgb(255,90,90),rgb(90,255,90),
       rgb(255,255,90),rgb(110,110,255),rgb(255,90,255),rgb(90,255,255),rgb(255,255,255)]

# ---------- display ----------
ROT = ((0x00,135,240,52,40,False),(0x60,240,135,40,52,False),
       (0xC0,135,240,52,40,False),(0xA0,240,135,40,52,False))
spi = SPI(1, baudrate=40000000, sck=Pin(36), mosi=Pin(35))
bl = Pin(38, Pin.OUT); bl.value(1)
tft = st7789.ST7789(spi,135,240,reset=Pin(33,Pin.OUT),dc=Pin(34,Pin.OUT),
                    cs=Pin(37,Pin.OUT),backlight=bl,rotation=1,custom_rotations=ROT)
tft.fill(0)
_fbuf = bytearray(COLS*CW*CH*2)
_fb = framebuf.FrameBuffer(_fbuf, COLS*CW, CH, framebuf.RGB565)

def _draw_row(y, text, fg=7, bg=0):
    # draw one 8px-tall text row (8x8 builtin font) at character-row y, with fg/bg colors.
    _fb.fill_rect(0, 0, COLS*CW, CH, PAL[bg])
    for i in range(min(len(text), COLS)):
        o = ord(text[i])
        if 33 <= o < 127:
            _fb.text(text[i], i*CW, 0, PAL[fg])
    tft.blit_buffer(_fbuf, 0, y*CH, COLS*CW, CH)

def _pad(s):
    return (s + " " * COLS)[:COLS]

# ---------- chat view (shared by all voice screens) ----------
class Chat:
    TAGW = 4
    COL = {"YOU": 14, "CC": 10, "SYS": 8}   # cyan / green / grey
    def __init__(self):
        self.msgs = []          # (who, text)
        self.status = "READY"
        self.host = ""          # right side of status bar (mode label)
        self.dirty = True
    def add(self, who, text):
        text = (text or "").replace("\n", " ").strip()
        if not text:
            return
        self.msgs.append((who, text))
        if len(self.msgs) > 40:
            self.msgs = self.msgs[-40:]
        self.dirty = True
    def set_status(self, s):
        if s != self.status:
            self.status = s; self.dirty = True
    def _wrap(self):
        tw = COLS - self.TAGW
        lines = []
        for who, text in self.msgs:
            fg = self.COL.get(who, 7)
            tag = (who + "    ")[:self.TAGW]
            cur = ""; chunks = []
            for w in text.split(" "):
                while len(w) > tw:
                    chunks.append(w[:tw]); w = w[tw:]
                if not cur: cur = w
                elif len(cur) + 1 + len(w) <= tw: cur += " " + w
                else: chunks.append(cur); cur = w
            if cur: chunks.append(cur)
            for i, ch in enumerate(chunks):
                lines.append((fg, (tag if i == 0 else "    ") + ch))
        return lines
    def render(self):
        right = self.host
        bar = (self.status + " " * COLS)[:COLS - len(right)] + right
        _draw_row(0, bar, fg=11, bg=4)
        view = self._wrap()[-(ROWS-1):]
        for i in range(ROWS-1):
            if i < len(view):
                fg, txt = view[i]; _draw_row(i+1, txt, fg=fg)
            else:
                _draw_row(i+1, "", fg=7)
        self.dirty = False

# ---------- keyboard ----------
i2c = I2C(0, sda=Pin(8), scl=Pin(9), freq=400000)
def _kw(a,v): i2c.writeto_mem(0x34,a,bytes([v]))
def _kr(a): return i2c.readfrom_mem(0x34,a,1)[0]
_kw(0x1D,0x7F);_kw(0x1E,0xFF);_kw(0x1F,0x00);_kw(0x20,0x7F);_kw(0x21,0xFF);_kw(0x22,0x00)
_kw(0x01,0x01);_kw(0x02,0x03)
for _ in range(15):
    if _kr(0x03)&0x0F: _kr(0x04)
    else: break
_conv = kbd._KeyEventConverter(0)

def poll_events():
    evs = []
    while _kr(0x03) & 0x0F:
        ev = _kr(0x04); _conv.decode(ev)
        evs.append((_conv.row, _conv.col, _conv.state))
    return evs

# ---------- microphone / push-to-talk ----------
_ES8311_ADC = ((0x00,0x80),(0x01,0xBA),(0x02,0x18),(0x0D,0x01),
               (0x0E,0x02),(0x14,0x1A),(0x17,0xBF),(0x1C,0x6A))
_mic = None
_conn = None
_rec_on = False
_recbuf = bytearray(2048)

def _sendall(conn, data):
    mv = memoryview(data)
    while len(mv):
        n = conn.write(mv)
        if not n:
            break
        mv = mv[n:]

def _open_conn():
    # LAN first (fast at home), then Tailscale Funnel over TLS (works anywhere, behind CGNAT).
    for h in HOSTS:
        try:
            s = socket.socket(); s.settimeout(2); s.connect((h, STT_PORT))
            s.settimeout(60)
            return s
        except Exception:
            try: s.close()
            except Exception: pass
    try:
        ai = socket.getaddrinfo(FUNNEL_HOST, FUNNEL_PORT)[0][-1]
        s = socket.socket(); s.settimeout(60); s.connect(ai)
        return ssl.wrap_socket(s, server_hostname=FUNNEL_HOST)   # SNI -> Funnel routes by it
    except Exception:
        return None

# The ESP32 has ~128KB heap and no PSRAM, so we can't buffer seconds of audio. Instead we
# STREAM the mic over one connection while OPT is held, in length-framed chunks, and let the
# mini reassemble. Framing: TOKEN, MODE(1 byte), then [len(2,BE)][pcm]..., then [0,0]=end.
def _rec_start():
    global _mic, _conn, _rec_on
    try:
        for reg, val in _ES8311_ADC:
            i2c.writeto_mem(0x18, reg, bytes([val]))
        _mic = I2S(1, sck=Pin(41), ws=Pin(43), sd=Pin(46),
                   mode=I2S.RX, bits=16, format=I2S.MONO, rate=16000, ibuf=8192)
        _conn = _open_conn()             # mic keeps filling its 8K ibuf during connect/handshake
        if _conn is None:
            if _vs is not None: _vs.chat.add("SYS", "no link to mini")
            _rec_stop(); return
        _sendall(_conn, TOKEN)
        _sendall(_conn, _vs.mode if _vs is not None else b"A")   # mode byte: A/T/N
        _rec_on = True
    except Exception:
        _rec_stop()

def _rec_tick():
    if not _rec_on or _mic is None or _conn is None:
        return
    try:
        n = _mic.readinto(_recbuf)
        if n:                            # n==0 means no data; never send a 0-length chunk (=end)
            _sendall(_conn, struct.pack(">H", n))
            _sendall(_conn, memoryview(_recbuf)[:n])
    except Exception:
        pass

def _rec_stop():
    global _mic, _rec_on
    _rec_on = False
    if _mic is not None:
        try: _mic.deinit()
        except Exception: pass
        _mic = None

def _finish():
    # OPT released: send the end marker, then read + play the reply on the same connection.
    global _conn
    c = _conn; _conn = None
    if c is None:
        if _vs is not None: _vs.chat.set_status("READY")
        return
    try:
        _sendall(c, b"\x00\x00")         # end-of-audio
        if _vs is not None: _vs.chat.set_status("THINKING")
        _play_conn(c)                    # reads reply frame -> chat + audio, then closes c
    except Exception:
        try: c.close()
        except Exception: pass
        if _vs is not None:
            _vs.chat.add("SYS", "voice failed"); _vs.chat.set_status("READY")

# ---------- speaker playback (ES8311 DAC) ----------
_ES8311_DAC = ((0x00,0x80),(0x01,0xB5),(0x02,0x18),(0x0D,0x01),
               (0x12,0x00),(0x13,0x10),(0x32,0xBF),(0x37,0x08))

def _spk_open():
    if _mic is not None:                 # never RX and TX at once
        _rec_stop()
    for reg, val in _ES8311_DAC:
        i2c.writeto_mem(0x18, reg, bytes([val]))
    return I2S(1, sck=Pin(41), ws=Pin(43), sd=Pin(42),
               mode=I2S.TX, bits=16, format=I2S.MONO, rate=16000, ibuf=8192)

def _beep(freq=880, ms=120):
    try:
        tx = _spk_open()
        c = bytearray(320*2)
        for i in range(320):
            struct.pack_into('<h', c, i*2, int(7000*math.sin(2*math.pi*freq*i/16000)))
        t = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t) < ms:
            tx.write(c)
        tx.deinit()
    except Exception:
        pass

def _recvn(conn, n):
    buf = b""
    while len(buf) < n:
        d = conn.read(n - len(buf))          # .read works on both plain and TLS sockets
        if not d:
            break
        buf += d
    return buf

def _play_conn(conn):
    tx = None
    try:
        # reply frame: 4-byte big-endian text length, then text, then PCM
        hdr = _recvn(conn, 4)
        if len(hdr) == 4:
            tlen = (hdr[0] << 24) | (hdr[1] << 16) | (hdr[2] << 8) | hdr[3]
            tdata = _recvn(conn, tlen) if tlen else b""
            try:
                parts = bytes(tdata).decode().split("\x1e")
            except Exception:
                parts = []
            if _vs is not None and parts:
                if len(parts) >= 2:
                    _vs.chat.add("YOU", parts[0]); _vs.chat.add("CC", parts[1])
                else:
                    _vs.chat.add("CC", parts[0])
        if _vs is not None:
            _vs.chat.set_status("SPEAK")
        tx = _spk_open()
        while True:
            d = conn.read(2048)
            if not d:
                break
            tx.write(d)
    except Exception:
        pass
    finally:
        if tx is not None:
            try: tx.deinit()
            except Exception: pass
        try: conn.close()
        except Exception: pass
        if _vs is not None:
            _vs.chat.set_status("READY")

# ---------- screens ----------
class Menu:
    def __init__(self):
        self.sel = 0; self.dirty = True; self.ip = ""; self.linked = False
    def render(self):
        if not self.dirty: return
        _draw_row(0, _pad(" CARDPUTER"), fg=11, bg=4)
        n = len(MENU_ITEMS)
        for i in range(n):
            line = " %d  %s" % (i+1, MENU_ITEMS[i][0])
            if i == self.sel:
                _draw_row(i+1, _pad(line), fg=0, bg=10)        # highlighted: black on green
            else:
                _draw_row(i+1, _pad(line), fg=7, bg=0)
        for y in range(n+1, ROWS-1):
            _draw_row(y, "", bg=0)
        _draw_row(ROWS-1, _pad(" 1-5 pick   ;/. move"), fg=8, bg=0)
        self.dirty = False
    def key(self, r, c):
        n = len(MENU_ITEMS)
        if (r, c) == (2, 11): self.sel = (self.sel-1) % n; self.dirty = True    # ; = up
        elif (r, c) == (3, 11): self.sel = (self.sel+1) % n; self.dirty = True  # . = down
        elif (r, c) == (2, 13): return MENU_ITEMS[self.sel][1]                  # enter
        elif r == 0 and 1 <= c <= n:                                           # number key
            self.sel = c-1; self.dirty = True; return MENU_ITEMS[c-1][1]
        return None

class Voice:
    def __init__(self, label, mode):
        self.chat = Chat(); self.mode = mode
        self.chat.host = label
    def intro(self, msg):
        self.chat.add("SYS", msg)
    def render(self):
        if self.chat.dirty: self.chat.render()
    def start_rec(self):
        _rec_start()
        self.chat.set_status("REC")
    def stop_rec(self):
        _rec_stop(); _beep(660, 90)      # ack: "got it, working"
        _finish()                        # send end marker, read+play reply (sets status)

class Settings:
    def __init__(self, ip, linked):
        self.lines = (("WIFI", ip or "?"),
                      ("LINK", "home (terminal)" if linked else "away (voice)"),
                      ("VOICE", "Alan en-GB"),
                      ("MODES", "Assist Trans Note"),
                      ("BUILD", "v2 menu"))
        self.dirty = True
    def render(self):
        if not self.dirty: return
        _draw_row(0, _pad(" SETTINGS"), fg=11, bg=4)
        y = 1
        for k, v in self.lines:
            _draw_row(y, _pad(" %-6s %s" % (k, v)), fg=7); y += 1
        while y < ROWS-1:
            _draw_row(y, "", bg=0); y += 1
        _draw_row(ROWS-1, _pad(" ` = menu"), fg=8, bg=0)
        self.dirty = False

# ---------- tmux terminal emulator (unchanged behaviour) ----------
class Term:
    def __init__(self):
        self.ch = [bytearray(b" "*COLS) for _ in range(ROWS)]
        self.fg = [bytearray([7]*COLS) for _ in range(ROWS)]
        self.bg = [bytearray([0]*COLS) for _ in range(ROWS)]
        self.dirty = bytearray([1]*ROWS)
        self.cx = self.cy = 0
        self.top = 0; self.bot = ROWS-1
        self.cfg = 7; self.cbg = 0; self.bold = 0; self.rev = 0
        self.show = 1
        self.st = 0; self.pb = ""        # parser state / param buffer
        self.scx = self.scy = 0

    def _scroll(self):
        for r in range(self.top, self.bot):
            self.ch[r][:] = self.ch[r+1]; self.fg[r][:] = self.fg[r+1]; self.bg[r][:] = self.bg[r+1]
            self.dirty[r] = 1
        self.ch[self.bot] = bytearray(b" "*COLS); self.fg[self.bot]=bytearray([self.cfg]*COLS)
        self.bg[self.bot]=bytearray([self.cbg]*COLS); self.dirty[self.bot]=1

    def _nl(self):
        if self.cy >= self.bot: self._scroll()
        else: self.cy += 1

    def _put(self, b):
        if self.cx >= COLS:
            self.cx = 0; self._nl()
        ef = self.cfg | 8 if (self.bold and self.cfg < 8) else self.cfg
        f, g = (self.cbg, ef) if self.rev else (ef, self.cbg)
        self.ch[self.cy][self.cx] = b; self.fg[self.cy][self.cx] = f; self.bg[self.cy][self.cx] = g
        self.dirty[self.cy] = 1; self.cx += 1

    def _erase_line(self, m):
        a, z = (self.cx, COLS) if m == 0 else (0, self.cx+1) if m == 1 else (0, COLS)
        for c in range(a, z):
            self.ch[self.cy][c] = 0x20; self.fg[self.cy][c]=self.cfg; self.bg[self.cy][c]=self.cbg
        self.dirty[self.cy] = 1

    def _erase_disp(self, m):
        if m == 0:
            self._erase_line(0)
            for r in range(self.cy+1, ROWS): self._clr_row(r)
        elif m == 1:
            self._erase_line(1)
            for r in range(0, self.cy): self._clr_row(r)
        else:
            for r in range(ROWS): self._clr_row(r)
            self.cx = self.cy = 0

    def _clr_row(self, r):
        self.ch[r]=bytearray(b" "*COLS); self.fg[r]=bytearray([self.cfg]*COLS)
        self.bg[r]=bytearray([self.cbg]*COLS); self.dirty[r]=1

    def _sgr(self, ps):
        i = 0
        if not ps: ps = [0]
        while i < len(ps):
            p = ps[i]
            if p == 0: self.cfg=7; self.cbg=0; self.bold=0; self.rev=0
            elif p == 1: self.bold=1
            elif p == 22: self.bold=0
            elif p == 7: self.rev=1
            elif p == 27: self.rev=0
            elif 30 <= p <= 37: self.cfg = p-30
            elif 90 <= p <= 97: self.cfg = p-90+8
            elif 40 <= p <= 47: self.cbg = p-40
            elif 100 <= p <= 107: self.cbg = p-100+8
            elif p == 39: self.cfg = 7
            elif p == 49: self.cbg = 0
            elif p in (38,48) and i+1 < len(ps):
                mode = ps[i+1]
                if mode == 5 and i+2 < len(ps):
                    col = self._x256(ps[i+2]); i += 2
                elif mode == 2 and i+4 < len(ps):
                    col = self._xrgb(ps[i+2],ps[i+3],ps[i+4]); i += 4
                else: col = 7
                if p == 38: self.cfg = col
                else: self.cbg = col
            i += 1

    def _x256(self, n):
        if n < 16: return n
        if n >= 232: return 7 if n >= 244 else 8
        n -= 16; r=n//36; g=(n//6)%6; b=n%6
        return self._xrgb(r*51,g*51,b*51)

    def _xrgb(self, r, g, b):
        idx = (1 if r>100 else 0)|(2 if g>100 else 0)|(4 if b>100 else 0)
        if max(r,g,b) > 180: idx |= 8
        return idx

    def feed(self, data):
        for b in data:
            s = self.st
            if s == 0:
                if b == 0x1b: self.st = 1
                elif b == 0x0a: self._nl()
                elif b == 0x0d: self.cx = 0
                elif b == 0x08: self.cx = max(0, self.cx-1)
                elif b == 0x09: self.cx = min(COLS-1, (self.cx//8+1)*8)
                elif b == 0x07: pass
                elif b >= 0x20: self._put(b)
            elif s == 1:  # ESC
                if b == 0x5b: self.st = 2; self.pb = ""       # [
                elif b == 0x5d: self.st = 3                    # ] OSC
                elif b in (0x28,0x29): self.st = 4             # charset, eat 1
                elif b == 0x4d:  # reverse linefeed
                    if self.cy <= self.top:
                        for r in range(self.bot, self.top, -1):
                            self.ch[r][:]=self.ch[r-1]; self.fg[r][:]=self.fg[r-1]; self.bg[r][:]=self.bg[r-1]; self.dirty[r]=1
                        self._clr_row(self.top)
                    else: self.cy -= 1
                    self.st = 0
                elif b == 0x37: self.scx,self.scy=self.cx,self.cy; self.st=0   # save
                elif b == 0x38: self.cx,self.cy=self.scx,self.scy; self.st=0   # restore
                else: self.st = 0
            elif s == 2:  # CSI
                if 0x30 <= b <= 0x3f: self.pb += chr(b)
                elif 0x20 <= b <= 0x2f: self.pb += chr(b)
                else:
                    self._csi(chr(b)); self.st = 0
            elif s == 3:  # OSC: until BEL or ESC\
                if b == 0x07: self.st = 0
                elif b == 0x1b: self.st = 5
            elif s == 4: self.st = 0
            elif s == 5:  # saw ESC inside OSC
                self.st = 0

    def _csi(self, fin):
        priv = self.pb.startswith("?")
        body = self.pb[1:] if priv else self.pb
        ps = []
        for part in body.split(";"):
            if part.isdigit(): ps.append(int(part))
            elif part == "": ps.append(0)
        p0 = ps[0] if ps else 0
        if priv:
            if fin in ("h","l"):
                on = fin == "h"
                if p0 == 25: self.show = 1 if on else 0
                elif p0 in (47,1047,1049): self._erase_disp(2)
            return
        if fin in ("H","f"):
            self.cy = min(ROWS-1, max(0,(ps[0]-1) if ps else 0))
            self.cx = min(COLS-1, max(0,(ps[1]-1) if len(ps)>1 else 0))
        elif fin == "A": self.cy = max(self.top, self.cy-(p0 or 1))
        elif fin == "B": self.cy = min(self.bot, self.cy+(p0 or 1))
        elif fin == "C": self.cx = min(COLS-1, self.cx+(p0 or 1))
        elif fin == "D": self.cx = max(0, self.cx-(p0 or 1))
        elif fin == "G": self.cx = min(COLS-1, max(0,(p0 or 1)-1))
        elif fin == "d": self.cy = min(ROWS-1, max(0,(p0 or 1)-1))
        elif fin == "J": self._erase_disp(p0)
        elif fin == "K": self._erase_line(p0)
        elif fin == "m": self._sgr(ps)
        elif fin == "r":
            self.top = (ps[0]-1) if ps else 0
            self.bot = (ps[1]-1) if len(ps)>1 else ROWS-1
            self.top=max(0,self.top); self.bot=min(ROWS-1,self.bot)
            self.cx=self.cy=0
        elif fin == "s": self.scx,self.scy=self.cx,self.cy
        elif fin == "u": self.cx,self.cy=self.scx,self.scy

def _blit_row(t, r):
    chs=t.ch[r]; fgs=t.fg[r]; bgs=t.bg[r]
    for c in range(COLS):
        x=c*CW; bcol=PAL[bgs[c]]
        if t.show and r==t.cy and c==t.cx:
            _fb.fill_rect(x,0,CW,CH,PAL[fgs[c]]); _fb.text(chr(chs[c]),x,0,bcol)
        else:
            _fb.fill_rect(x,0,CW,CH,bcol)
            ch=chs[c]
            if 33<=ch<127: _fb.text(chr(ch),x,0,PAL[fgs[c]])
    tft.blit_buffer(_fbuf, 0, r*CH, COLS*CW, CH)

class Terminal:
    def __init__(self):
        self.t = Term(); self.last = [(0,0)]
    def enter(self):
        for r in range(ROWS): self.t.dirty[r] = 1
        if _bridge is not None:
            try: _bridge.send(b"\x0c")     # Ctrl-L: ask the shell to redraw
            except Exception: pass
    def render(self):
        t = self.t; last = self.last
        cur = (t.cy, t.cx)
        if cur != last[0]:
            t.dirty[last[0][0]] = 1; t.dirty[t.cy] = 1; last[0] = cur
        for r in range(ROWS):
            if t.dirty[r]:
                t.dirty[r] = 0; _blit_row(t, r)
    def key(self, r, c, fn, sh, ct):
        out = b""
        if fn:
            m={(0,0):b'\x1b',(0,13):b'\x1b[3~',(2,11):b'\x1b[A',(3,10):b'\x1b[D',(3,11):b'\x1b[B',(3,12):b'\x1b[C'}
            if (r,c) in m: out = m[(r,c)]
        if not out:
            if (r,c)==(2,13): out=b'\r'
            elif (r,c)==(0,13): out=b'\x7f'
            elif (r,c)==(1,0): out=b'\t'
            else:
                try: kv=kbd._key_value_map[r][c]
                except: return
                ch=kv.second if sh else kv.first
                if isinstance(ch,int) and 32<=ch<127:
                    if ct and 97<=ch<=122: out=bytes([ch-96])
                    elif ct and 64<=ch<=95: out=bytes([ch-64])
                    else: out=bytes([ch])
        if out and _bridge is not None:
            try: _bridge.send(out)
            except Exception: pass

# ---------- networking ----------
def connect():
    for h in HOSTS:
        try:
            s=socket.socket(); s.settimeout(4); s.connect((h,PORT))
            s.settimeout(None); s.setblocking(False)
            s.send(b'\xff'+bytes([COLS,ROWS]))
            return s,h
        except Exception:
            try: s.close()
            except: pass
    return None,None

def wifi():
    w = network.WLAN(network.STA_IF); w.active(True)
    try: w.config(hostname="cardputer")
    except Exception: pass
    if w.isconnected():
        return w
    seen = []                                  # scan so we try in-range networks first
    try:
        for net in w.scan():
            try: seen.append(net[0].decode())
            except Exception: pass
    except Exception:
        pass
    order = [n for n in NETWORKS if n[0] in seen] + [n for n in NETWORKS if n[0] not in seen]
    for ssid, pw in order:
        try:
            w.connect(ssid, pw)
            for _ in range(24):                # ~12s per network
                if w.isconnected():
                    return w
                time.sleep(0.5)
        except Exception:
            pass
    return w

# ---------- app ----------
_KFN = False; _KSH = False; _KCT = False
_screens = {}

def _go(key):
    global _cur, _vs
    if key == "menu":
        _cur = _screens["menu"]; _cur.dirty = True; return
    if key == "terminal":
        if "terminal" not in _screens: _screens["terminal"] = Terminal()
        _cur = _screens["terminal"]; _cur.enter(); return
    if key == "settings":
        m = _screens["menu"]
        _screens["settings"] = Settings(m.ip, m.linked)
        _cur = _screens["settings"]; return
    # voice modes (cached so history persists)
    if key not in _screens:
        label, mode, hint = VOICE_CFG[key]
        v = Voice(label, mode); v.intro(hint); _screens[key] = v
    _cur = _screens[key]; _vs = _cur; _cur.chat.dirty = True

def run(max_tries=20):
    """Boot into the home menu. Returns False only if wifi never comes up, so main.py can fall
    back to the recoverable HTTP server."""
    global _cur, _bridge, _KFN, _KSH, _KCT
    _draw_row(0, _pad(" CARDPUTER  v2"), fg=11, bg=4)
    _draw_row(2, "  connecting wifi...", fg=7)
    w = wifi()
    if not w.isconnected():
        _draw_row(2, _pad("  NO WIFI"), fg=9); return False
    ip = w.ifconfig()[0]
    _bridge, _h = connect()                # tmux bridge (home only); None when away
    menu = Menu(); menu.ip = ip; menu.linked = _bridge is not None
    _screens["menu"] = menu
    _cur = menu; menu.dirty = True
    while True:
        try:
            for (r, c, pr) in poll_events():
                # modifiers
                if (r,c)==(2,0): _KFN=pr; continue
                if (r,c)==(2,1): _KSH=pr; continue
                if (r,c)==(3,0): _KCT=pr; continue
                if (r,c)==(3,1):                       # OPT = push-to-talk (voice screens only)
                    if isinstance(_cur, Voice):
                        if pr: _cur.start_rec()
                        else:  _cur.stop_rec()
                    continue
                if (r,c)==(3,2): continue              # alt - ignored
                # terminal gets nearly all keys; FN+T leaves to menu
                if isinstance(_cur, Terminal):
                    if pr and _KFN and (r,c)==(1,5):   # FN+T
                        _go("menu"); continue
                    if pr: _cur.key(r,c,_KFN,_KSH,_KCT)
                    continue
                # everything else: ` (backtick) returns to the menu
                if pr and (r,c)==(0,0) and not _KFN:
                    _go("menu"); continue
                # menu navigation / selection
                if isinstance(_cur, Menu) and pr:
                    act = _cur.key(r,c)
                    if act: _go(act)
                    continue
            _rec_tick()                                # stream mic while OPT held
            if isinstance(_cur, Terminal) and _bridge is not None:
                try:
                    data = _bridge.recv(1024)
                    if data:
                        _cur.t.feed(data)
                    elif data == b"":
                        try: _bridge.close()
                        except Exception: pass
                        _bridge = None
                except OSError:
                    pass
            _cur.render()
            time.sleep_ms(6)
        except Exception as e:
            try:
                if _vs is not None and isinstance(_cur, Voice):
                    _vs.chat.add("SYS", "err " + str(e)[:18]); _cur.render()
            except Exception:
                pass
            time.sleep_ms(200)

if __name__ == "__main__":
    run()
