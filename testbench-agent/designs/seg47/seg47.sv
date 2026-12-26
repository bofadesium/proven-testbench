// BCD to seven-segment decoder with active-low outputs, like the SN74LS47 without its ripple blanking.
module seg47 (
    input  logic       bi_n,
    input  logic       lt_n,
    input  logic [3:0] bcd,   // {D, C, B, A}
    output logic [6:0] seg_n  // {a, b, c, d, e, f, g}, and 0 lights a segment
);
    logic [6:0] lit;
    always_comb
        case (bcd)
            4'd0:  lit = 7'b1111110;
            4'd1:  lit = 7'b0110000;
            4'd2:  lit = 7'b1101101;
            4'd3:  lit = 7'b1111001;
            4'd4:  lit = 7'b0110011;
            4'd5:  lit = 7'b1011011;
            4'd6:  lit = 7'b0011111;
            4'd7:  lit = 7'b1110000;
            4'd8:  lit = 7'b1111111;
            4'd9:  lit = 7'b1110011;
            4'd10: lit = 7'b0001101;
            4'd11: lit = 7'b0011001;
            4'd12: lit = 7'b0100011;
            4'd13: lit = 7'b1001011;
            4'd14: lit = 7'b0001111;
            4'd15: lit = 7'b0000000;
        endcase
    assign seg_n = !bi_n ? 7'b1111111 : !lt_n ? 7'b0000000 : ~lit;
endmodule
