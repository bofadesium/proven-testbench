// Runs a march test on a memory, one step each clock, and reports the first read that comes out wrong.
//
// The test is a list of steps in another memory, whose word for `step` comes back in the same clock:
//   bit 4  the last step of the test
//   bit 3  the last step of its sweep
//   bit 2  the sweep goes down
//   bit 1  write, and otherwise read
//   bit 0  the bit to write or to expect
module march_engine #(
    parameter int ADDRESS_BITS = 16,
    parameter int STEP_BITS    = 5
) (
    input  logic                    clk,
    input  logic                    start,    // for one clock; starts from the beginning, also during a test
    output logic [STEP_BITS-1:0]    step,
    input  logic [4:0]              word,
    output logic                    enable, write,
    output logic [ADDRESS_BITS-1:0] address,
    output logic                    data,
    input  logic                    q,        // what the memory read in the clock before
    output logic                    done = 1'b0,
    output logic                    failed,
    output logic [ADDRESS_BITS-1:0] failed_address,
    output logic [STEP_BITS-1:0]    failed_step
);
    logic                    running = 1'b0;
    logic [STEP_BITS-1:0]    first;  // the first step of this sweep
    logic [ADDRESS_BITS-1:0] count;  // how many addresses of this sweep are done

    // Going down, address 2**ADDRESS_BITS - 1 comes first. That is the count with all of its bits inverted.
    assign address = word[2] ? ~count : count;
    assign enable  = running && !start;
    assign write   = word[1];
    assign data    = word[0];

    // A read is checked one clock later, when its bit is there.
    logic                    check = 1'b0, expected, ending = 1'b0;
    logic [ADDRESS_BITS-1:0] checked_address;
    logic [STEP_BITS-1:0]    checked_step;

    always_ff @(posedge clk) begin
        check           <= enable && !write;
        ending          <= 1'b0;
        expected        <= data;
        checked_address <= address;
        checked_step    <= step;

        if (start) begin
            running <= 1'b1;
            step    <= '0;
            first   <= '0;
            count   <= '0;
            done    <= 1'b0;
            failed  <= 1'b0;
        end else begin
            if (running) begin
                if (!word[3]) step <= step + 1'b1;
                else begin
                    count <= count + 1'b1;
                    if (!(&count)) step <= first;
                    else if (!word[4]) begin
                        step  <= step + 1'b1;
                        first <= step + 1'b1;
                    end else begin
                        running <= 1'b0;
                        ending  <= 1'b1;
                    end
                end
            end
            if (check && q != expected && !failed) begin
                failed         <= 1'b1;
                failed_address <= checked_address;
                failed_step    <= checked_step;
            end
            if (ending) done <= 1'b1;
        end
    end
endmodule
