# The memory of the Lab 9 calculator

`lab9Queue.sv` has the modules `lab9Control` and `lab9FIFO` from
[rattle-couplet-fpga](https://github.com/bofadesium/rattle-couplet-fpga), folder `fpga/lab9`, below a module that connects
them as `lab9TopLevel` does. That module, the contract and the facts were made here. No other folder uses these files.

The calculator stores up to eight entries and shows them one after the other. The [contract](contract.md) says that the
digits keep the entry that was shown last. The circuit breaks it: after an entry was shown and eight more were stored, the
digits jump to the newest one. The memory loads its output at every clock edge, and the ninth entry goes into the place that
the digits still come from.

In `fixed.sv`, one line of `lab9FIFO` corrects that:

```systemverilog
if(read_en) data_OUT <= mem[r_addr[2:0]];
```

`lab9Control` has a second problem, which the agent warns about: it sets `w_en` and `r_en` with `=` in a clocked block. In some
simulators the memory then sees a store one clock early, and the digits already jump at the first store. The agent tests the
circuit as Yosys builds it. `fixed.sv` has `<=` in those four places, and Yosys proves that this doesn't change the circuit.

To test both versions, in the agent's folder:

```sh
python3 agent.py designs/lab9Queue/lab9Queue.sv designs/lab9Queue/fixed.sv --contract designs/lab9Queue/contract.json --facts designs/lab9Queue/facts.antt
```

## See it on the board

The switches are the operation, A and B, from the left.

1. Press the reset button.
2. Set the switches to `000 000011 000101`, which is 3 + 5, and press the operator button. If the light for an empty memory
   stays on, press the read/write button once and the operator button again.
3. Press the read/write button, then the operator button. The digits show 03, 05 and 08.
4. Press the read/write button. Set the switches to `000 010100 001001`, which is 20 + 9, and press the operator button eight
   times. At the eighth press the digits jump to 20, 09 and 29. With the changed line they stay at 03, 05 and 08.

This is what a simulation of the whole calculator does. It hasn't been tried on a board yet. If Quartus refuses the mix of `=`
and `<=` in `lab9Control`, use that module from `fixed.sv`.
