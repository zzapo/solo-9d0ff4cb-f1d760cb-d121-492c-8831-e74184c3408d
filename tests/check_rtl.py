#!/usr/bin/env python3
"""Self-checking RTL vs golden-model comparison.

Runs the pcm_rx testbench on generated stimulus and compares every played
sample and the start-up latency against tools/pcm_model.py.

Usage: python3 tests/check_rtl.py [--trials N] [--seed S]
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pcm_model as model  # noqa: E402

IVERILOG_B = os.environ.get("IVERILOG_B", "")
BIN = os.environ.get("IVERILOG_BIN", "")
if not IVERILOG_B:
    _cand = "/tmp/iverilog-install/root/usr/lib/x86_64-linux-gnu/ivl"
    if os.path.isdir(_cand):
        IVERILOG_B = _cand
if not BIN:
    _cand = "/tmp/iverilog-install/root/usr/bin"
    if os.path.isdir(_cand):
        BIN = _cand
BIN = BIN or "/usr/bin"


def _tool(name):
    p = os.path.join(BIN, name)
    if os.path.exists(p):
        return p
    import shutil
    p = shutil.which(name)
    if not p:
        raise FileNotFoundError(name)
    return p


def build(workdir):
    vvp = os.path.join(workdir, "tb.vvp")
    subprocess.run(
        [_tool("iverilog")] + (["-B", IVERILOG_B] if IVERILOG_B else []) + ["-g2012",
         "-o", vvp, "-s", "tb_pcm_rx",
         os.path.join(ROOT, "rtl", "pcm_rx.v"),
         os.path.join(ROOT, "sim", "tb_pcm_rx.v")],
        check=True, capture_output=True, text=True)
    return vvp


def run_stim(vvp, frames, flips, workdir, cooldown=400):
    bits = []
    for k, (s0, s1) in enumerate(frames):
        code = model.apply_flips(model.frame_code(s0, s1), flips.get(k, []))
        bb = model.code_bits(code)
        for t in range(model.PAIRS_PER_FRAME):
            bits.append((bb[2 * t], bb[2 * t + 1],
                         1 if t == model.PAIRS_PER_FRAME - 1 else 0))
    stim = os.path.join(workdir, "stim.hex")
    with open(stim, "w") as f:
        for p, q, last in bits:
            f.write("%x\n" % ((p << 2) | (q << 1) | last))
    out = subprocess.run(
        [_tool("vvp"), vvp, "+stim=" + stim],
        check=True, capture_output=True, text=True).stdout
    samples, frames_beats = [], []
    for line in out.splitlines():
        w = line.split()
        if not w:
            continue
        if w[0] == "OUT":
            # An X here means the queue was read while empty: record it so
            # the comparison can report it as a mismatch.
            bad = "x" in (w[2].lower(), w[3].lower())
            samples.append((int(w[1]), -1 if bad else int(w[2]),
                            -1 if bad else int(w[3])))
        elif w[0] == "FRAME":
            frames_beats.append(int(w[1]))
    return samples, frames_beats


def expected(frames, flips):
    pts = model.decode_stream(frames, flips)
    return [(p["played"], 1 if p["patched"] else 0) for p in pts]


def check(vvp, frames, flips, workdir, latency=True):
    samples, fbeats = run_stim(vvp, frames, flips, workdir)
    got = [(v, d) for _, v, d in samples]
    want = expected(frames, flips)
    if len(got) != len(want):
        return False, "sample count %d != %d (%r vs %r)" % (
            len(got), len(want), got, want)
    for i, (g, w) in enumerate(zip(got, want)):
        if g != w:
            return False, "point %d: got %r want %r (all got %r)" % (
                i, g, w, got)
    if latency:
        # First frame complete at fbeats[0]; first point must be <= 36 beats.
        first = samples[0][0] - fbeats[0]
        if first > 36:
            return False, "first point %d beats after first frame end" % first
    return True, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--keep-going", action="store_true")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    fails = 0
    with tempfile.TemporaryDirectory() as wd:
        vvp = build(wd)
        cases = []
        # The documented example.
        cases.append(("example", [(40, 100), (101, 160)], {0: [17, 18, 20]}))
        # A long clean stream.
        cases.append(("clean", [(10, 20), (200, 30), (0, 255), (128, 127)],
                      {}))
        # Random corruption on random streams.
        for _ in range(args.trials):
            nf = rng.randint(2, 6)
            frames = [(rng.randrange(256), rng.randrange(256))
                      for _ in range(nf)]
            flips = {}
            for k in range(nf):
                for _ in range(rng.randint(0, 6)):
                    flips.setdefault(k, []).append(rng.randint(1, 36))
            cases.append(("random", frames, flips))
        # First point patched (no previous neighbour).
        cases.append(("first_patched", [(1, 2), (3, 4)], {0: [1, 2, 3]}))
        # Last point patched (no next neighbour).
        cases.append(("last_patched", [(1, 2), (3, 4)], {1: [30, 31, 32]}))
        # Two adjacent disputed points: the 128 fallback.
        cases.append(("adjacent", [(70, 70), (71, 71), (72, 72)],
                      {1: [1, 2, 3, 4, 5, 6, 7, 8]}))

        for name, frames, flips in cases:
            ok, msg = check(vvp, frames, flips, wd)
            if not ok:
                fails += 1
                print("FAIL %-12s frames=%r flips=%r: %s"
                      % (name, frames, flips, msg))
                if not args.keep_going:
                    break
            else:
                print("ok   %-12s frames=%r flips=%r" % (name, frames, flips))
    print("%d failure(s)" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
