"""A stand-in for voice_worker.py that speaks the same protocol without MLX. Flags (argv):
--noise        print a non-JSON line and a reply with another id before every real reply
--die-after N  exit (as a crash) when request number N arrives (1-based); the counter persists in --state FILE
--die          exit (as a crash) on the first request of every start
--hang-on OP   never answer OP
--fail OP      answer OP with ok:false (non-fatal);  --fatal OP  the same with fatal:true
--seconds S    the length reported and written (default 1.0)"""
import json
import struct
import sys
import time
import wave
from pathlib import Path

args = sys.argv[1:]


def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default


state = Path(opt("--state")) if opt("--state") else None
seconds = float(opt("--seconds", "1.0"))


def write_wav(path, secs):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(struct.pack("<h", 0) * int(secs * 24000))


for line in sys.stdin:
    req = json.loads(line)
    n = int(state.read_text()) + 1 if state and state.exists() else 1
    if state:
        state.write_text(str(n))
    if "--die" in args or (opt("--die-after") and n == int(opt("--die-after"))):
        print("worker crashed", file=sys.stderr, flush=True)
        sys.exit(3)
    op = req["op"]
    if op == opt("--hang-on"):
        time.sleep(3600)
    if "--noise" in args:
        print("Fetching 12 files: 100%", flush=True)
        print(json.dumps({"id": -1, "ok": True}), flush=True)
    if op == opt("--fail") or op == opt("--fatal"):
        out = {"id": req["id"], "ok": False, "error": f"{op} went wrong", "fatal": op == opt("--fatal")}
    elif op == "ping":
        out = {"id": req["id"], "ok": True, "versions": {}}
    elif op in ("design", "clone"):
        write_wav(req["out"], seconds)
        out = {"id": req["id"], "ok": True, "out": req["out"], "seconds": seconds, "seed": req.get("seed") or 42,
               "echo": {k: req.get(k) for k in ("instruct", "ref_audio", "ref_text", "language")}}
    else:
        out = {"id": req["id"], "ok": True, "text": f"heard {Path(req['wav']).name}"}
    print(json.dumps(out), flush=True)
