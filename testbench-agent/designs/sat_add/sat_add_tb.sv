// Compares sat_add with an answer key for every input pair.
// The key has 65,536 hex bytes; entry {a, b} is the expected y.
module sat_add_tb;
    logic [7:0] a, b, y;
    logic [7:0] key [0:65535];
    string key_file;
    int failures = 0;

    sat_add dut (.a(a), .b(b), .y(y));

    initial begin
        if (!$value$plusargs("key=%s", key_file)) $fatal(1, "pass +key=FILE");
        // An unreadable or short key must never look like a pass.
        for (int i = 0; i < 65536; i++) key[i] = 'x;
        $readmemh(key_file, key);
        for (int i = 0; i < 65536; i++) begin
            {a, b} = i[15:0];
            #1;
            if (y !== key[i]) begin
                if (failures == 0)
                    $display("FIRST_MISMATCH a=%0d b=%0d expected=%0d got=%0d", a, b, key[i], y);
                failures++;
            end
        end
        $display("RESULT cases=65536 failures=%0d", failures);
        $finish;
    end
endmodule
