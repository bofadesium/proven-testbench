// Shifts or rotates a byte by one bit, like the shift instructions of a small processor.
module shift8 (
    input  logic [2:0] op,
    input  logic [7:0] a,     // {A7, ..., A0}
    input  logic       cin,
    output logic [7:0] y,     // {Y7, ..., Y0}
    output logic       cout
);
    always_comb
        case (op)
            3'b000: {cout, y} = {cin, a};
            3'b001: {cout, y} = {a[7], a[6:0], 1'b0};
            3'b010: {cout, y} = {a[0], 1'b0, a[7:1]};
            3'b011: {cout, y} = {a[0], a[7], a[7:1]};
            3'b100: {cout, y} = {a[7], a[6:0], a[7]};
            3'b101: {cout, y} = {a[0], a[0], a[7:1]};
            3'b110: {cout, y} = {a[7], a[6:0], cin};
            3'b111: {cout, y} = {a[0], cin, a[7:1]};
        endcase
endmodule
