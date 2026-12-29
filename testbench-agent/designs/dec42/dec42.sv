// BCD to decimal decoder with active-low outputs, like the SN74HC42.
module dec42 (
    input  logic [3:0] bcd,  // {D, C, B, A}
    output logic [9:0] y_n   // {9, ..., 0}
);
    always_comb begin
        y_n = 10'b1111111111;
        if (bcd < 4'd10) y_n[bcd] = 1'b0;
    end
endmodule
