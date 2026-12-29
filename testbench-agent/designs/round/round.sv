// Decides whether a floating-point result is rounded up, for the rounding modes of RISC-V.
module round (
    input  logic [2:0] rm,
    input  logic       sign,  // 1 if the result is negative
    input  logic       lsb,   // L, the lowest bit that is kept
    input  logic       guard, // G, the first bit that is dropped
    input  logic       sticky,// S, 1 if any bit after G is 1
    output logic       up,
    output logic       bad    // the mode doesn't exist
);
    always_comb begin
        bad = 1'b0;
        case (rm)
            3'b000:  up = guard & (sticky | lsb);
            3'b001:  up = 1'b0;
            3'b010:  up = sign & (guard | sticky);
            3'b011:  up = ~sign & (guard | sticky);
            3'b100:  up = guard;
            default: begin
                up  = 1'b0;
                bad = 1'b1;
            end
        endcase
    end
endmodule
