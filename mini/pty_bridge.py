#!/usr/bin/env python3
# Cardputer pty bridge: TCP -> tmux session 'cardputer' on the mini.
# Protocol: client may send a 3-byte header first: 0xFF, cols, rows (to set the
# tty size). If the first byte isn't 0xFF it's treated as terminal input and a
# default size is used (so plain nc/telnet testing still works).
import os, pty, select, socket, struct, fcntl, termios, signal, threading

HOST = "0.0.0.0"
PORT = 2323
DEFAULT_COLS, DEFAULT_ROWS = 40, 16
SESSION = "cardputer"
SHELL = os.environ.get("SHELL", "/bin/zsh")


def set_winsize(fd, rows, cols):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def read_size_header(conn):
    """Peek for a 0xFF,cols,rows header. Returns (cols, rows, leftover_bytes)."""
    conn.settimeout(1.0)
    try:
        first = conn.recv(1)
    except socket.timeout:
        return DEFAULT_COLS, DEFAULT_ROWS, b""
    finally:
        conn.settimeout(None)
    if not first:
        return DEFAULT_COLS, DEFAULT_ROWS, b""
    if first == b"\xff":
        hdr = b""
        while len(hdr) < 2:
            chunk = conn.recv(2 - len(hdr))
            if not chunk:
                break
            hdr += chunk
        if len(hdr) == 2:
            return hdr[0] or DEFAULT_COLS, hdr[1] or DEFAULT_ROWS, b""
        return DEFAULT_COLS, DEFAULT_ROWS, b""
    return DEFAULT_COLS, DEFAULT_ROWS, first


def handle(conn):
    cols, rows, leftover = read_size_header(conn)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["TERM"] = "xterm-256color"
        os.environ["COLUMNS"] = str(cols)
        os.environ["LINES"] = str(rows)
        # attach existing session or create one; session persists on the mini
        conf = os.path.expanduser("~/.cardputer/tmux.conf")
        workdir = os.path.expanduser("~/sync")
        # -L: dedicated tmux server (isolated from the user's normal tmux)
        os.execvp("tmux", ["tmux", "-L", "cardputer", "-f", conf, "new-session",
                           "-A", "-s", SESSION, "-c", workdir])
        os._exit(1)
    set_winsize(fd, rows, cols)
    if leftover:
        os.write(fd, leftover)
    conn.setblocking(False)
    try:
        while True:
            r, _, _ = select.select([conn, fd], [], [], 30)
            if conn in r:
                try:
                    data = conn.recv(2048)
                except OSError:
                    break
                if not data:
                    break
                os.write(fd, data)
            if fd in r:
                try:
                    out = os.read(fd, 8192)
                except OSError:
                    break
                if not out:
                    break
                try:
                    conn.sendall(out)
                except OSError:
                    break
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        # detach (don't kill the tmux server/session - it must persist)
        try:
            os.kill(pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass


def _serve(conn, addr):
    print("client connected:", addr, flush=True)
    try:
        handle(conn)
    except Exception as e:
        print("handler error:", repr(e), flush=True)
    print("client done:", addr, flush=True)


def main():
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    s.listen(4)
    print("pty bridge listening on %s:%d -> tmux '%s'" % (HOST, PORT, SESSION), flush=True)
    while True:
        conn, addr = s.accept()
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        threading.Thread(target=_serve, args=(conn, addr), daemon=True).start()


if __name__ == "__main__":
    main()
