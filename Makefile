IVERILOG ?= iverilog
VVP      ?= vvp

.PHONY: check sim lint synth clean

check:
	python3 tests/check_rtl.py --trials 40
	python3 tests/check_stream.py

sim:
	$(IVERILOG) -g2012 -o build/tb.vvp -s tb_pcm_rx rtl/pcm_rx.v sim/tb_pcm_rx.v

lint:
	python3 tests/check_rtl.py --trials 1

synth:
	yosys -p 'read_verilog rtl/pcm_rx.v; hierarchy -top pcm_rx; proc; opt; \
	          check -assert; select -assert-none t:$dlatch t:$latch; stat'

clean:
	rm -rf build
