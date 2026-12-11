//==============================================================================
// tb_dmx512_iv.v — Icarus Verilog 独立测试台（与 Verilator harness 互为交叉验证）
//
// 向量文件每行一个时钟周期："<dmx_level 0|1> <addr_a 1..509>"
// 通过 plusarg 传入：
//   vvp tb.vvp +VEC=/path/vec.txt +RST=6
// 测试台在每个上升沿前驱动激励，沿后采样 RTL 调试端口并打印
//   EV|<cycle>|<kind>|...   与   SUM|...
// 由 scripts/run_iverilog_check.py 编译、运行并断言。
//==============================================================================
`timescale 1ns/1ps

module tb_dmx512_iv;
    reg         clk = 1'b0;
    reg         rst = 1'b0;
    reg         dmx_in = 1'b1;
    reg [8:0]   addr_a = 9'd1;

    wire [7:0]  ch1, ch2, ch3, ch4;
    wire        update_pulse;
    wire        dbg_break, dbg_mab_ok, dbg_slot_done, dbg_framing_err;
    wire [9:0]  dbg_slot_idx;
    wire [7:0]  dbg_slot_data;
    wire        dbg_slot_start_ok, dbg_slot_stop_ok;
    wire [9:0]  dbg_addr_lat;
    wire [7:0]  dbg_start_code;
    wire [2:0]  dbg_state;
    wire        dbg_frame_valid;
    wire [15:0] dbg_break_count, dbg_slot_count;

    dmx512_rx dut (
        .clk(clk), .rst(rst), .dmx_in(dmx_in), .addr_a(addr_a),
        .ch1(ch1), .ch2(ch2), .ch3(ch3), .ch4(ch4),
        .update_pulse(update_pulse),
        .dbg_break(dbg_break), .dbg_mab_ok(dbg_mab_ok),
        .dbg_slot_done(dbg_slot_done), .dbg_framing_err(dbg_framing_err),
        .dbg_slot_idx(dbg_slot_idx), .dbg_slot_data(dbg_slot_data),
        .dbg_slot_start_ok(dbg_slot_start_ok), .dbg_slot_stop_ok(dbg_slot_stop_ok),
        .dbg_addr_lat(dbg_addr_lat), .dbg_start_code(dbg_start_code),
        .dbg_state(dbg_state), .dbg_frame_valid(dbg_frame_valid),
        .dbg_break_count(dbg_break_count), .dbg_slot_count(dbg_slot_count)
    );

    always #5 clk = ~clk;  // 10 ns 周期

    reg [8*512-1:0] vec_name;
    integer         reset_cycles;
    integer         fd, code, cycle, level, addr;
    integer         vec_done;

    task sample;
        input integer c;
        begin
            if (dbg_break)
                $display("EV|%0d|break", c);
            if (dbg_mab_ok)
                $display("EV|%0d|mab|%0d", c, dbg_addr_lat);
            if (dbg_framing_err)
                $display("EV|%0d|framing|%0d|%0d", c, dbg_slot_idx, dbg_state);
            if (dbg_slot_done)
                $display("EV|%0d|slot|%0d|%0d|%0d|%0d|%0d",
                         c, dbg_slot_idx, dbg_slot_data,
                         dbg_slot_start_ok, dbg_slot_stop_ok, dbg_addr_lat);
            if (update_pulse)
                $display("EV|%0d|update|%0d|%0d|%0d|%0d|%0d",
                         c, ch1, ch2, ch3, ch4, dbg_addr_lat);
        end
    endtask

    initial begin
        if (!$value$plusargs("VEC=%s", vec_name)) begin
            $display("ERR|missing +VEC");
            $finish(2);
        end
        if (!$value$plusargs("RST=%d", reset_cycles))
            reset_cycles = 6;

        fd = $fopen(vec_name, "r");
        if (fd == 0) begin
            $display("ERR|cannot open %s", vec_name);
            $finish(2);
        end

        cycle = 0;
        vec_done = 0;
        while (!$feof(fd) && !vec_done) begin
            code = $fscanf(fd, "%d %d\n", level, addr);
            if (code != 2) begin
                vec_done = 1;
            end else begin
                dmx_in  = level[0];
                addr_a  = addr[8:0];
                rst     = (cycle < reset_cycles) ? 1'b1 : 1'b0;
                @(posedge clk);
                #1;
                sample(cycle);
                cycle = cycle + 1;
            end
        end
        $fclose(fd);

        // 尾部 8 个空闲周期
        repeat (8) begin
            dmx_in = 1'b1; rst = 1'b0;
            @(posedge clk); #1;
            sample(cycle);
            cycle = cycle + 1;
        end

        $display("SUM|cycles=%0d|breaks=%0d|slots=%0d|final=%0d,%0d,%0d,%0d|addr=%0d",
                 cycle, dbg_break_count, dbg_slot_count,
                 ch1, ch2, ch3, ch4, dbg_addr_lat);
        $finish(0);
    end

    // 全局看门狗，防止向量异常时挂死
    initial begin
        #20_000_000;
        $display("ERR|watchdog timeout");
        $finish(3);
    end
endmodule
