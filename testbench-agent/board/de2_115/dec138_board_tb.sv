// Goes through every switch setting of dec138_board, and compares its lights with the decoder's function table.
module dec138_board_tb;
    logic        CLOCK_50 = 0;
    logic [17:0] SW = '0, LEDR;
    logic [8:0]  LEDG;
    dec138_board board (.*);
    always #1 CLOCK_50 = !CLOCK_50;

    function automatic logic [7:0] table_row(input logic on, input logic [2:0] line);
        table_row = on ? ~(8'd1 << line) : 8'hFF;
    endfunction

    initial begin
        int bad = 0, differ = 0;
        logic       on;
        logic [7:0] right, shown;
        for (int bug = 0; bug < 2; bug++) begin
            SW[17] = bug[0];
            repeat (4 * 64) @(negedge CLOCK_50);  // so that a whole pass over the inputs has used this circuit
            for (int i = 0; i < 64; i++) begin
                SW[16:0] = {11'(i * 37), 6'(i)};  // the switches in between must not matter
                repeat (12) @(negedge CLOCK_50);
                on    = SW[5:3] == 3'b100;
                right = table_row(on, SW[2:0]);
                shown = table_row(on, bug[0] ? {SW[0], SW[1], SW[2]} : SW[2:0]);
                differ += int'(LEDR[17]);
                if (LEDR !== {shown != right, bug[0], 8'b0, shown} || LEDG !== {!bug[0], right}) begin
                    bad++;
                    $display("SW %b: LEDR %b, LEDG %b", SW, LEDR, LEDG);
                end
            end
        end
        $display("SETTINGS 128 DIFFER %0d BAD %0d", differ, bad);
        $finish;
    end
endmodule
