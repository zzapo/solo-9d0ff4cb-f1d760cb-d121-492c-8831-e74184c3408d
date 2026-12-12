#!/usr/bin/env python3
"""Stream-level checks that the RTL meets the timing contract.

- The first frame's first point is emitted within 36 beats of the frame's
  last pair.
- Points then leave one every 9 beats (a strict cadence).
- The stream never underruns (no X, no missing point) for legal traffic.
"""
import argparse
import os
import random
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import check_rtl  # noqa: E402
import pcm_model as model  # noqa: E402


def run_case(vvp, frames, flips, workdir):
    samples, fbeats = check_rtl.run_stim(vvp, frames, flips, workdir)
    return samples, fbeats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--seed", type=int, default=99)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    fails = 0
    with tempfile.TemporaryDirectory() as wd:
        vvp = check_rtl.build(wd)
        cases = [
            ("pairs", [(40, 100), (101, 160)], {0: [17, 18, 20]}),
            ("long", [(rng.randrange(256), rng.randrange(256))
                      for _ in range(12)],
             {k: [rng.randint(1, 36) for _ in range(2)] for k in range(12)}),
            ("heavy", [(rng.randrange(256), rng.randrange(256))
                       for _ in range(6)],
             {k: [rng.randint(1, 36) for _ in range(4)] for k in range(6)}),
        ]
        for name, frames, flips in cases:
            samples, fbeats = run_case(vvp, frames, flips, wd)
            want = model.decode_stream(frames, flips)
            got = [(v, d) for _, v, d in samples]
            exp = [(p["played"], 1 if p["patched"] else 0) for p in want]
            if got != exp:
                fails += 1
                print("FAIL %s values: got %r want %r" % (name, got, exp))
                continue
            # Cadence: every emitted beat differs by 9 from the previous,
            # and the first is at most 36 after the first frame end.
            beats = [b for b, _, _ in samples]
            gaps = {b - a for a, b in zip(beats, beats[1:])}
            lat = beats[0] - fbeats[0]
            if lat > 36:
                fails += 1
                print("FAIL %s latency %d > 36" % (name, lat))
                continue
            if gaps - {9}:
                fails += 1
                print("FAIL %s cadence %r" % (name, sorted(gaps)))
                continue
            print("ok   %-6s latency=%d cadence=9 points=%d"
                  % (name, lat, len(samples)))
    print("%d failure(s)" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
