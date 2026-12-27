// Goes through switch settings of march_board, and checks its lights against the proven key: LEDR16 must stay off, and just
// one of LEDG8 and LEDR17 must be on.
//
//   +first=N +count=M   which settings: {SW17, SW8, SW7..SW0}, in steps that visit all 1,024 in a mixed order
module march_board_tb;
    logic        CLOCK_50 = 0;
    logic [17:0] SW = '0, LEDR;
    logic [8:0]  LEDG;
    logic [6:0]  HEX0, HEX1, HEX2, HEX3, HEX4, HEX5, HEX6, HEX7;
    march_board board (.*);
    always #1 CLOCK_50 = !CLOCK_50;

    task automatic wait_for_test();
        @(posedge board.done);
        repeat (4) @(negedge CLOCK_50);
    endtask

    initial begin
        int first = 0, count = 8, bad = 0, caught = 0;
        logic [9:0] setting;
        void'($value$plusargs("first=%d", first));
        void'($value$plusargs("count=%d", count));
        for (int i = first; i < first + count; i++) begin
            setting = 10'(i * 389);
            SW = {setting[9], 8'b0, setting[8:0]};
            repeat (2) wait_for_test();  // the first one may have begun with the old switches
            caught += int'(LEDR[17]);
            if (LEDR[16] || LEDG[8] == LEDR[17] || LEDG[0] != LEDR[17]) begin
                bad++;
                $display("SW %b: LEDR17 %b, LEDR16 %b, LEDG8 %b, LEDG0 %b", SW, LEDR[17], LEDR[16], LEDG[8], LEDG[0]);
            end
        end
        $display("SETTINGS %0d CAUGHT %0d BAD %0d", count, caught, bad);
        $finish;
    end
endmodule
