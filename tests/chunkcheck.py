import os, socket, struct, subprocess, time
TOKEN=open(os.path.expanduser("~/.cardputer/voice_token.txt")).read().strip().encode()
audio=subprocess.run(["bash","-c","say -o /tmp/u.aiff 'What is two plus two?'; ffmpeg -y -loglevel error -i /tmp/u.aiff -ar 16000 -ac 1 -f s16le -"],capture_output=True).stdout
def recvall(s):
    b=b""
    while True:
        d=s.recv(4096)
        if not d: break
        b+=d
    return b
# stream in 2048-byte chunks like the device does
s=socket.socket(); s.settimeout(60); s.connect(("127.0.0.1",2324))
t0=time.time(); s.sendall(TOKEN)
for i in range(0,len(audio),2048):
    ch=audio[i:i+2048]; s.sendall(struct.pack(">H",len(ch))+ch)
s.sendall(b"\x00\x00")          # end marker
raw=recvall(s); s.close(); dt=time.time()-t0
tl=int.from_bytes(raw[:4],"big"); parts=raw[4:4+tl].decode("utf-8","replace").split("\x1e")
print("[chunked %.1fs] heard=%r reply=%r audio=%dB" % (dt, parts[0], parts[1] if len(parts)>1 else "", len(raw)-4-tl))
