# Probe: does this MicroPython firmware do TLS + SNI (required for Tailscale Funnel routing)?
import network, time, socket
w = network.WLAN(network.STA_IF); w.active(True)
if not w.isconnected():
    w.connect("YOUR_HOME_SSID", "YOUR_HOME_PASSWORD")
    for _ in range(40):
        if w.isconnected(): break
        time.sleep(0.5)
print("WIFI:", w.isconnected(), w.ifconfig()[0] if w.isconnected() else "-")

try:
    import ssl
    print("SSL attrs:", [a for a in dir(ssl) if not a.startswith("_")])
except Exception as e:
    print("NO ssl module:", e); raise SystemExit

# real TLS handshake to a public host, with SNI
try:
    addr = socket.getaddrinfo("example.com", 443)[0][-1]
    s = socket.socket(); s.settimeout(12); s.connect(addr)
    sni_ok = False
    try:
        ss = ssl.wrap_socket(s, server_hostname="example.com")
        sni_ok = True
        print("TLS+SNI: OK (wrap_socket accepts server_hostname)")
    except TypeError as e:
        print("TLS+SNI: NO server_hostname kwarg ->", e)
        ss = ssl.wrap_socket(s)
        print("TLS without SNI: OK")
    ss.write(b"GET / HTTP/1.0\r\nHost: example.com\r\n\r\n")
    print("HANDSHAKE+READ ok, first bytes:", ss.read(24))
    ss.close()
    print("RESULT: funnel-capable =", sni_ok)
except Exception as e:
    print("TLS test FAILED:", repr(e))
