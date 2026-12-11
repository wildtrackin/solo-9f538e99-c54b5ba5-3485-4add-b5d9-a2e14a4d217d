//==============================================================================
// File        : dmx512_rx.v
// Module      : dmx512_rx
// Description : DMX512 (ANSI E1.11) receiver for a 4-channel dimming cabinet.
//
//   * Single clock domain, synchronous active-high reset.
//   * Fully synthesizable Verilog-2001; every state is a clocked register and
//     there are NO combinational always blocks, hence NO inferred latches.
//   * Line idle level is HIGH.
//   * Every DMX bit cell is BIT_CLKS clock cycles long (default 8).
//   * A continuous LOW level of BREAK_BITS bit cells (default 22 -> 176 clk)
//     qualifies as a BREAK.  This also covers the "bad stop bit followed by a
//     line that never returns high" failure: the receiver aborts the slot on
//     the bad stop and the global low-duration detector then qualifies the
//     stuck-low interval as a break.
//   * After a qualified break the line must stay HIGH for at least MAB_BITS
//     bit cells (default 1 -> 8 clk, the Mark After Break) before slot 0 is
//     armed.
//   * A slot is 1 start bit (low) + 8 data bits (LSB first) + 2 stop bits
//     (high).  Slot index 0 is the DMX start code (0x00 for a dimmer frame).
//   * The fixture owns the four channels starting at address A (1..509),
//     i.e. frame slot indices A, A+1, A+2, A+3 (slot 0 is the start code).
//   * The four outputs are loaded in the SAME clock edge only when:
//       - the start code of the frame is 0x00,
//       - no framing error (bad start/stop) or early break occurred before
//         slot A+3 was completed, and
//       - all four target slots have been decoded with valid stop bits.
//     On any failure the output registers keep their previous values and the
//     parser returns to waiting for the next qualified break.
//   * addr_a is sampled/latched when a new frame is armed (after MAB), so an
//     address change made inside a frame takes effect on the NEXT frame.
//
// The dbg_* ports are observation hooks used by the Verilator/C++ simulation
// harness and by the web integration bench; they are ordinary synthesizable
// registers/wires and may be left unconnected in a top-level integration.
//==============================================================================
module dmx512_rx #(
    parameter integer BIT_CLKS   = 8,    // clock cycles per DMX bit cell
    parameter integer BREAK_BITS = 22,   // consecutive low bit cells = break
    parameter integer MAB_BITS   = 1     // minimum high bit cells after break
) (
    input  wire        clk,            // single system clock
    input  wire        rst,            // synchronous active-high reset
    input  wire        dmx_in,         // DMX line input (idle high)
    input  wire [8:0]  addr_a,         // start address A, legal range 1..509

    output reg  [7:0]  ch1,            // channel A   value
    output reg  [7:0]  ch2,            // channel A+1 value
    output reg  [7:0]  ch3,            // channel A+2 value
    output reg  [7:0]  ch4,            // channel A+3 value
    output reg         update_pulse,   // 1-clk strobe: ch1..ch4 updated together

    //---- observation / debug interface (synthesizable) ----------------------
    output reg         dbg_break,       // 1-clk pulse when a break is qualified
    output reg         dbg_mab_ok,     // 1-clk pulse when MAB done / frame armed
    output reg         dbg_slot_done,  // 1-clk pulse when one slot decoded
    output reg         dbg_framing_err,// 1-clk pulse on bad start/stop bit
    output reg  [9:0]  dbg_slot_idx,    // index of the slot just completed/errored
    output wire [7:0]  dbg_slot_data,  // decoded slot byte
    output wire        dbg_slot_start_ok,
    output wire        dbg_slot_stop_ok,// both sampled stop bits were high
    output wire [9:0]  dbg_addr_lat,    // address latched for the current frame
    output wire [7:0]  dbg_start_code,  // start code decoded from slot 0
    output wire [2:0]  dbg_state,       // FSM state (see S_* localparams)
    output wire        dbg_frame_valid,// start code 0 and no error so far
    output wire [15:0] dbg_break_count,
    output wire [15:0] dbg_slot_count
);

    //--------------------------------------------------------------------------
    // Local timing constants
    //--------------------------------------------------------------------------
    localparam integer BREAK_CYCLES = BREAK_BITS * BIT_CLKS; // 176 by default
    localparam integer MAB_CYCLES   = MAB_BITS   * BIT_CLKS; //   8 by default
    localparam [2:0] S_IDLE        = 3'd0; // after reset: wait first break
    // state code 3'd1 retained as a gap (former S_BREAK, merged into S_MAB)
    localparam [2:0] S_MAB         = 3'd2; // measure MAB high + catch slot0 start edge
    localparam [2:0] S_ARM         = 3'd3; // armed, wait next slot start falling edge
    localparam [2:0] S_SLOT        = 3'd4; // decoding one 11-cell slot
    localparam [2:0] S_WAIT_BREAK  = 3'd5; // framing error: hold outputs, wait break

    localparam [2:0] SAMPLE_CNT = 3'd4; // sample at mid cell (bc == 4 of 0..7)

    //--------------------------------------------------------------------------
    // Input synchronizer (2 FF, initialised to idle-high)
    //--------------------------------------------------------------------------
    reg dmx_meta;
    reg dmx_sync;
    always @(posedge clk) begin
        if (rst) begin
            dmx_meta <= 1'b1;
            dmx_sync <= 1'b1;
        end else begin
            dmx_meta <= dmx_in;
            dmx_sync <= dmx_meta;
        end
    end
    wire line = dmx_sync;

    reg line_prev; // previous synchronized level, for falling-edge detect

    //--------------------------------------------------------------------------
    // Global continuous-low detector -> break qualification pulse.
    // Runs in every FSM state so an early break or a stuck-low bad stop is
    // always recognised.
    //--------------------------------------------------------------------------
    reg [31:0] low_cnt;
    reg        break_pulse;

    always @(posedge clk) begin
        if (rst) begin
            low_cnt      <= 32'd0;
            break_pulse  <= 1'b0;
        end else begin
            break_pulse <= 1'b0;
            if (line == 1'b1) begin
                low_cnt <= 32'd0;
            end else if (low_cnt >= BREAK_CYCLES) begin
                low_cnt <= low_cnt; // saturate
            end else begin
                low_cnt <= low_cnt + 32'd1;
                // Pulse in the cycle after the counter reaches BREAK_CYCLES.
                if (low_cnt == (BREAK_CYCLES - 32'd1))
                    break_pulse <= 1'b1;
            end
        end
    end

    //--------------------------------------------------------------------------
    // Main receiver FSM and datapath (single clocked always block)
    //--------------------------------------------------------------------------
    reg [2:0]  state;
    reg [2:0]  bc;            // bit-cell cycle counter 0..7
    reg [3:0]  phase;         // slot cell phase 0..10
    reg [9:0]  slot_idx;      // slot index inside current frame
    reg [9:0]  addr_lat;      // A latched at frame arm
    reg [31:0] mab_cnt;

    reg [7:0]  rx_data;       // assembled byte: rx_data[i] holds data bit i (LSB first)
    reg        slot_start_ok;
    reg        stop1_ok;
    reg        slot_stop_ok_r;
    reg        frame_valid;   // start code == 0 and no framing error
    reg [7:0]  frame_start_code;

    // Four captured channel bytes (index 0 -> channel A ... 3 -> A+3)
    reg [7:0]  ch_buf0, ch_buf1, ch_buf2, ch_buf3;

    reg [15:0] break_count;
    reg [15:0] slot_count;

    assign dbg_state          = state;
    assign dbg_slot_data      = rx_data;
    assign dbg_slot_start_ok  = slot_start_ok;
    assign dbg_slot_stop_ok   = slot_stop_ok_r;
    assign dbg_addr_lat       = addr_lat;
    assign dbg_start_code     = frame_start_code;
    assign dbg_frame_valid    = frame_valid;
    assign dbg_break_count    = break_count;
    assign dbg_slot_count     = slot_count;

    // At the phase-8 sample, line is D7 and rx_data[6:0] already holds D0..D6.
    wire [7:0] data_byte_w = {line, rx_data[6:0]};

    always @(posedge clk) begin
        // Default strobes (each is a one-cycle pulse unless re-asserted).
        dbg_break        <= 1'b0;
        dbg_mab_ok       <= 1'b0;
        dbg_slot_done    <= 1'b0;
        dbg_framing_err  <= 1'b0;
        update_pulse     <= 1'b0;

        if (rst) begin
            state            <= S_IDLE;
            line_prev        <= 1'b1;
            bc               <= 3'd0;
            phase            <= 4'd0;
            slot_idx         <= 10'd0;
            dbg_slot_idx     <= 10'd0;
            addr_lat         <= 10'd0;
            mab_cnt          <= 32'd0;
            rx_data          <= 8'd0;
            slot_start_ok    <= 1'b0;
            stop1_ok         <= 1'b0;
            slot_stop_ok_r   <= 1'b0;
            frame_valid      <= 1'b0;
            frame_start_code <= 8'd0;
            ch_buf0          <= 8'd0;
            ch_buf1          <= 8'd0;
            ch_buf2          <= 8'd0;
            ch_buf3          <= 8'd0;
            ch1              <= 8'd0;
            ch2              <= 8'd0;
            ch3              <= 8'd0;
            ch4              <= 8'd0;
            break_count      <= 16'd0;
            slot_count       <= 16'd0;
        end else begin
            line_prev <= line;

            // A qualified break has priority over every parser state.
            if (break_pulse) begin
                // Enter MAB measurement directly.  If the break already ended
                // (exactly-22-bit break + pipeline latency), seed the high
                // counter with the current high sample so a minimum 1-bit MAB
                // is still counted correctly.
                state           <= S_MAB;
                dbg_break       <= 1'b1;
                if (break_count != 16'hFFFF)
                    break_count <= break_count + 16'd1;
                bc              <= 3'd0;
                phase           <= 4'd0;
                slot_idx        <= 10'd0;
                mab_cnt         <= (line == 1'b1) ? 32'd1 : 32'd0;
                frame_valid     <= 1'b0;
                slot_start_ok   <= 1'b0;
                stop1_ok        <= 1'b0;
                slot_stop_ok_r  <= 1'b0;
                // NOTE: ch1..ch4 and ch_buf* are intentionally retained.
            end else begin
                case (state)
                    //------------------------------------------------------
                    S_IDLE: begin
                        // After reset wait for the first qualified break;
                        // idle-high and any short line activity are ignored.
                    end

                    //------------------------------------------------------
                    S_MAB: begin
                        // Count the continuous high run after the break
                        // (Mark After Break).  The minimum is MAB_CYCLES
                        // (= MAB_BITS*BIT_CLKS, default 8 = one bit).
                        if (line == 1'b0) begin
                            mab_cnt <= 32'd0;
                        end else begin
                            mab_cnt <= mab_cnt + 32'd1;
                            // Pulse once when the required high duration is
                            // reached; latch A for the upcoming frame here so
                            // the mab observation carries the frame address.
                            if (mab_cnt + 32'd1 == MAB_CYCLES) begin
                                dbg_mab_ok <= 1'b1;
                                addr_lat   <= {1'b0, addr_a};
                                slot_idx   <= 10'd0;
                                frame_valid<= 1'b0;
                            end
                        end

                        // Accept the high->low edge that starts slot 0 as soon
                        // as the MAB minimum has been observed.  Checking the
                        // counter at the falling edge (instead of entering a
                        // separate ARM state one cycle after the count reaches
                        // threshold) keeps an exactly-1-bit MAB aligned despite
                        // the 2-FF synchronizer / FSM pipeline latency.
                        if ((line == 1'b0) && (line_prev == 1'b1) &&
                            (mab_cnt >= MAB_CYCLES)) begin
                            state          <= S_SLOT;
                            bc             <= 3'd0;
                            phase          <= 4'd0;
                            slot_start_ok  <= 1'b0;
                            stop1_ok       <= 1'b0;
                            slot_stop_ok_r <= 1'b0;
                            rx_data        <= 8'd0;
                        end
                    end

                    //------------------------------------------------------
                    S_ARM: begin
                        // Wait for the high->low edge that starts slot 0 (or
                        // the next slot after a clean slot completion).
                        if ((line == 1'b0) && (line_prev == 1'b1)) begin
                            state         <= S_SLOT;
                            bc            <= 3'd0;
                            phase         <= 4'd0;
                            slot_start_ok <= 1'b0;
                            stop1_ok      <= 1'b0;
                            slot_stop_ok_r<= 1'b0;
                            rx_data       <= 8'd0;
                        end
                    end

                    //------------------------------------------------------
                    S_SLOT: begin
                        if (bc == SAMPLE_CNT) begin
                            // Mid-cell sample.
                            case (phase)
                                4'd0: begin
                                    // Start bit must be low.
                                    slot_start_ok <= (line == 1'b0);
                                end

                                4'd1, 4'd2, 4'd3, 4'd4,
                                4'd5, 4'd6, 4'd7, 4'd8: begin
                                    // Data arrives LSB first: phase 1 samples
                                    // D0 into bit 0 ... phase 8 samples D7
                                    // into bit 7.  The 3-bit index wraps
                                    // 8->0-1=7 for phase 8.  Clocked variable
                                    // bit write => one FF per bit, no latch.
                                    rx_data[phase[2:0] - 3'd1] <= line;
                                    if (phase == 4'd8) begin
                                        // Last data bit: data_byte_w is the
                                        // complete byte {D7..D0}.
                                        // Pre-capture the four fixture channels
                                        // once their data cell is sampled.
                                        if (slot_idx == addr_lat)
                                            ch_buf0 <= data_byte_w;
                                        else if (slot_idx == addr_lat + 10'd1)
                                            ch_buf1 <= data_byte_w;
                                        else if (slot_idx == addr_lat + 10'd2)
                                            ch_buf2 <= data_byte_w;
                                        else if (slot_idx == addr_lat + 10'd3)
                                            ch_buf3 <= data_byte_w;
                                    end
                                end

                                4'd9: begin
                                    // First stop bit must be high.
                                    stop1_ok <= (line == 1'b1);
                                end

                                4'd10: begin
                                    // Second stop bit: complete the slot.
                                    slot_stop_ok_r <= stop1_ok && (line == 1'b1);

                                    if (!(slot_start_ok) ||
                                        !(stop1_ok) ||
                                        (line == 1'b0)) begin
                                        // Framing error (bad start/stop):
                                        // abort the frame, hold outputs and
                                        // wait for the next qualified break.
                                        dbg_framing_err <= 1'b1;
                                        dbg_slot_idx    <= slot_idx;
                                        frame_valid     <= 1'b0;
                                        state           <= S_WAIT_BREAK;
                                    end else begin
                                        // ---- Good slot: bookkeeping ----
                                        dbg_slot_done  <= 1'b1;
                                        dbg_slot_idx   <= slot_idx;
                                        if (slot_count != 16'hFFFF)
                                            slot_count <= slot_count + 16'd1;

                                        if (slot_idx == 10'd0) begin
                                            // Slot 0 is the start code.  By the
                                            // stop-bit phase rx_data holds the
                                            // fully assembled LSB-first byte.
                                            frame_start_code <= rx_data;
                                            frame_valid      <= (rx_data == 8'h00);
                                        end

                                        // When the last fixture channel
                                        // (A+3) completes with valid stop bits
                                        // and the frame start code is 0, load
                                        // all four outputs on THIS same edge.
                                        if ((slot_idx == addr_lat + 10'd3) &&
                                            frame_valid) begin
                                            ch1          <= ch_buf0;
                                            ch2          <= ch_buf1;
                                            ch3          <= ch_buf2;
                                            ch4          <= ch_buf3;
                                            update_pulse <= 1'b1;
                                        end

                                        slot_idx <= slot_idx + 10'd1;
                                        state    <= S_ARM;
                                    end
                                end

                                default: begin
                                    // Unused phase values: return to arm.
                                    state <= S_ARM;
                                end
                            endcase

                            // Advance the slot cell phase (0 start -> 1..8
                            // data -> 9/10 stop).  Phase 10 leaves SLOT.
                            if (phase != 4'd10)
                                phase <= phase + 4'd1;
                        end

                        // Bit-cell free counter 0..7.
                        if (bc == 3'd7)
                            bc <= 3'd0;
                        else
                            bc <= bc + 3'd1;
                    end

                    //------------------------------------------------------
                    S_WAIT_BREAK: begin
                        // Ignore the remainder of the damaged frame.  Only a
                        // qualified break (handled by break_pulse above) can
                        // restart reception.
                    end

                    default: begin
                        state <= S_IDLE;
                    end
                endcase
            end
        end
    end

endmodule
