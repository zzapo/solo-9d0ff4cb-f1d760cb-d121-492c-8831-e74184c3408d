"""Golden model for the infrared PCM link.

Frames carry two 8-bit unsigned PCM samples, MSB first, followed by two
zero tail bits.  Each payload bit ``a`` is differentially precoded into a
code pair (a ^ b ^ c, a ^ c), where b/c are the two previous payload bits
(b nearest, c next nearest).  b and c are taken as 0 before every frame,
and every frame ends in 00, so the encoder starts and ends in state 00.

This module is used by the tests and by the web debugger.  It is a
bit-exact reference for rtl/pcm_rx.v.
"""

TAIL_BITS = 2
PAIRS_PER_FRAME = 18
BITS_PER_FRAME = 36
INF = 240


def frame_bits(s0, s1):
    """18 payload bits of a frame: sample0 MSB-first, sample1 MSB-first, 00."""
    out = []
    for v in (s0, s1):
        out.extend((v >> (7 - i)) & 1 for i in range(8))
    out.extend([0] * TAIL_BITS)
    return out


def encode_frame(s0, s1):
    """Return the 18 transmitted code pairs [(p, q), ...] of a frame."""
    prev1 = 0  # b, a[t-1]
    prev2 = 0  # c, a[t-2]
    pairs = []
    for a in frame_bits(s0, s1):
        pairs.append((a ^ prev1 ^ prev2, a ^ prev2))
        prev2, prev1 = prev1, a
    return pairs


def frame_code(s0, s1):
    """36-bit integer code word, bit 35 is transmitted first."""
    code = 0
    for p, q in encode_frame(s0, s1):
        code = (code << 2) | (p << 1) | q
    return code


def code_bits(code, n=BITS_PER_FRAME):
    """MSB-first list of the serial bits of a code word."""
    return [(code >> (n - 1 - i)) & 1 for i in range(n)]


def apply_flips(code, positions):
    """Flip 1-based serial bit positions (within a 36-bit frame code)."""
    for pos in positions:
        if not 1 <= pos <= BITS_PER_FRAME:
            raise ValueError("bit position %r out of range 1..%d"
                             % (pos, BITS_PER_FRAME))
        code ^= 1 << (BITS_PER_FRAME - pos)
    return code


def metric(rp, rq, b, c, a):
    return (rp ^ a ^ b ^ c) + (rq ^ a ^ c)


def _legal_a(t, n):
    return (0,) if t >= n - TAIL_BITS else (0, 1)


def decode_frame(rpairs):
    """Decode 18 received pairs.

    Returns (distance, sample0, sample1, disputed, exists) where
    sampleX = (value, agreed) and exists[t] = [possible_a0, possible_a1]
    over all legal frames at minimum Hamming distance.
    """
    n = len(rpairs)
    assert n == PAIRS_PER_FRAME
    rp = [p for p, q in rpairs]
    rq = [q for p, q in rpairs]

    # Forward pass; fd[t][s] with s = {b, c} = {a[t-1], a[t-2]}.
    fd = [[INF] * 4 for _ in range(n + 1)]
    fd[0][0] = 0
    for t in range(n):
        for s in range(4):
            if fd[t][s] >= INF:
                continue
            b, c = s >> 1, s & 1
            for a in _legal_a(t, n):
                s2 = (a << 1) | b
                d = fd[t][s] + metric(rp[t], rq[t], b, c, a)
                if d < fd[t + 1][s2]:
                    fd[t + 1][s2] = d
    dist = fd[n][0]

    # Backward pass; bd[t][s] = best remaining cost from state s at bit t.
    bd = [[INF] * 4 for _ in range(n + 1)]
    bd[n][0] = 0
    for t in range(n - 1, -1, -1):
        for s in range(4):
            b, c = s >> 1, s & 1
            best = INF
            for a in _legal_a(t, n):
                s2 = (a << 1) | b
                d = metric(rp[t], rq[t], b, c, a) + bd[t + 1][s2]
                if d < best:
                    best = d
            bd[t][s] = best
    assert dist == bd[0][0], (dist, bd[0][0])

    exists = [[False, False] for _ in range(n)]
    for t in range(n):
        for s in range(4):
            if fd[t][s] >= INF:
                continue
            b, c = s >> 1, s & 1
            for a in _legal_a(t, n):
                s2 = (a << 1) | b
                d = fd[t][s] + metric(rp[t], rq[t], b, c, a) + bd[t + 1][s2]
                if d == dist:
                    exists[t][a] = True

    def sample(lo, hi):
        value = 0
        disputed = False
        for t in range(lo, hi + 1):
            value = (value << 1) | (1 if exists[t][1] and not exists[t][0] else 0)
            if exists[t][0] and exists[t][1]:
                disputed = True
        return value, not disputed

    return dist, sample(0, 7), sample(8, 15), exists


def brute_force(rpairs):
    """Exhaustive reference: all 65536 legal frames, minimum distance."""
    rx = 0
    for p, q in rpairs:
        rx = (rx << 2) | (p << 1) | q
    best = None
    frames = []
    for s0 in range(256):
        for s1 in range(256):
            d = bin(rx ^ frame_code(s0, s1)).count("1")
            if best is None or d < best:
                best = d
                frames = [(s0, s1)]
            elif d == best:
                frames.append((s0, s1))
    s0s = {f[0] for f in frames}
    s1s = {f[1] for f in frames}
    return best, s0s, s1s, frames


def patch_value(prev_pt, next_pt):
    """prev/next are (value, agreed) or None when missing."""
    if prev_pt is None or next_pt is None:
        return None
    (pv, pa), (nv, na) = prev_pt, next_pt
    if not pa or not na:
        return None
    return (pv + nv) >> 1


def decode_stream(frames, flips=None):
    """Full link decode of a frame list.

    frames: [(s0, s1), ...]
    flips:  {frame_index: [1-based positions]} or None
    Returns a list of dicts: index, frame, value, disputed, patched, source
    (source is 'rx' or '128').
    """
    flips = flips or {}
    points = []
    for k, (s0, s1) in enumerate(frames):
        code = apply_flips(frame_code(s0, s1), flips.get(k, []))
        bits = code_bits(code)
        rpairs = [(bits[2 * t], bits[2 * t + 1])
                  for t in range(PAIRS_PER_FRAME)]
        dist, (v0, ok0), (v1, ok1), _ = decode_frame(rpairs)
        points.append({"index": 2 * k, "frame": k, "dist": dist,
                       "value": v0, "disputed": not ok0})
        points.append({"index": 2 * k + 1, "frame": k, "dist": dist,
                       "value": v1, "disputed": not ok1})
    for j, pt in enumerate(points):
        if not pt["disputed"]:
            pt["played"] = pt["value"]
            pt["patched"] = False
            pt["source"] = "rx"
            continue
        prev_pt = points[j - 1] if j > 0 else None
        next_pt = points[j + 1] if j + 1 < len(points) else None
        patch = patch_value(
            None if prev_pt is None else (prev_pt["value"], not prev_pt["disputed"]),
            None if next_pt is None else (next_pt["value"], not next_pt["disputed"]),
        )
        if patch is None:
            pt["played"] = 128
            pt["source"] = "128"
        else:
            pt["played"] = patch
            pt["source"] = "mean"
        pt["patched"] = True
    return points


if __name__ == "__main__":
    example = [(40, 100), (101, 160)]
    for k, (s0, s1) in enumerate(example):
        code = frame_code(s0, s1)
        print("frame %d code bits: %s" % (k, "".join(map(str, code_bits(code)))))
    noisy = apply_flips(frame_code(40, 100), [17, 18, 20])
    noisy2 = frame_code(101, 160)
    code = (noisy << 36) | noisy2
    print("rx stream:", "".join(map(str, code_bits(code, 72))))
    out = decode_stream(example, {0: [17, 18, 20]})
    print("played:", [(p["index"], p["value"], p["played"], p["patched"],
                       p["source"]) for p in out])
    assert [p["played"] for p in out] == [40, 70, 101, 160]
    assert [p["patched"] for p in out] == [False, True, False, False]
    print("example OK")
