// The calculator's memory for eight entries: lab9Control and lab9FIFO, connected as in lab9TopLevel.
module lab9Queue (
    input  logic        clk,
    input  logic        reset_n,
    input  logic        write,     // what a press of the button does: 1 stores an entry, 0 shows the next one
    input  logic        press,     // on for one clock when the button is pressed
    input  logic [14:0] data_in,
    output logic [14:0] data_out,  // the entry that was shown last
    output logic        full,
    output logic        empty
);
    logic       w_en, r_en;
    logic [3:0] w_addr, r_addr;
    lab9Control control (.clock(clk), .reset(reset_n), .wr_en(write), .btn(press), .w_addr, .r_addr, .FIFO_full(full),
                         .FIFO_empty(empty), .r_en, .w_en, .addr_equal(), .MSB_match());
    lab9FIFO memory (.clock(clk), .write_en(w_en), .read_en(r_en), .w_addr, .r_addr, .data_IN(data_in), .data_OUT(data_out));
endmodule

module lab9Control(
	input logic clock, wr_en, btn, reset,
	output logic [3:0] w_addr, r_addr,
	output logic FIFO_full, FIFO_empty, r_en, w_en, addr_equal, MSB_match
);

logic [3:0] temp_w = 4'b0000;
logic [3:0] temp_r = 4'b0000;

typedef enum logic [1:0] {Idle, write, read, waiting} stateType;

stateType presentState = Idle, nextState;

always_ff @(posedge clock or negedge reset)
begin
if(!reset)
	presentState <= Idle;
else
	presentState <= nextState;
end

assign addr_equal = (w_addr[2:0] == r_addr[2:0]);
assign MSB_match = (w_addr[3] == r_addr[3]);
assign FIFO_full = (addr_equal && !MSB_match);
assign FIFO_empty = (addr_equal && MSB_match);

always_comb
begin
	case(presentState)
	
		Idle:
			nextState <= waiting;
			
		write:
			nextState <= waiting;
		
		read:

			nextState <= waiting;
			
		waiting:
			if(wr_en && btn && !FIFO_full) begin
				nextState <= write; end
			else if(!wr_en && btn && !FIFO_empty) begin
				nextState <= read; end
			else begin
				nextState = waiting; end	
			
		default:
			nextState <= Idle;
			
	endcase
end

always_ff @(posedge clock)
begin
	case(presentState)
	
		Idle: begin
			temp_r <= 4'b0000;
			temp_w <= 4'b0000;
			end
			
		write: begin
			temp_w <= temp_w + 4'd1;
			w_en <= 1'b1;
			r_en <= 1'b0;
			end
			
		read: begin
			temp_r <= temp_r + 4'd1;
			r_en <= 1'b1;
			w_en <= 1'b0;
			end

		waiting: begin
			temp_r <= temp_r;
			temp_w <= temp_w;
			w_en <= 1'b0;
			r_en <= 1'b0;
			end
			
		default: begin
			temp_r <= temp_r;
			temp_w <= temp_w;
			end
	endcase
end

assign w_addr = temp_w;
assign r_addr = temp_r;

endmodule

module lab9FIFO(
input logic clock, write_en, read_en, //reset,
input logic [3:0] w_addr, r_addr,
input logic [14:0] data_IN,
output logic [14:0] data_OUT
);

logic [14:0] mem [7:0];

always_ff @(posedge clock) begin
	if(write_en ) begin //&& !reset
		mem[w_addr[2:0]] <= data_IN;
	end
	if(read_en) data_OUT <= mem[r_addr[2:0]];
	
	

	/*if(read_en && !reset) begin
		data_OUT <= mem[r_addr[2:0]];
	end else data_OUT <= data_OUT;
	
	if (reset) begin
	data_OUT <= 0;
	end*/
	
end
endmodule
