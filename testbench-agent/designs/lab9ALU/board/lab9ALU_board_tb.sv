// Goes through every setting of the operation, A, B and SW17 on lab9ALU_board, and compares the lights and the displays with
// ../contract.md. The expected values are worked out here from whole numbers, not taken from the answer key.
module lab9ALU_board_tb;
    logic        CLOCK_50 = 0;
    logic [17:0] SW = '0, LEDR;
    logic [8:0]  LEDG;
    logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7;
    lab9ALU_board board (.*);
    always #1 CLOCK_50 = !CLOCK_50;

    // What a person reads on one display: a digit, 10 for a minus sign, 11 for nothing, 12 for anything else
    function automatic int read(input logic [6:0] segments);
        case (~segments)  // {g, f, e, d, c, b, a}, on when 1
            7'h3F: read = 0;
            7'h06: read = 1;
            7'h5B: read = 2;
            7'h4F: read = 3;
            7'h66: read = 4;
            7'h6D: read = 5;
            7'h7D: read = 6;
            7'h07: read = 7;
            7'h7F: read = 8;
            7'h6F: read = 9;
            7'h40: read = 10;
            7'h00: read = 11;
            default: read = 12;
        endcase
    endfunction

    function automatic bit shows(input logic [6:0] left, input logic [6:0] right, input int number);
        int size = number < 0 ? -number : number;
        shows = read(right) == size % 10 && read(left) == (size < 10 ? 11 : size / 10);
    endfunction

    initial begin
        int bad = 0, differ = 0, a, b, exact, result;
        logic overflow, light;
        for (int bug = 0; bug < 2; bug++) begin
            SW[17] = bug[0];
            repeat (4 * 32768) @(negedge CLOCK_50);  // so that a whole pass over the inputs has used this circuit
            for (int i = 0; i < 32768; i++) begin
                SW[16:0] = {2'(i >> 3), 15'(i)};  // SW16 and SW15 must not matter
                repeat (8) @(negedge CLOCK_50);
                a = int'($signed(SW[11:6]));
                b = int'($signed(SW[5:0]));
                case (SW[14:12])
                    3'd0: exact = a + b;
                    3'd1: exact = a - b;
                    3'd4: exact = int'(a == b);
                    3'd5: exact = int'(SW[11:6] > SW[5:0]);
                    3'd6: exact = int'(SW[11:6] < SW[5:0]);
                    3'd7: exact = int'(a == 0);
                    default: exact = 0;
                endcase
                overflow = exact > 31 || exact < -32;
                result   = exact > 31 ? exact - 64 : exact < -32 ? exact + 64 : exact;
                // the original ALU compares the signs as for an addition, whatever the operation is
                light    = bug[0] ? (a >= 0 && b >= 0 && result < 0) || (a < 0 && b < 0 && result >= 0) : overflow;
                differ  += int'(LEDR[17]);
                if (LEDR !== {light != overflow, bug[0], 9'b0, light, 6'(result)} || LEDG !== {!bug[0], 1'b0, overflow, 6'(result)}
                    || !shows(HEX7, HEX6, a) || !shows(HEX5, HEX4, b) || !shows(HEX1, HEX0, result)
                    || read(HEX2) != (result < 0 ? 10 : 11) || read(HEX3) != 11) begin
                    bad++;
                    if (bad < 10) $display("SW %b: LEDR %b, LEDG %b, should be %0d, overflow %b", SW, LEDR, LEDG, result, overflow);
                end
            end
        end
        $display("SETTINGS 65536 DIFFER %0d BAD %0d", differ, bad);
        $finish;
    end
endmodule
