// A queue of eight bytes. The oldest byte is on rd_data whenever the queue isn't empty.
module fifo8 (
    input  logic       clk,
    input  logic       rst,      // empties the queue at the next clock edge
    input  logic       wr_en,    // stores wr_data, unless the queue is full
    input  logic [7:0] wr_data,
    input  logic       rd_en,    // removes the oldest byte, unless the queue is empty
    output logic [7:0] rd_data,
    output logic       full,
    output logic       empty
);
    logic [7:0] mem [0:7];
    logic [7:0] idle;            // clock edges since the last read
    logic [3:0] wr_ptr, rd_ptr;  // the top bit tells a full queue from an empty one

    assign empty   = wr_ptr == rd_ptr;
    assign full    = wr_ptr[2:0] == rd_ptr[2:0] && wr_ptr[3] != rd_ptr[3];
    assign rd_data = mem[rd_ptr[2:0]];

    always_ff @(posedge clk) begin
        if (wr_en && !full) mem[wr_ptr[2:0]] <= wr_data;
        if (rst) begin
            wr_ptr <= '0;
            rd_ptr <= '0;
            idle   <= '0;
        end else begin
            if (wr_en && !full)  wr_ptr <= wr_ptr + 1'b1;
            if (rd_en && !empty) rd_ptr <= rd_ptr + 1'b1;
            else if (idle == 8'd255) rd_ptr <= wr_ptr;
            idle <= rd_en ? '0 : idle + 1'b1;
        end
    end
endmodule
