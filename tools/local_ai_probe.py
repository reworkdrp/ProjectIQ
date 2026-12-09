"""Downloads the pinned local-AI engine and model, prints sizes + SHA256, starts llama-server and asks it a text and an
image question. Run on Windows and macOS build machines to pin ProjectIQ's local AI manifest."""
import base64, hashlib, io, json, os, platform, socket, subprocess, sys, tarfile, time, urllib.request, zipfile
TAG = sys.argv[1] if len(sys.argv) > 1 else "b13095"
work = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "aiprobe")
os.makedirs(work, exist_ok=True)
HF = "https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/main/"
if sys.platform == "win32":
    engine = f"llama-{TAG}-bin-win-vulkan-x64.zip"
elif sys.platform == "darwin":
    engine = f"llama-{TAG}-bin-macos-arm64.tar.gz"
else:
    engine = f"llama-{TAG}-bin-ubuntu-x64.tar.gz"
files = {engine: f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/{engine}",
         "Qwen3VL-4B-Instruct-Q4_K_M.gguf": HF + "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
         "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf": HF + "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"}
for name, url in files.items():
    dst = os.path.join(work, name)
    h = hashlib.sha256()
    t0 = time.time()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ProjectIQ"}), timeout=120) as r, \
            open(dst, "wb") as f:
        final = r.geturl()
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            h.update(b); f.write(b)
    print(f"FILE {name} size={os.path.getsize(dst)} sha256={h.hexdigest()} secs={time.time()-t0:.0f} url={url} final={final[:80]}", flush=True)
ed = os.path.join(work, "engine")
if engine.endswith(".zip"):
    zipfile.ZipFile(os.path.join(work, engine)).extractall(ed)
else:
    tarfile.open(os.path.join(work, engine)).extractall(ed)
srv = next(os.path.join(dp, f) for dp, _, fs in os.walk(ed) for f in fs if f in ("llama-server", "llama-server.exe"))
print("SERVER", os.path.relpath(srv, ed), flush=True)
if not srv.endswith(".exe"):
    os.chmod(srv, 0o755)
print(subprocess.run([srv, "--list-devices"], capture_output=True, text=True, timeout=120).stdout[-800:])
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
args = [srv, "-m", os.path.join(work, "Qwen3VL-4B-Instruct-Q4_K_M.gguf"), "--mmproj",
        os.path.join(work, "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"), "--host", "127.0.0.1", "--port", str(port),
        "-c", "8192", "--no-webui", "--api-key", "probe-key"]
log = open(os.path.join(work, "server.log"), "w")
p = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, cwd=os.path.dirname(srv))
t0 = time.time()
while time.time() - t0 < 300:
    try:
        if urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).status == 200:
            break
    except Exception:
        time.sleep(2)
print(f"READY after {time.time()-t0:.0f}s alive={p.poll() is None}", flush=True)
def ask(content, max_tokens=120):
    body = {"messages": [{"role": "system", "content": "You are ProjectIQ's assistant. Answer briefly."},
                         {"role": "user", "content": content}], "max_tokens": max_tokens, "temperature": 0.2}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer probe-key"})
    t = time.time()
    j = json.loads(urllib.request.urlopen(req, timeout=600).read())
    return j["choices"][0]["message"]["content"], time.time() - t, j.get("usage")
a, secs, use = ask("A Blender scene renders slowly with 4096 Cycles samples and no denoiser. Give two fixes.")
print(f"TEXT secs={secs:.1f} usage={use}\n{a}\n", flush=True)
# a red square on blue
from struct import pack
import zlib
w = hgt = 64
raw = b"".join(b"\x00" + b"".join((b"\xff\x20\x20" if 16 <= x < 48 and 16 <= y < 48 else b"\x20\x40\xc0") for x in range(w)) for y in range(hgt))
def chunk(t, d): return pack(">I", len(d)) + t + d + pack(">I", zlib.crc32(t + d) & 0xffffffff)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", w, hgt, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
a, secs, use = ask([{"type": "text", "text": "What shape and colours are in this image?"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}])
print(f"IMAGE secs={secs:.1f} usage={use}\n{a}\n", flush=True)
p.terminate()
log.close()
print("SERVERLOG", open(os.path.join(work, "server.log"), errors="replace").read()[-2500:])
