// Does in simulation what the computer does over USB: sets the switches from a file and writes down what the board shows.
module altsource_probe #(  // stands in for Quartus's block
    parameter sld_auto_instance_index = "", instance_id = "", source_initial_value = "", enable_metastability = "",
    parameter int source_width = 1, probe_width = 1
) (
    output logic [source_width-1:0] source,
    input  logic                    source_clk, source_ena,
    input  logic [probe_width-1:0]  probe
);
    initial source = '0;
endmodule

module usb_check_tb;
    logic        CLOCK_50 = 1'b0;
    logic [17:0] SW = '0;
    always #1 CLOCK_50 = !CLOCK_50;
    usb_check dut (.CLOCK_50(CLOCK_50), .SW(SW), .LEDR(), .LEDG(), .HEX0(), .HEX1(), .HEX2(), .HEX3(), .HEX4(), .HEX5(),
                   .HEX6(), .HEX7());

    string       settings, results;
    int          from, to, milliseconds, clocks;
    logic [17:0] setting;
    initial begin
        void'($value$plusargs("settings=%s", settings));
        void'($value$plusargs("results=%s", results));
        from = $fopen(settings, "r");
        to   = $fopen(results, "w");
        while ($fscanf(from, "%h %d %d\n", setting, milliseconds, clocks) == 3) begin
            dut.usb.source = {1'b1, setting};
            repeat (clocks) @(negedge CLOCK_50);
            $fdisplay(to, "%05h %021h", setting, dut.usb.probe[83:0]);
        end
        $fclose(to);
        $finish;
    end
endmodule
