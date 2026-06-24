# Boot: connect wifi -> terminal -> tmux 'cardputer' on the mini.
# If the bridge is unreachable, fall back to an HTTP server so the device
# stays reachable for remote recovery (POST /exec, GET /reboot).
import time, gc

_ok = False
try:
    import term
    _ok = term.run()           # blocks forever while connected; False if unreachable
except Exception as e:
    _ok = False
    try: print("term error:", e)
    except Exception: pass

if not _ok:
    import socket, network
    try:
        import term as _t
        _t.tft.fill(0)
    except Exception:
        pass
    w = network.WLAN(network.STA_IF); w.active(True)
    try: w.config(hostname="cardputer")
    except Exception: pass
    if not w.isconnected():
        w.connect("YOUR_HOME_SSID", "YOUR_HOME_PASSWORD")
        for _ in range(60):
            if w.isconnected(): break
            time.sleep(0.5)
    G = {}
    def _runc(code):
        out = []
        def p(*a, sep=" ", end="\n"): out.append(sep.join(str(x) for x in a) + end)
        ns = dict(G); ns["print"] = p; ns.pop("result", None)
        try:
            try: ns["result"] = eval(code, ns)
            except SyntaxError: exec(code, ns)
        except Exception as e: out.append("ERR " + repr(e))
        for k, v in ns.items():
            if k not in ("print", "result"): G[k] = v
        r = "".join(out)
        if ns.get("result") is not None: r += repr(ns.get("result"))
        return r
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", 80)); srv.listen(2)
    while True:
        try:
            cl, _a = srv.accept(); cl.settimeout(5)
            req = cl.recv(2048)
            head, _, body = req.partition(b"\r\n\r\n")
            first = head.split(b"\r\n", 1)[0].decode()
            path = (first.split(" ") + ["/"])[1]
            n = 0
            for hh in head.split(b"\r\n"):
                if hh.lower().startswith(b"content-length:"): n = int(hh.split(b":", 1)[1])
            while len(body) < n:
                m = cl.recv(2048)
                if not m: break
                body += m
            if path.startswith("/reboot"):
                cl.send(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"); cl.close()
                import machine; machine.reset()
            elif path.startswith("/exec"):
                r = _runc(body.decode())
            else:
                r = "FALLBACK (terminal couldn't reach bridge)\nfree %d\nPOST /exec to run code; GET /reboot to retry\n" % gc.mem_free()
            b2 = r.encode()
            cl.send(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(b2) + b2)
        except Exception:
            pass
        finally:
            try: cl.close()
            except Exception: pass
