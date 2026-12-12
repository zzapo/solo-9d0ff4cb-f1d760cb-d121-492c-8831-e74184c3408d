# Receiver RTL

- `pcm_rx.v` — single-clock receiver: 4-state Viterbi over the pair
  trellis, minimum-Hamming-distance decode over the 65536 legal frames,
  per-bit ambiguity detection, playback queue with mean/128 patching.

The transmitter is not needed on the board; the testbench and web page
encode frames with `tools/pcm_model.py`, which is bit-exact with the RTL.
