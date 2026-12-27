// Runs one march test on the memory with every fault, and compares each outcome with what AnTT has proven.
//
//   +test=FILE    the steps of the test, for march_engine
//   +key=FILE     for {kind, d, x, aggressor is lower, its bit, the victim's bit}: whether a read has to come out wrong
//   +pairs=N      how many random places of the two cells to try for each fault; 0 tries every place
//   +dump=1       prints each outcome
//   +watch=N      only runs fault {kind, d, x}, with the aggressor at address 2 and the victim at 5, and prints each step
module march_tb;
    parameter int ADDRESS_BITS = 4;
    localparam int CELLS = 2**ADDRESS_BITS;

    logic clk = 0;
    always #1 clk = !clk;

    logic [4:0] steps [0:31];
    logic       key [0:511];

    logic                    start = 0, preset = 0, preset_a, preset_v, d, x;
    logic [3:0]              kind;
    logic [ADDRESS_BITS-1:0] aggressor, victim, address, failed_address;
    logic [4:0]              step, failed_step;
    logic                    enable, write, data, q, done, failed;
    march_engine #(.ADDRESS_BITS(ADDRESS_BITS)) engine (.word(steps[step]), .*);
    faulty_ram #(.ADDRESS_BITS(ADDRESS_BITS)) memory (.*);

    int runs = 0, wrong = 0, dump = 0;

    task automatic run(input logic [5:0] fault, input int a, input int v, input logic [1:0] bits);
        logic expected;
        {kind, d, x} = fault;
        aggressor = ADDRESS_BITS'(a);
        victim = ADDRESS_BITS'(v);
        {preset_a, preset_v} = bits;
        for (int i = 0; i < CELLS; i++) memory.cells[i] = $urandom_range(1) == 1;
        if (watch >= 0) for (int i = 0; i < CELLS; i++) $display("CELL %0d", memory.cells[i]);
        @(negedge clk) {preset, start} = 2'b11;
        @(negedge clk) {preset, start} = 2'b00;
        while (!done) @(negedge clk);
        expected = key[{fault, a < v, bits}];
        runs++;
        if (failed !== expected) wrong++;
        if (dump != 0)
            $display("RUN %0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", kind, d, x, a, v, preset_a, preset_v, failed, failed_address,
                     failed_step);
    endtask

    // For +watch: the address, the step, the bit that was written or read, and then the bits in the aggressor and the victim
    int                      watch = -1;
    logic                    was_enabled = 0, was_write, was_data;
    logic [ADDRESS_BITS-1:0] was_address;
    logic [4:0]              was_step;
    always @(negedge clk) begin
        if (watch >= 0 && was_enabled)
            $display("STEP %0d %0d %0d %0d %0d", was_address, was_step, was_write ? was_data : q, memory.a, memory.v);
        was_enabled <= enable;
        was_write   <= write;
        was_data    <= data;
        was_address <= address;
        was_step    <= step;
    end

    initial begin
        string file;
        int pairs = 0;
        int a, v;
        void'($value$plusargs("pairs=%d", pairs));
        void'($value$plusargs("dump=%d", dump));
        if (!$value$plusargs("test=%s", file)) $fatal(1, "no test");
        $readmemh(file, steps);
        if (!$value$plusargs("key=%s", file)) $fatal(1, "no key");
        $readmemb(file, key);
        if ($value$plusargs("watch=%d", watch)) begin
            run(6'(watch), 2, 5, 2'b10);
            $finish;
        end else for (int fault = 0; fault < 60; fault++)
            for (int bits = 0; bits < 4; bits++)
                if (pairs == 0) begin
                    for (a = 0; a < CELLS; a++)
                        for (v = 0; v < CELLS; v++)
                            if (a != v) run(6'(fault), a, v, 2'(bits));
                end else
                    for (int i = 0; i < pairs; i++) begin
                        a = $urandom_range(CELLS - 1);
                        do v = $urandom_range(CELLS - 1); while (v == a);
                        run(6'(fault), a, v, 2'(bits));
                    end
        $display("CELLS %0d RUNS %0d WRONG %0d", CELLS, runs, wrong);
        $finish;
    end
endmodule
