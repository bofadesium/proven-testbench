// Puts a computer at the switches of a board project, over the USB cable that also loads the board.
//
// `altsource_probe` is Quartus's block for "In-System Sources and Probes". The computer writes its 19 bits and reads its 102.
// While `remote` is 0, as after loading, the switches on the board work as usual. BOARD is the project's top module.
module usb_check (
    input  logic        CLOCK_50,
    input  logic [17:0] SW,
    output logic [17:0] LEDR,
`ifndef NO_DIGITS  // a port without a pin in the project would land on any pin, which may belong to another chip
    output logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7,
`endif
    output logic [8:0]  LEDG
);
    logic        remote;
    logic [17:0] written, switches;
    assign switches = remote ? written : SW;

`ifdef NO_DIGITS
    logic [6:0] HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7;
    assign {HEX7, HEX6, HEX5, HEX4, HEX3, HEX2, HEX1, HEX0} = '1;
    `BOARD board (.CLOCK_50(CLOCK_50), .SW(switches), .LEDR(LEDR), .LEDG(LEDG));
`else
    `BOARD board (
        .CLOCK_50(CLOCK_50), .SW(switches), .LEDR(LEDR), .LEDG(LEDG), .HEX0(HEX0), .HEX1(HEX1), .HEX2(HEX2), .HEX3(HEX3),
        .HEX4(HEX4), .HEX5(HEX5), .HEX6(HEX6), .HEX7(HEX7));
`endif

    altsource_probe #(
        .sld_auto_instance_index("YES"), .instance_id("CHCK"), .source_width(19), .source_initial_value("0"),
        .probe_width(102), .enable_metastability("YES")
    ) usb (
        .source({remote, written}), .source_clk(CLOCK_50), .source_ena(1'b1),
        .probe({SW, 1'b0, HEX7, HEX6, HEX5, HEX4, HEX3, HEX2, HEX1, HEX0, LEDG, LEDR}));
endmodule
