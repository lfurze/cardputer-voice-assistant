# Full remote path with the NEW chunk-streamed protocol: TLS+SNI -> Funnel -> mini:2324.
import os, socket, ssl, struct, subprocess, time
TOKEN=open(os.path.expanduser("~/.cardputer/voice_token.txt")).read().strip().encode()
HOST="YOUR-MACHINE.tailNNNN.ts.net"; PORT=443
audio=subprocess.run(["bash","-c","say -o /tmp/u.aiff 'What time is it?'; ffmpeg -y -loglevel error -i /tmp/u.aiff -ar 16000 -ac 1 -f s16le -"],capture_output=True).stdout
ctx=ssl.create_default_context()
t0=time.time()
raw=socket.create_connection((HOST,PORT),timeout=60)
s=ctx.wrap_socket(raw,server_hostname=HOST)
s.sendall(TOKEN)
for i in range(0,len(audio),2048):
    ch=audio[i:i+2048]; s.sendall(struct.pack(">H",len(ch))+ch)
s.sendall(b"\x00\x00")
buf=b""
while True:
    d=s.recv(4096)
    if not d: break
    buf+=d
s.close(); dt=time.time()-t0
tl=int.from_bytes(buf[:4],"big"); parts=buf[4:4+tl].decode("utf-8","replace").split("\x1e")
print("[remote/chunked %.1fs] heard=%r reply=%r audio=%dB OK=%s"%(dt,parts[0],parts[1] if len(parts)>1 else "",len(buf)-4-tl,len(parts)>=2))
