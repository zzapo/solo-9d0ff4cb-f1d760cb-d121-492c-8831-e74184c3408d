// pcm_rx.v -- infrared PCM receiver with minimum-distance sample repair.
//
// Link format
// -----------
// A frame is 18 code pairs (36 serial bits).  Payload, MSB first per sample:
//     sample0[7:0], sample1[7:0], 2'b00
// Each payload bit a is precoded into the pair
//     (p, q) = (a ^ b ^ c, a ^ c)
// with b = a[t-1], c = a[t-2] (both 0 before a frame).  A legal frame is any
// 16-bit sample pair followed by the two zero tail bits; its 36-bit code
// word starts and ends in encoder state 00.  Both bits of a pair may be
// disturbed.
//
// Decode rule
// -----------
// Among all legal frames at minimum Hamming distance from the received
// word, a sample whose 8 bits take the same value in every such frame is
// played unchanged.  A sample with a bit that takes both values in different
// minimum-distance frames is disputed: it is replaced by floor((prev+next)/2)
// of its nearest neighbours in the played stream, across frame borders.  If
// either neighbour is missing or disputed, 128 is played instead.
//
// Implementation
// --------------
// Four-state Viterbi over the pair trellis (state {b, c}), one pair per beat,
// single clock.
//
// While a frame is received, the forward metrics are updated and the received
// pair plus all four forward metrics are stored per beat into one of two
// banks.  The bank alternates per frame, so the previous frame is decoded
// while the next one is received.
//
// The last pair of a frame arrives on beat 17; the frame's minimum distance
// fd[18][00] is final then, and the decoder is anchored: bd[18] is 0 at
// state 00 and "unreachable" elsewhere.  Because every legal frame ends in
// 00, that anchor alone forces the two tail bits to zero, so no extra tail
// logic is needed.  The backward pass resolves bit 17 on that same beat and
// bits 16..0 on the following 16 beats, so it ends two beats before the next
// frame's last pair.  On each beat it tests both bit values for existence on
// an optimal path:
//     exists(t,a) := min_s fd[t][s] + cost(t,s,a) + bd[t+1][next(s,a)]
//                    == dist
// A bit is disputed when both values are possible.  On the last beat both
// sample words are committed to the decoded-point FIFO and frame_valid
// pulses.
//
// Playback emits one point every 9 beats on a free-running grid, starting
// 10 beats after the first commit (27 beats after the first frame's last
// pair, inside the 36-beat start-up budget).  A frame commits every 18 beats,
// so when a disputed point leaves, its successor is already queued and the
// neighbour mean is available; at the end of the stream the missing
// neighbour makes the point play 128.
//
// Synthesis: single clock, synchronous active-high reset, all state is
// posedge-triggered, no combinational feedback, no latches.

`timescale 1ns / 1ps

module pcm_rx #(
    parameter [7:0] PATCH_DEFAULT = 8'd128
) (
    input  wire       clk,
    input  wire       rst,          // synchronous, active high
    input  wire       p_bit,        // disturbed code bit p of this beat
    input  wire       q_bit,        // disturbed code bit q of this beat
    input  wire       last_pair,    // high on the 18th pair of a frame
    output wire [7:0] pcm,          // played sample
    output wire       patch,        // high when this sample was patched
    output wire       sample_valid, // one-beat strobe for pcm/patch
    output wire       frame_valid   // one-beat strobe when a frame commits
);

    // "Unreachable" metric.  Real metrics never exceed 36, so 63 is above
    // any real metric; 63 + 2*18 still fits in eight bits.
    localparam [7:0] BIG = 8'd63;

    // ------------------------------------------------------- frame receive
    reg [4:0] fidx;                 // 0..17, beat in the frame in flight
    reg       rx_bank;              // bank of the frame in flight
    reg [7:0] fd0, fd1, fd2, fd3;   // forward metric of state {b, c}

    reg [7:0] f0m [0:63];           // per bank and beat: forward metrics
    reg [7:0] f1m [0:63];
    reg [7:0] f2m [0:63];
    reg [7:0] f3m [0:63];
    reg       pm  [0:63];           // per bank and beat: received pair
    reg       qm  [0:63];

    // ------------------------------------------------- backward / existence
    reg       bwd_run;              // backward pass in flight
    reg       bwd_bank;             // bank of the frame being decoded
    reg [4:0] bidx;                 // 16..0 while running
    reg [7:0] bd0, bd1, bd2, bd3;   // bd[t+1][s]
    reg [7:0] dist_cur;             // distance of the frame being decoded
    reg [17:0] ex0v, ex1v;          // exists(t,0), exists(t,1)

    // ----------------------------------------------------------- playback
    reg [7:0] fifo_v [0:7];
    reg       fifo_d [0:7];         // disputed flag
    reg [2:0] fifo_wr, fifo_rd;
    reg [3:0] fifo_cnt;
    reg [7:0] prev_v;               // previously played point
    reg       prev_d, prev_ok;
    reg       playing;
    reg [3:0] gap;                  // beats until the next playback slot

    reg [7:0] pcm_r;
    reg       patch_r;
    reg       sample_valid_r;
    reg       frame_valid_r;

    // -------------------------------------------------------- decode view
    // The last-pair beat resolves bit 17 straight from the live pair and the
    // forward metric registers, because the buffer word is written on that
    // edge.  All later beats read the stored bank.
    wire       dec_live = last_pair && !bwd_run;
    wire [5:0] ridx = {bwd_bank, bidx};
    wire       dp = dec_live ? p_bit : pm[ridx];
    wire       dq = dec_live ? q_bit : qm[ridx];
    wire [7:0] df0 = dec_live ? fd0 : f0m[ridx];
    wire [7:0] df1 = dec_live ? fd1 : f1m[ridx];
    wire [7:0] df2 = dec_live ? fd2 : f2m[ridx];
    wire [7:0] df3 = dec_live ? fd3 : f3m[ridx];

    wire bwd_start = last_pair && !bwd_run;
    wire bwd_last  = bwd_run && (bidx == 5'd0);
    wire commit    = bwd_last;
    wire [4:0] bidx_eff = bwd_start ? 5'd17 : bidx;

    // bd[t+1]: anchored at state 00 on the start beat.
    wire [7:0] x0 = bwd_start ? 8'd0  : bd0;
    wire [7:0] x1 = bwd_start ? BIG   : bd1;
    wire [7:0] x2 = bwd_start ? BIG   : bd2;
    wire [7:0] x3 = bwd_start ? BIG   : bd3;
    wire [7:0] dist_d = bwd_start ? nf0 : dist_cur;

    // --------------------------------------------------- pair step costs
    // cost = (p ^ a ^ b ^ c) + (q ^ a ^ c)
    wire [7:0] ca00 = {7'd0, p_bit}  + {7'd0, q_bit};   // a=0 b=0 c=0
    wire [7:0] ca01 = {7'd0, ~p_bit} + {7'd0, ~q_bit};  // a=0 b=0 c=1
    wire [7:0] ca10 = {7'd0, ~p_bit} + {7'd0, q_bit};   // a=0 b=1 c=0
    wire [7:0] ca11 = {7'd0, p_bit}  + {7'd0, ~q_bit};  // a=0 b=1 c=1
    wire [7:0] cb00 = {7'd0, ~p_bit} + {7'd0, ~q_bit};  // a=1 b=0 c=0
    wire [7:0] cb01 = {7'd0, p_bit}  + {7'd0, q_bit};   // a=1 b=0 c=1
    wire [7:0] cb10 = {7'd0, p_bit}  + {7'd0, ~q_bit};  // a=1 b=1 c=0
    wire [7:0] cb11 = {7'd0, ~p_bit} + {7'd0, q_bit};   // a=1 b=1 c=1

    wire [7:0] ra00 = {7'd0, dp}  + {7'd0, dq};
    wire [7:0] ra01 = {7'd0, ~dp} + {7'd0, ~dq};
    wire [7:0] ra10 = {7'd0, ~dp} + {7'd0, dq};
    wire [7:0] ra11 = {7'd0, dp}  + {7'd0, ~dq};
    wire [7:0] rb00 = {7'd0, ~dp} + {7'd0, ~dq};
    wire [7:0] rb01 = {7'd0, dp}  + {7'd0, dq};
    wire [7:0] rb10 = {7'd0, dp}  + {7'd0, ~dq};
    wire [7:0] rb11 = {7'd0, ~dp} + {7'd0, dq};

    // ---------------------------------------------------- forward recursion
    // State {b, c}: a = 0 -> {0, b}, a = 1 -> {1, b}.
    wire [7:0] fi0 = (fidx == 5'd0) ? 8'd0  : fd0;
    wire [7:0] fi1 = (fidx == 5'd0) ? BIG   : fd1;
    wire [7:0] fi2 = (fidx == 5'd0) ? BIG   : fd2;
    wire [7:0] fi3 = (fidx == 5'd0) ? BIG   : fd3;

    // Next state for bit a from state {b,c} is {a,b}.  So states {0,0} and
    // {0,1} (indices 0 and 1) are reached with a = 0, and states {1,0} and
    // {1,1} (indices 2 and 3) with a = 1.  The two zero tail bits forbid
    // a = 1, so indices 2 and 3 are unreachable on the tail beats.
    wire tail_f = (fidx >= 5'd16);   // bits 16, 17 are the zero tail
    wire [7:0] nf0 = (fi0 + ca00 < fi1 + ca01) ? fi0 + ca00 : fi1 + ca01;
    wire [7:0] nf1 = (fi2 + ca10 < fi3 + ca11) ? fi2 + ca10 : fi3 + ca11;
    wire [7:0] nf2 = tail_f ? BIG : ((fi0 + cb00 < fi1 + cb01) ? fi0 + cb00 : fi1 + cb01);
    wire [7:0] nf3 = tail_f ? BIG : ((fi2 + cb10 < fi3 + cb11) ? fi2 + cb10 : fi3 + cb11);

    // --------------------------------------------------- backward recursion
    // bd[t][s] = min over a of cost(t,s,a) + bd[t+1][{a,b}].
    // From {b,c}: a = 0 -> {0,b}, a = 1 -> {1,b}.  With a = 0 the successor
    // is {0,b}; with a = 1 it is {1,b}.  The tail beats forbid a = 1.
    wire tail_b = (bidx_eff >= 5'd16);

    wire [7:0] nb0 = (tail_b || ra00 + x0 < rb00 + x2) ? ra00 + x0 : rb00 + x2;
    wire [7:0] nb1 = (tail_b || ra01 + x0 < rb01 + x2) ? ra01 + x0 : rb01 + x2;
    wire [7:0] nb2 = (tail_b || ra10 + x1 < rb10 + x3) ? ra10 + x1 : rb10 + x3;
    wire [7:0] nb3 = (tail_b || ra11 + x1 < rb11 + x3) ? ra11 + x1 : rb11 + x3;

    // ----------------------------------------------------- bit existence
    wire [9:0] g00 = {2'b00, df0} + {2'b00, ra00} + {2'b00, x0};
    wire [9:0] g01 = {2'b00, df1} + {2'b00, ra01} + {2'b00, x0};
    wire [9:0] g02 = {2'b00, df2} + {2'b00, ra10} + {2'b00, x1};
    wire [9:0] g03 = {2'b00, df3} + {2'b00, ra11} + {2'b00, x1};
    wire [9:0] g10 = {2'b00, df0} + {2'b00, rb00} + {2'b00, x2};
    wire [9:0] g11 = {2'b00, df1} + {2'b00, rb01} + {2'b00, x2};
    wire [9:0] g12 = {2'b00, df2} + {2'b00, rb10} + {2'b00, x3};
    wire [9:0] g13 = {2'b00, df3} + {2'b00, rb11} + {2'b00, x3};

    wire [9:0] h01 = (g00 < g01) ? g00 : g01;
    wire [9:0] h23 = (g02 < g03) ? g02 : g03;
    wire [9:0] k01 = (g10 < g11) ? g10 : g11;
    wire [9:0] k23 = (g12 < g13) ? g12 : g13;
    wire [9:0] g1min = tail_b ? 10'h3FF : ((k01 < k23) ? k01 : k23);
    wire [9:0] g0min = (h01 < h23) ? h01 : h23;

    wire [9:0] dist_x = {2'b00, dist_d};
    wire b0_ok = (g0min == dist_x);
    wire b1_ok = (g1min == dist_x);

    // Existence vectors, position t = payload bit t.  Bit 17 is written by
    // the start beat, the rest one position per step.
    wire [17:0] ebit = 18'd1 << bidx_eff;
    wire [17:0] ex0c = bwd_start ? {b0_ok, 17'd0}
                                 : ((ex0v & ~ebit) | (b0_ok ? ebit : 18'd0));
    wire [17:0] ex1c = bwd_start ? {b1_ok, 17'd0}
                                 : ((ex1v & ~ebit) | (b1_ok ? ebit : 18'd0));

    // Sample words: payload bit 0 is the MSB of sample0.
    wire [7:0] v0_new = {~ex0c[0], ~ex0c[1], ~ex0c[2], ~ex0c[3],
                         ~ex0c[4], ~ex0c[5], ~ex0c[6], ~ex0c[7]};
    wire [7:0] v1_new = {~ex0c[8], ~ex0c[9], ~ex0c[10], ~ex0c[11],
                         ~ex0c[12], ~ex0c[13], ~ex0c[14], ~ex0c[15]};
    wire       d0_new = |(ex0c[7:0]  & ex1c[7:0]);
    wire       d1_new = |(ex0c[15:8] & ex1c[15:8]);

    // ------------------------------------------------------------ playback
    // The receiver commits two points per frame, 18 beats apart, so once the
    // first frame is committed the points leave on a free-running 9-beat
    // grid: point 2k at commit(k) + 10 and point 2k+1 at commit(k) + 19.
    // Commit(k+1) happens at commit(k) + 18, so by the time point 2k+1 is
    // played its successor (point 2k+2) is already in the queue.  That means
    // a disputed point always finds its successor, and a disputed point at
    // the very end of the stream finds an empty queue and takes 128.
    wire [2:0] wr_nxt = fifo_wr + 3'd1;   // explicitly 3 bits, wraps at 8
    wire [2:0] rd_nxt = fifo_rd + 3'd1;
    wire [7:0] cur_v = fifo_v[fifo_rd];
    wire       cur_d = fifo_d[fifo_rd];
    wire [7:0] nxt_v = fifo_v[rd_nxt];
    wire       nxt_d = fifo_d[rd_nxt];
    wire       nxt_ok = (fifo_cnt >= 4'd2);
    wire [8:0] mean = ({1'b0, prev_v} + {1'b0, nxt_v}) >> 1;
    // A disputed point uses the neighbour mean only when both neighbours
    // exist and agree; otherwise it falls back to 128.
    wire       mean_ok = prev_ok && !prev_d && nxt_ok && !nxt_d;

    wire play_tick = playing && (gap == 4'd0) && (fifo_cnt != 4'd0);
    wire [7:0] play_val = cur_d ? (mean_ok ? mean[7:0] : PATCH_DEFAULT)
                                : cur_v;

    always @(posedge clk) begin
        if (rst) begin
            fidx    <= 5'd0;
            rx_bank <= 1'b0;
            fd0 <= 8'd0; fd1 <= 8'd0; fd2 <= 8'd0; fd3 <= 8'd0;
            bwd_run <= 1'b0; bwd_bank <= 1'b0;
            bidx    <= 5'd0;
            bd0 <= 8'd0; bd1 <= 8'd0; bd2 <= 8'd0; bd3 <= 8'd0;
            dist_cur <= 8'd0;
            ex0v <= 18'd0;
            ex1v <= 18'd0;
            fifo_wr <= 3'd0;
            fifo_rd <= 3'd0;
            fifo_cnt <= 4'd0;
            prev_v <= 8'd0; prev_d <= 1'b0; prev_ok <= 1'b0;
            playing <= 1'b0;
            gap <= 4'd0;
            pcm_r <= 8'd0;
            patch_r <= 1'b0;
            sample_valid_r <= 1'b0;
            frame_valid_r <= 1'b0;
        end else begin
            sample_valid_r <= 1'b0;
            frame_valid_r <= 1'b0;

            // ----------------------------------------- receive and forward
            f0m[{rx_bank, fidx}] <= fi0;
            f1m[{rx_bank, fidx}] <= fi1;
            f2m[{rx_bank, fidx}] <= fi2;
            f3m[{rx_bank, fidx}] <= fi3;
            pm[{rx_bank, fidx}]  <= p_bit;
            qm[{rx_bank, fidx}]  <= q_bit;

            fd0 <= nf0; fd1 <= nf1; fd2 <= nf2; fd3 <= nf3;

            if (last_pair) begin
                rx_bank <= ~rx_bank;
                fidx    <= 5'd0;
            end else begin
                fidx <= fidx + 5'd1;
            end

            // -------------------------------- backward pass and existence
            if (bwd_start) begin
                bwd_run  <= 1'b1;
                bwd_bank <= rx_bank;       // bank of the frame just finished
                bidx     <= 5'd16;
                bd0 <= nb0; bd1 <= nb1; bd2 <= nb2; bd3 <= nb3;
                dist_cur <= nf0;
                ex0v <= ex0c;
                ex1v <= ex1c;
            end else if (bwd_run) begin
                bd0 <= nb0; bd1 <= nb1; bd2 <= nb2; bd3 <= nb3;
                ex0v <= ex0c;
                ex1v <= ex1c;
                if (bidx == 5'd0) begin
                    bwd_run <= 1'b0;
                end else begin
                    bidx <= bidx - 5'd1;
                end
            end

            // ------------------------------------------------ FIFO commit
            if (commit) begin
                fifo_v[fifo_wr] <= v0_new;
                fifo_d[fifo_wr] <= d0_new;
                fifo_v[wr_nxt]  <= v1_new;
                fifo_d[wr_nxt]  <= d1_new;
                fifo_wr  <= fifo_wr + 3'd2;
                frame_valid_r <= 1'b1;
            end

            // --------------------------------------------------- playback
            if (playing) begin
                if (gap == 4'd0) gap <= 4'd8;
                else gap <= gap - 4'd1;
            end
            if (play_tick) begin
                pcm_r   <= play_val;
                patch_r <= cur_d;
                sample_valid_r <= 1'b1;
                prev_v  <= cur_v;
                prev_d  <= cur_d;
                prev_ok <= 1'b1;
                fifo_rd <= fifo_rd + 3'd1;
            end

            // FIFO occupancy and start-up.
            if (commit && play_tick) begin
                fifo_cnt <= fifo_cnt + 4'd1;
            end else if (commit) begin
                fifo_cnt <= fifo_cnt + 4'd2;
                if (!playing) begin
                    playing <= 1'b1;
                    gap     <= 4'd9;   // point 0 at commit+10, point 1 at +19
                end
            end else if (play_tick) begin
                fifo_cnt <= fifo_cnt - 4'd1;
            end
        end
    end

    assign pcm = pcm_r;
    assign patch = patch_r;
    assign sample_valid = sample_valid_r;
    assign frame_valid = frame_valid_r;

endmodule
