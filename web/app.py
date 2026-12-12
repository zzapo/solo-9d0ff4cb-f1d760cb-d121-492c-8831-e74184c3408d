"""Infrared PCM link debugger: a tiny HTTP service and single-page UI.

The page lets a technician enter each frame's two sample values, flip
individual code bits of the received word, and see, beat by beat, the
samples and patch flags the receiver emits.  The samples come from the
Verilog receiver (Icarus Verilog); if the simulator is missing the page
falls back to the bit-exact Python model and says so.
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import pcm_model as model  # noqa: E402
import verilog_sim  # noqa: E402

STATIC = os.path.join(HERE, "static")


def build_stimulus(frames, flips):
    """frames: [{'s0': int, 's1': int}], flips: {frame_index: [positions]}.

    Returns (beats, code_words, pairs).
    """
    beats = []
    codes = []
    pairs = []
    for k, fr in enumerate(frames):
        code = model.apply_flips(
            model.frame_code(int(fr["s0"]) & 0xFF, int(fr["s1"]) & 0xFF),
            [int(x) for x in flips.get(str(k), flips.get(k, []))])
        codes.append(code)
        bits = model.code_bits(code)
        fp = [(bits[2 * t], bits[2 * t + 1])
              for t in range(model.PAIRS_PER_FRAME)]
        pairs.append(fp)
        for t, (p, q) in enumerate(fp):
            beats.append((p, q, 1 if t == model.PAIRS_PER_FRAME - 1 else 0))
    return beats, codes, pairs


def decode(frames, flips):
    beats, codes, pairs = build_stimulus(frames, flips)
    sim = verilog_sim.run_bits(beats) if verilog_sim.available() else None
    source = "verilog"
    if sim is None:
        source = "model"
        sim_samples = [(k * 9, pt["played"],
                        1 if pt["patched"] else 0)
                       for k, pt in enumerate(
                           model.decode_stream(
                               [(int(f["s0"]) & 0xFF, int(f["s1"]) & 0xFF)
                                for f in frames],
                               {int(k): [int(x) for x in v]
                                for k, v in flips.items()}))]
        samples = sim_samples
        frame_beats = [18 * (k + 1) + 16 for k in range(len(frames))]
    else:
        samples, frame_beats, _ = sim

    # Per-frame decode details for the side panel.
    detail = []
    for k, fp in enumerate(pairs):
        dist, (v0, ok0), (v1, ok1), exists = model.decode_frame(fp)
        clean = model.frame_code(int(frames[k]["s0"]) & 0xFF,
                                 int(frames[k]["s1"]) & 0xFF)
        detail.append({
            "frame": k,
            "distance": dist,
            # 1-based transmitted positions whose received bit differs from
            # what was sent (the injected flips).
            "distance_bits": [t + 1 for t in range(36)
                              if ((codes[k] ^ clean) >> (35 - t)) & 1],
            "sample0": {"value": v0, "agreed": ok0},
            "sample1": {"value": v1, "agreed": ok1},
            "disputed_bits": [t + 1 for t in range(18)
                              if exists[t][0] and exists[t][1]],
        })

    points = model.decode_stream(
        [(int(f["s0"]) & 0xFF, int(f["s1"]) & 0xFF) for f in frames],
        {int(k): [int(x) for x in v] for k, v in flips.items()})
    played = [{"index": p["index"], "frame": p["frame"],
               "value": p["played"], "patched": p["patched"],
               "source": p["source"], "received": p["value"],
               "disputed": p["disputed"]} for p in points]

    latency = (samples[0][0] - frame_beats[0]) if samples and frame_beats else None
    return {
        "source": source,
        "code_words": ["".join(str(b) for b in model.code_bits(c))
                       for c in codes],
        "samples": [{"beat": b, "pcm": v, "patch": p}
                    for b, v, p in samples],
        "frames": frame_beats,
        "latency": latency,
        "detail": detail,
        "played": played,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "pcm-debug/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s\n" % (fmt % args))

    def _send(self, code, body, ctype):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj), "application/json")

    def do_GET(self):
        u = urlparse(self.path)
        name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        path = os.path.normpath(os.path.join(STATIC, name))
        if not path.startswith(STATIC) or not os.path.isfile(path):
            self._send(404, "not found", "text/plain")
            return
        ctype = {"html": "text/html", "js": "application/javascript",
                 "css": "text/css"}.get(path.rsplit(".", 1)[-1],
                                         "application/octet-stream")
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    def do_POST(self):
        if urlparse(self.path).path != "/api/decode":
            self._send(404, "not found", "text/plain")
            return
        n = int(self.headers.get("Content-Length", "0"))
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
            frames = req.get("frames", [])
            flips = req.get("flips", {})
            if not isinstance(frames, list) or not frames:
                raise ValueError("at least one frame is required")
            if len(frames) > 32:
                raise ValueError("at most 32 frames")
            for f in frames:
                for key in ("s0", "s1"):
                    v = int(f[key])
                    if not 0 <= v <= 255:
                        raise ValueError("%s must be 0..255" % key)
            self._json(200, decode(frames, flips))
        except Exception as exc:  # noqa: BLE001 - report to the page
            self._json(400, {"error": str(exc)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("listening on http://%s:%d (simulator: %s)"
          % (args.host, args.port,
             "iverilog" if verilog_sim.available() else "missing"))
    srv.serve_forever()


if __name__ == "__main__":
    main()
