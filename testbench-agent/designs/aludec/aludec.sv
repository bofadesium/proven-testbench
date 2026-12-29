// Chooses the operation of the ALU in a small MIPS processor.
module aludec (
    input  logic [1:0] aluop,
    input  logic [5:0] funct,
    output logic [2:0] aluctl,
    output logic       illegal
);
    always_comb begin
        illegal = 1'b0;
        case (aluop)
            2'b00:   aluctl = 3'b010;
            2'b01:   aluctl = 3'b110;
            2'b11:   aluctl = 3'b001;
            default:
                case (funct)
                    6'b100000: aluctl = 3'b010;
                    6'b100010: aluctl = 3'b110;
                    6'b100100: aluctl = 3'b000;
                    6'b100101: aluctl = 3'b001;
                    6'b101010: aluctl = 3'b111;
                    default: begin
                        aluctl  = 3'b000;
                        illegal = 1'b1;
                    end
                endcase
        endcase
    end
endmodule
