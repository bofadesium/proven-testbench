// Chooses the bytes that a processor of 32 bits writes to memory, and reports an address that doesn't fit the size.
module lanes (
    input  logic       we,
    input  logic [1:0] size,  // SZ1, SZ0
    input  logic [1:0] addr,  // AD1, AD0
    output logic [3:0] be,    // {BE3, ..., BE0}
    output logic       fault
);
    always_comb begin
        be    = 4'b0000;
        fault = 1'b0;
        if (we)
            case (size)
                2'b00: be = 4'b0001 << addr;
                2'b01: if (addr[0]) fault = 1'b1; else be = addr[1] ? 4'b1100 : 4'b0011;
                2'b10: if (addr != 2'b00) fault = 1'b1; else be = 4'b1111;
                2'b11: fault = 1'b1;
            endcase
    end
endmodule
