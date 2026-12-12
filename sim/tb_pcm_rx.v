// tb_pcm_rx.v -- stimulus-driven testbench for pcm_rx.
//
// The stimulus file has one line per beat: a hex digit {p, q, last_pair}.
// Beat 0 is the first beat the DUT sees after reset.  The DUT is then run
// for COOLDOWN extra beats.  Every sample_valid beat prints
//     OUT <beat> <pcm> <patch>
// and every frame commit prints
//     FRAME <beat>
// with <beat> counted from beat 0.

`timescale 1ns / 1ps

module tb_pcm_rx;

    parameter integer COOLDOWN = 120;

    reg clk = 1'b0;
    reg rst = 1'b1;
    reg p_bit = 1'b0;
    reg q_bit = 1'b0;
    reg last_pair = 1'b0;

    wire [7:0] pcm;
    wire       patch;
    wire       sample_valid;
    wire       frame_valid;

    pcm_rx dut (
        .clk(clk), .rst(rst),
        .p_bit(p_bit), .q_bit(q_bit), .last_pair(last_pair),
        .pcm(pcm), .patch(patch),
        .sample_valid(sample_valid), .frame_valid(frame_valid)
    );

    always #5 clk = ~clk;

    reg [1023:0] STIM_FILE;
    reg [3:0]    stim [0:4095];
    integer      nstim, i, beat, fd, rc;

    // Sample the outputs in the cycle after each edge.
    task report;
        begin
            if (sample_valid) $display("OUT %0d %0d %0d", beat, pcm, patch);
            if (frame_valid)  $display("FRAME %0d", beat);
        end
    endtask

    initial begin
        if (!$value$plusargs("stim=%s", STIM_FILE)) begin
            $display("ERROR no stim file");
            $finish;
        end
        fd = $fopen(STIM_FILE, "r");
        if (fd == 0) begin
            $display("ERROR cannot open stim");
            $finish;
        end
        nstim = 0;
        while (nstim < 4096 && !$feof(fd)) begin
            rc = $fscanf(fd, "%h\n", stim[nstim]);
            if (rc == 1) nstim = nstim + 1;
        end
        $fclose(fd);

        repeat (3) @(posedge clk);
        @(negedge clk);
        rst       = 1'b0;
        p_bit     = stim[0][2];
        q_bit     = stim[0][1];
        last_pair = stim[0][0];

        beat = 0;
        for (i = 0; i < nstim; i = i + 1) begin
            @(posedge clk);
            #1;
            report;
            beat = beat + 1;
            @(negedge clk);
            if (i + 1 < nstim) begin
                p_bit     = stim[i + 1][2];
                q_bit     = stim[i + 1][1];
                last_pair = stim[i + 1][0];
            end else begin
                p_bit = 1'b0; q_bit = 1'b0; last_pair = 1'b0;
            end
        end
        for (i = 0; i < COOLDOWN; i = i + 1) begin
            @(posedge clk);
            #1;
            report;
            beat = beat + 1;
        end
        $display("DONE %0d", beat);
        $finish;
    end

endmodule
