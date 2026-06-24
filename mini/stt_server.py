#!/usr/bin/env python3
# Cardputer voice assistant service.
#   in : 16kHz mono s16le PCM streamed on STT_PORT (mic from the Cardputer)
#   -> Whisper transcribe -> `claude -p` (acts on the Mac) -> short reply
#   -> `say` TTS -> 16kHz PCM streamed back to the Cardputer on REPLY_PORT.
import socket, threading, subprocess, os, tempfile, asyncio, datetime
import numpy as np
import mlx_whisper
from claude_agent_sdk import (
    ClaudeSDKClient, ClaudeAgentOptions, AssistantMessage, TextBlock,
)

STT_PORT = 2324
# Shared secret: the device must send this first or the connection is dropped. Required
# because Tailscale Funnel exposes STT_PORT to the public internet and the agent runs with
# bypassPermissions. Kept in ~/.cardputer/voice_token.txt (and hard-set here as a fallback).
def _load_token():
    try:
        with open(os.path.expanduser("~/.cardputer/voice_token.txt")) as f:
            return f.read().strip().encode()
    except Exception:
        return b"CHANGE_ME_SHARED_TOKEN"
TOKEN = _load_token()
MODEL = "mlx-community/whisper-large-v3-turbo"
CLAUDE = os.path.expanduser("~/.local/bin/claude")
WORKDIR = os.path.expanduser("~/.cardputer/agent")   # isolated: --continue must not collide with live ~/sync sessions
MIN_BYTES = 4000
SYS_PROMPT = (
    "You are a voice assistant on a handheld remote controlling this Mac, heard through a small speaker. "
    "SAFETY RULE: before doing anything that creates, edits, deletes, moves, renames, sends, installs, "
    "downloads, or runs something, do NOT do it yet - first state in one short sentence exactly what you "
    "intend to do and ask the user to say 'yes' to confirm. Only carry it out after the user confirms in "
    "their next message. If they say no or anything other than yes, do not do it. "
    "Read-only questions (time, what's here, reading a file) you may answer directly without confirming. "
    "FILE LOCATION: when creating or saving a file and the user did not give a path, save it in "
    "~/sync/projects/tools/cardputer (that is your save folder). NEVER write to the Desktop, "
    "Documents, or Downloads folders - they are blocked and will hang; if the user asks for the desktop, "
    "save to the cardputer folder instead and tell them that's where it went. "
    "Always reply in ONE short spoken sentence, under 30 words, plain speech: no markdown, lists, code, or URLs."
)
MODEL_NAME = "haiku"
VOICE_PATH = os.path.expanduser("~/.cardputer/voices/en_GB-alan-medium.onnx")

# ---- Translator mode ----
# A second warm Claude, prompted to be a pure translation engine: English <-> French (auto
# direction). It prefixes the 2-letter language code of its OUTPUT + a tab, so the mini can
# pick a language-appropriate macOS `say` voice for the spoken reply.
TRANSLATOR_PROMPT = (
    "You are a real-time translation engine. You receive one short spoken phrase. "
    "If it is in English, translate it into French. If it is in any other language, translate it into English. "
    "Reply with the 2-letter language code of your translation, then a TAB character, then the translation, "
    "and nothing else. For example 'where is the station' becomes 'fr\tOu est la gare', and "
    "'merci beaucoup' becomes 'en\tThank you very much'. No quotes, no notes, no explanation, no extra words."
)
# language code -> macOS `say` voice (translator output is spoken with these, not Piper)
VOICE_MAP = {"en": "Daniel", "fr": "Thomas", "es": "Monica", "de": "Anna", "it": "Alice"}

# ---- Notes mode ----
NOTES_FILE = os.path.expanduser("~/sync/projects/tools/cardputer/notes.md")

try:
    from piper import PiperVoice
    _voice = PiperVoice.load(VOICE_PATH)
    print("[stt] piper voice loaded (%s)" % os.path.basename(VOICE_PATH), flush=True)
except Exception as e:
    _voice = None
    print("[stt] piper unavailable, using say:", repr(e), flush=True)


def _resample_16k(arr, src):
    if src == 16000:
        return arr.astype(np.int16)
    n = int(len(arr) * 16000 / src)
    if n <= 0:
        return np.zeros(0, dtype=np.int16)
    xd = np.linspace(0, len(arr) - 1, n)
    return np.interp(xd, np.arange(len(arr)), arr.astype(np.float32)).astype(np.int16)


def transcribe(pcm, lang="en"):
    # lang=None -> Whisper auto-detects the language (used by translator mode, where the
    # speaker may be talking French); lang="en" forces English (assistant/notes, faster & safer).
    audio = np.frombuffer(bytes(pcm), dtype=np.int16).astype(np.float32) / 32768.0
    r = mlx_whisper.transcribe(audio, path_or_hf_repo=MODEL, language=lang)
    return (r.get("text") or "").strip()


# ---- persistent warm Claude agent (Claude Agent SDK) ----
# One claude process + one conversation, kept alive: the ~6-10s CLI cold start is paid
# once at startup instead of on every turn, and the single conversation keeps context so
# a follow-up "yes" confirms the prior proposal (replaces the old `--continue`).
# Uses subscription auth via the bundled CLI (no API key), same billing as `claude -p`.
class WarmClaude:
    def __init__(self, system_prompt, label="claude", model=MODEL_NAME,
                 permission_mode="bypassPermissions"):
        self._label = label
        self._opts = ClaudeAgentOptions(
            system_prompt=system_prompt,           # preset dict (assistant) or plain str (translator)
            permission_mode=permission_mode,       # = old --dangerously-skip-permissions
            model=model,
            cwd=WORKDIR,
            cli_path=CLAUDE,                        # explicit, so launchd's minimal PATH still finds it
        )
        self._loop = asyncio.new_event_loop()
        self._client = None
        self._lock = threading.Lock()              # serialize turns through the one client
        self._ready = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._connect())
            print("[stt] warm %s connected" % self._label, flush=True)
        except Exception as e:
            print("[stt] warm %s connect failed: %r" % (self._label, e), flush=True)
        self._ready.set()
        self._loop.run_forever()

    async def _connect(self):
        self._client = ClaudeSDKClient(options=self._opts)
        await self._client.connect()

    async def _turn(self, prompt):
        await self._client.query(prompt)
        last = ""
        async for msg in self._client.receive_response():
            if isinstance(msg, AssistantMessage):
                parts = [b.text.strip() for b in msg.content
                         if isinstance(b, TextBlock) and b.text.strip()]
                if parts:
                    last = " ".join(parts)            # last assistant message = final spoken reply
        return last

    async def _reconnect(self):
        try:
            if self._client is not None:
                await self._client.disconnect()
        except Exception:
            pass
        await self._connect()

    def ask(self, prompt, timeout=45):
        self._ready.wait(timeout=30)
        with self._lock:
            if self._client is None:
                try:
                    asyncio.run_coroutine_threadsafe(self._reconnect(), self._loop).result(timeout=40)
                except Exception as e:
                    print("[stt] warm claude not ready:", repr(e), flush=True)
                    return "Sorry, the assistant is not ready yet."
            fut = asyncio.run_coroutine_threadsafe(self._turn(prompt), self._loop)
            try:
                return (fut.result(timeout=timeout) or "").strip() or "Sorry, I got no response."
            except Exception as e:
                print("[stt] warm claude turn error, reconnecting:", repr(e), flush=True)
                try:
                    asyncio.run_coroutine_threadsafe(self._reconnect(), self._loop).result(timeout=40)
                except Exception as e2:
                    print("[stt] reconnect failed:", repr(e2), flush=True)
                return "That took too long or went wrong, so I stopped."


_agent = None
_translator = None

def ask_claude(text):
    if _agent is None:
        return "The assistant is still starting up."
    return _agent.ask(text)


def translate(text):
    # returns (lang_code, translated_text). lang_code is the language of the OUTPUT.
    if _translator is None:
        return "en", "The translator is still starting up."
    raw = (_translator.ask(text, timeout=30) or "").strip()
    lang, out = "en", raw
    if "\t" in raw:
        a, b = raw.split("\t", 1)
        a = a.strip().lower()
        if len(a) == 2 and a.isalpha():
            lang, out = a, b.strip()
    return lang, out.strip()


def note(text):
    # append a timestamped voice note to a markdown file in the sync folder
    try:
        os.makedirs(os.path.dirname(NOTES_FILE), exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        with open(NOTES_FILE, "a") as f:
            f.write("- [%s] %s\n" % (ts, text))
        return "Noted."
    except Exception as e:
        print("[stt] note error:", repr(e), flush=True)
        return "Sorry, I couldn't save that note."


def tts_pcm(text, voice=None):
    text = text[:600].strip()
    if not text:
        return b""
    if voice is not None:                         # translator: force a language-specific say voice
        return _say_pcm(text, voice)
    if _voice is not None:
        try:
            parts = []; sr = 22050
            for ch in _voice.synthesize(text):
                parts.append(ch.audio_int16_array); sr = ch.sample_rate
            if parts:
                return _resample_16k(np.concatenate(parts), sr).tobytes()
        except Exception as e:
            print("[stt] piper error, falling back to say:", repr(e), flush=True)
    return _say_pcm(text)


def _say_pcm(text, voice=None):
    # macOS `say` -> 16kHz mono s16le PCM. Used as the Piper fallback and (with an explicit
    # voice) for translator output in French/Spanish/etc.
    aiff = tempfile.mktemp(suffix=".aiff")
    cmd = ["say", "-o", aiff]
    if voice:
        cmd += ["-v", voice]
    cmd.append(text)
    try:
        subprocess.run(cmd, check=False, timeout=60)
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", aiff,
             "-ar", "16000", "-ac", "1", "-f", "s16le", "-"],
            capture_output=True, timeout=60)
        return r.stdout
    except Exception as e:
        print("[stt] tts error:", repr(e), flush=True)
        return b""
    finally:
        try: os.remove(aiff)
        except OSError: pass


def _recvn(conn, n):
    buf = bytearray()
    while len(buf) < n:
        d = conn.recv(min(65536, n - len(buf)))
        if not d:
            break
        buf += d
    return bytes(buf)

def write_reply(conn, pcm, heard="", reply=""):
    # Reply frame on the SAME connection: 4-byte big-endian text length, text, then raw PCM.
    # text = heard + 0x1e + reply  (so the device shows both sides of the turn)
    blob = ((heard or "") + "\x1e" + (reply or "")).encode("utf-8")
    try:
        conn.sendall(len(blob).to_bytes(4, "big") + blob + (pcm or b""))
        print("[stt] sent %d text + %d audio bytes" % (len(blob), len(pcm or b"")), flush=True)
    except Exception as e:
        print("[stt] reply write failed:", repr(e), flush=True)


def handle(conn, addr):
    # Wire protocol (one connection, LAN or Tailscale-Funnel/TLS). The device streams audio
    # in length-framed chunks (it can't buffer seconds of audio in its ~128KB heap); the mini
    # reassembles here:
    #   device -> mini : TOKEN | MODE(1) | [CHUNKLEN(2,BE)|pcm]... | 0x0000(end) | (16k mono s16le)
    #   mini  -> device: TXTLEN(4) | "heard\x1ereply" | reply audio   (then close)
    # MODE: 'A'=assistant (Claude acts), 'T'=translator, 'N'=note. Defaults to 'A'.
    conn.settimeout(60)
    try:
        if _recvn(conn, len(TOKEN)) != TOKEN:
            print("[stt] bad/no token from %s, dropping" % (addr[0],), flush=True)
            return
        mode = (_recvn(conn, 1) or b"A")[:1]
        pcm = bytearray()
        while True:
            lb = _recvn(conn, 2)
            if len(lb) < 2:
                break
            clen = int.from_bytes(lb, "big")
            if clen == 0:                          # end-of-audio marker
                break
            chunk = _recvn(conn, clen)
            if len(chunk) < clen:
                break
            pcm += chunk
            if len(pcm) > 8_000_000:               # sanity cap (~4 min)
                break
        if len(pcm) < MIN_BYTES:
            print("[stt] too short (%d), ignoring" % len(pcm), flush=True)
            write_reply(conn, tts_pcm("I didn't catch that."), reply="I didn't catch that.")
            return
        text = transcribe(pcm, lang=(None if mode == b"T" else "en"))
        print("[stt] [%s] heard: %r" % (mode.decode("latin1"), text), flush=True)
        if not text:
            write_reply(conn, tts_pcm("I didn't catch that."), reply="I didn't catch that.")
            return
        if mode == b"T":
            lang, tr = translate(text)
            print("[stt] translate -> [%s] %r" % (lang, tr), flush=True)
            write_reply(conn, tts_pcm(tr, voice=VOICE_MAP.get(lang, "Daniel")), heard=text, reply=tr)
        elif mode == b"N":
            reply = note(text)
            print("[stt] note saved: %r" % text, flush=True)
            write_reply(conn, tts_pcm(reply), heard=text, reply=reply)
        else:
            reply = ask_claude(text)
            print("[stt] reply: %r" % reply, flush=True)
            write_reply(conn, tts_pcm(reply), heard=text, reply=reply)
    except Exception as e:
        print("[stt] handle error:", repr(e), flush=True)
    finally:
        try: conn.close()
        except Exception: pass


def main():
    global _agent, _translator
    # assistant: full claude_code preset + our safety/voice append, can act on the Mac
    _agent = WarmClaude({"type": "preset", "preset": "claude_code", "append": SYS_PROMPT},
                        label="assistant")
    # translator: plain prompt, no tools needed — just a fast translation engine
    _translator = WarmClaude(TRANSLATOR_PROMPT, label="translator")
    print("[stt] warm claude (assistant + translator) starting", flush=True)
    try:
        mlx_whisper.transcribe(np.zeros(16000, dtype=np.float32),
                               path_or_hf_repo=MODEL, language="en")
        print("[stt] whisper warm", flush=True)
    except Exception as e:
        print("[stt] warm error:", repr(e), flush=True)
    if _voice is not None:
        try:
            tts_pcm("ready"); print("[stt] piper warm", flush=True)
        except Exception as e:
            print("[stt] piper warm error:", repr(e), flush=True)
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", STT_PORT)); s.listen(4)
    print("[stt] voice assistant listening on %d (token-gated, reply on same conn)" % STT_PORT, flush=True)
    while True:
        c, a = s.accept()
        threading.Thread(target=handle, args=(c, a), daemon=True).start()


if __name__ == "__main__":
    main()
