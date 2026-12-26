// 4-bit magnitude comparator with cascading inputs, like the CD74HC85.
module cmp85 (
    input  logic [3:0] a,
    input  logic [3:0] b,
    input  logic       igt,
    input  logic       ilt,
    input  logic       ieq,
    output logic       qgt,
    output logic       qlt,
    output logic       qeq
);
    always_comb begin
        if (a > b)      {qgt, qlt, qeq} = 3'b100;
        else if (a < b) {qgt, qlt, qeq} = 3'b010;
        else if (ieq)   {qgt, qlt, qeq} = 3'b001;
        else            {qgt, qlt, qeq} = {!ilt, !igt, 1'b0};
    end
endmodule
