// 8-line to 3-line priority encoder with active-low inputs and outputs, like the SN74HC148.
module enc148 (
    input  logic       ei_n,
    input  logic [7:0] i_n,   // {I7, ..., I0}, and I7 has the highest priority
    output logic [2:0] a_n,   // {A2, A1, A0}
    output logic       gs_n,
    output logic       eo_n
);
    logic idle;
    assign idle = &i_n;
    always_comb begin
        a_n  = 3'b111;
        gs_n = ei_n || idle;
        eo_n = ei_n || !idle;
        if (!ei_n)
            for (int k = 0; k < 8; k++)
                if (!i_n[k]) a_n = ~3'(k);
    end
endmodule
