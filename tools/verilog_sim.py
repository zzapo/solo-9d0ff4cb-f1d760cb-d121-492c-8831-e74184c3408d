"""Thin wrapper around the Icarus Verilog simulator for the debug service.

If the simulator is not available the service falls back to the Python
reference model, so the page still works, but the RTL path is preferred.
"""
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RTL = os.path.join(ROOT, "rtl", "pcm_rx.v")
TB = os.path.join(ROOT, "sim", "tb_pcm_rx.v")

IVERILOG_B = os.environ.get("IVERILOG_B", "")
if not IVERILOG_B:
    _cand = "/tmp/iverilog-install/root/usr/lib/x86_64-linux-gnu/ivl"
    if os.path.isdir(_cand):
        IVERILOG_B = _cand
IVERILOG_BIN = os.environ.get("IVERILOG_BIN", "")


def _find(name):
    if IVERILOG_BIN:
        p = os.path.join(IVERILOG_BIN, name)
        if os.path.exists(p):
            return p
    p = shutil.which(name)
    if p:
        return p
    cand = "/tmp/iverilog-install/root/usr/bin/" + name
    if os.path.exists(cand):
        return cand
    return None


def available():
    return _find("iverilog") is not None and _find("vvp") is not None


_build_dir = None
_build_vvp = None


def _build():
    global _build_dir, _build_vvp
    if _build_vvp:
        return _build_vvp
    iverilog = _find("iverilog")
    if not iverilog:
        return None
    d = tempfile.mkdtemp(prefix="pcm_rx_")
    vvp = os.path.join(d, "tb.vvp")
    cmd = [iverilog]
    if IVERILOG_B:
        cmd += ["-B", IVERILOG_B]
    cmd += ["-g2012", "-o", vvp, "-s", "tb_pcm_rx", RTL, TB]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    _build_dir, _build_vvp = d, vvp
    return vvp


def run_bits(bits):
    """bits: [(p, q, last)] -> (samples, frame_beats, raw log).

    samples is [(beat, pcm, patch)].
    """
    vvp = _build()
    if vvp is None:
        return None
    vvp_bin = _find("vvp")
    with tempfile.NamedTemporaryFile("w", suffix=".hex", delete=False) as f:
        for p, q, last in bits:
            f.write("%x\n" % ((p << 2) | (q << 1) | last))
        stim = f.name
    try:
        out = subprocess.run([vvp_bin, vvp, "+stim=" + stim],
                             check=True, capture_output=True, text=True).stdout
    finally:
        os.unlink(stim)
    samples, frames = [], []
    for line in out.splitlines():
        w = line.split()
        if not w:
            continue
        if w[0] == "OUT":
            if "x" in (w[2], w[3]):
                continue
            samples.append((int(w[1]), int(w[2]), int(w[3])))
        elif w[0] == "FRAME":
            frames.append(int(w[1]))
    return samples, frames, out
