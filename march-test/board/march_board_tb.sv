// Goes through switch settings of march_board, and checks its lights and displays. LEDR16 must stay off, just one of LEDG8 and
// LEDR17 must be on, and the displays must show the first wrong read. Which read that is, is worked out here on the two cells
// of the fault alone, because all other cells are good.
//
//   +first=N +count=M   which settings: {SW17, SW8, SW7..SW0}, in steps that visit all 1,024 in a mixed order
module march_board_tb;
    logic        CLOCK_50 = 0;
    logic [17:0] SW = '0, LEDR;
    logic [8:0]  LEDG;
    logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7;
    march_board board (.*);
    always #1 CLOCK_50 = !CLOCK_50;

    logic [4:0] steps [0:63];
    initial $readmemh("steps.hex", steps);

    typedef struct packed {
        logic        found;
        logic [5:0]  number;  // of the step, from 1
        logic [15:0] address;
    } finding_t;

    function automatic finding_t first_wrong_read(input logic [9:0] setting);
        logic [3:0]  kind = setting[3:0];
        logic        x = setting[4], d = setting[5];
        logic        a = setting[6], v = setting[7];  // the bits in the aggressor and the victim
        logic [15:0] aggressor = setting[8] ? 16'h1234 : 16'hF00D, victim = 16'hBEEF;
        int          test = setting[9] ? 32 : 0, sweep = test;  // where the test and the sweep begin in `steps`
        logic        at_a, write, data, old_a, old_v, got;
        first_wrong_read = '0;
        forever begin
            for (int turn = 0; turn < 2; turn++) begin  // a sweep comes to one of the two cells first, and then to the other
                at_a = (turn == 0) == ((aggressor < victim) != steps[sweep][2]);
                for (int i = sweep; i == sweep || !steps[i-1][3]; i++) begin
                    {write, data} = steps[i][1:0];
                    {old_a, old_v} = {a, v};
                    got = at_a ? a : v;
                    if (write && at_a) a = data;
                    if (write && !at_a) v = data;
                    case (kind)
                        4'd1: begin v = x; if (!at_a) got = x; end
                        4'd2: if (!at_a && write && data == x) v = old_v;
                        4'd3: if (at_a) begin a = old_a; got = old_v; if (write) v = data; end
                        4'd4: if (at_a) begin got = old_a & old_v; if (write) v = data; end
                        4'd5: if (at_a) begin got = old_a | old_v; if (write) v = data; end
                        4'd6: if (old_a != d && a == d) v = !old_v;
                        4'd7: if (old_a != d && a == d) v = x;
                        4'd8: begin if (old_a == d || a == d) v = x; if (!at_a) got = old_a == d ? x : old_v; end
                        4'd9: if (!at_a && !write && old_v == x) begin v = !x; got = !x; end
                        4'd10: if (!at_a && !write && old_v == x) v = !x;
                        4'd11: if (!at_a && !write && old_v == x) got = !x;
                        4'd12: if (!at_a && write && data == x && old_v == x) v = !x;
                        4'd13: if (at_a && !write && a == d) v = x;
                        4'd14: if (at_a && write && data == d && old_a == d) v = x;
                        default: ;
                    endcase
                    if (!write && got != data) return {1'b1, 6'(i - test + 1), at_a ? aggressor : victim};
                end
            end
            while (!steps[sweep][3]) sweep++;
            if (steps[sweep][4]) return first_wrong_read;
            sweep++;
        end
    endfunction

    // What a person reads on one display: a digit from 0 to F, 16 for nothing, 17 for anything else
    function automatic int digit(input logic [6:0] segments);
        case (~segments)  // {g, f, e, d, c, b, a}, on when 1
            7'h3F: digit = 0;
            7'h06: digit = 1;
            7'h5B: digit = 2;
            7'h4F: digit = 3;
            7'h66: digit = 4;
            7'h6D: digit = 5;
            7'h7D: digit = 6;
            7'h07: digit = 7;
            7'h7F: digit = 8;
            7'h6F: digit = 9;
            7'h77: digit = 10;
            7'h7C: digit = 11;
            7'h39: digit = 12;
            7'h5E: digit = 13;
            7'h79: digit = 14;
            7'h71: digit = 15;
            7'h00: digit = 16;
            default: digit = 17;
        endcase
    endfunction

    function automatic bit displays_are_right(input finding_t wanted);
        int number = int'(wanted.number);
        if (digit(HEX5) != 16 || digit(HEX4) != 16) return 0;
        if (!wanted.found) return (HEX7 & HEX6 & HEX3 & HEX2 & HEX1 & HEX0) == '1;
        return digit(HEX3) == int'(wanted.address[15:12]) && digit(HEX2) == int'(wanted.address[11:8])
            && digit(HEX1) == int'(wanted.address[7:4]) && digit(HEX0) == int'(wanted.address[3:0])
            && digit(HEX7) == (number < 10 ? 16 : number / 10) && digit(HEX6) == number % 10;
    endfunction

    task automatic wait_for_test();
        @(posedge board.done);
        repeat (4) @(negedge CLOCK_50);
    endtask

    // Each test takes the switches when it starts, so they can already be set for the next one while it runs.
    task automatic set_switches(input int i, output logic [9:0] setting);
        setting = 10'(i * 389);
        SW = {setting[9], 8'b0, setting[8:0]};
    endtask

    initial begin
        int first = 0, count = 8, bad = 0, caught = 0;
        logic [9:0] setting, next;
        finding_t   wanted;
        void'($value$plusargs("first=%d", first));
        void'($value$plusargs("count=%d", count));
        set_switches(first, next);
        wait_for_test();  // the first test may have started before the switches were set
        for (int i = first; i < first + count; i++) begin
            setting = next;
            set_switches(i + 1, next);
            wait_for_test();
            wanted = first_wrong_read(setting);
            caught += int'(LEDR[17]);
            if (LEDR[16] || LEDG[8] == LEDR[17] || LEDG[0] != LEDR[17] || LEDR[17] != wanted.found || !displays_are_right(wanted)) begin
                bad++;
                $display("SW17 %b, SW8..SW0 %b: LEDR17 %b, LEDR16 %b, LEDG8 %b, LEDG0 %b, displays %h %h %h %h %h %h, should be %b, step %0d at %h",
                         setting[9], setting[8:0], LEDR[17], LEDR[16], LEDG[8], LEDG[0], ~HEX7, ~HEX6, ~HEX3, ~HEX2, ~HEX1, ~HEX0,
                         wanted.found, wanted.number, wanted.address);
            end
        end
        $display("SETTINGS %0d CAUGHT %0d BAD %0d", count, caught, bad);
        $finish;
    end
endmodule
