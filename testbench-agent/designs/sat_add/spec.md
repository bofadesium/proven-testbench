# sat_add: 8-bit unsigned saturating adder

Combinational. Inputs `a[7:0]` and `b[7:0]`, output `y[7:0]`.
`y` is `a + b` when that sum is at most 255, and 255 otherwise.
