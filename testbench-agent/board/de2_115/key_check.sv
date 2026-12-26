// Compares a circuit with its answer key, for the input on the switches and for every input in turn.
//
// The clock alternates between the two. `in` goes to the circuit, whose outputs come back as `out`. It also goes to the
// memory with the answer key, whose word comes back as `right` one clock later.
module key_check #(
    parameter int INPUTS  = 6,
    parameter int OUTPUTS = 8
) (
    input  logic               clk,
    input  logic [INPUTS-1:0]  switches,
    output logic [INPUTS-1:0]  in,
    input  logic [OUTPUTS-1:0] out,
    input  logic [OUTPUTS-1:0] right,
    output logic [OUTPUTS-1:0] shown,   // the circuit's outputs for the input on the switches
    output logic [OUTPUTS-1:0] wanted,  // what the key says they should be
    output logic               failed   // whether the last pass over all inputs found a difference
);
    // The switches come from people, so they are brought into the clock domain first.
    logic [INPUTS-1:0] first, settled;
    always_ff @(posedge clk) begin
        first   <= switches;
        settled <= first;
    end

    // First an input is chosen, then the answers to it are stored, and then they are used.
    logic               scan = 1'b0, scan_stored = 1'b0, scan_used = 1'b0;
    logic               last_stored = 1'b0, last_used = 1'b0;
    logic [INPUTS-1:0]  count = '0;
    logic [OUTPUTS-1:0] got;
    always_ff @(posedge clk) begin
        scan <= !scan;
        in   <= scan ? count : settled;
        if (scan) count <= count + 1'b1;

        scan_stored <= scan;
        last_stored <= &count;
        got         <= out;

        scan_used <= scan_stored;
        last_used <= last_stored;
    end

    logic differs = 1'b0;  // whether this pass has found a difference so far
    always_ff @(posedge clk)
        if (!scan_used) begin
            shown  <= got;
            wanted <= right;
        end else if (last_used) begin
            failed  <= differs || got != right;
            differs <= 1'b0;
        end else if (got != right)
            differs <= 1'b1;
endmodule
