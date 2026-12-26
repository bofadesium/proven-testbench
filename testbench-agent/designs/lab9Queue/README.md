# The memory of the Lab 9 calculator

`lab9Queue.sv` has the modules `lab9Control` and `lab9FIFO` from
[rattle-couplet-fpga](https://github.com/bofadesium/rattle-couplet-fpga), folder `fpga/lab9`, below a module that connects
them as `lab9TopLevel` does. That module, the contracts and the facts were made here. No other folder uses these files.

The calculator stores up to eight entries, and shows them again one after the other. There are two contracts for it:

| Contract | `lab9Queue.sv` | `fixed.sv` |
|---|---|---|
| [`reads.json`](reads.json): the digits show the entry that was read last, but may show anything while the memory is full | Proven | Proven |
| [`contract.json`](contract.md): the digits always show the entry that was read last | Fails | Proven |

So every entry is read back right, whatever buttons are pressed. Only the digits can change too early: when the memory gets
full, they jump from the entry that was read last to the newest one. The memory loads its output at every clock edge, and
the newest entry has just gone into the place that the digits still come from.

In `fixed.sv`, one line of `lab9FIFO` corrects that:

```systemverilog
if(read_en) data_OUT <= mem[r_addr[2:0]];
```

`lab9Control` has a second problem, which the agent warns about: it sets `w_en` and `r_en` with `=` in a clocked block. In some
simulators the memory then sees a store one clock early, and the digits already jump at the first store. The agent tests the
circuit as Yosys builds it. `fixed.sv` has `<=` in those four places, and Yosys proves that this doesn't change the circuit.

To test and prove both versions, in the agent's folder:

```sh
python3 agent.py designs/lab9Queue/lab9Queue.sv --contract designs/lab9Queue/reads.json --facts designs/lab9Queue/reads.antt
python3 agent.py designs/lab9Queue/lab9Queue.sv designs/lab9Queue/fixed.sv --contract designs/lab9Queue/contract.json --facts designs/lab9Queue/facts.antt
```

## See it on the board

The switches are the operation, A and B, from the left.

1. Press the reset button. The light for an empty memory is on.
2. Store eight entries. For each one, set the switches and press the operator button: `000 000001 000001`, which is 1 + 1, then
   `000 000010 000001`, which is 2 + 1, and so on up to 8 + 1. The light for a full memory comes on at the eighth press.
   Until the first read, the digits can show anything.
3. Press the read/write button, then the operator button eight times. The digits show the entries in order, from 01, 01 and
   02 to 08, 01 and 09. The light for an empty memory comes on at the eighth press.
4. Press the read/write button and set the switches to `000 010100 001001`, which is 20 + 9. Press the operator button eight
   times. The digits stay at 08, 01 and 09 until the eighth press, when the memory is full and they jump to 20, 09 and 29.
   With the changed line they stay.

If the light for an empty memory stays on after the first press in step 2, the calculator is in read mode. Press the
read/write button once, and store the first entry again.

This is what a simulation of the whole calculator does. It hasn't been tried on a board yet. If Quartus refuses the mix of `=`
and `<=` in `lab9Control`, use that module from `fixed.sv`.
