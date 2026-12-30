# A march test on a DE2-115 board

The board tests a memory of 65,536 cells in its FPGA over and over, at least 30 times a second, while the switches plant a fault in it.
Its lights show whether the test has found the fault, and whether AnTT has proven that it does.

| On the board | What it is |
|---|---|
| SW3 to SW0 | The kind of fault: 0 for none, or a number from the table below |
| SW4 and SW5 | Its x and its d, where the kind has them |
| SW6 and SW7 | The bits that the aggressor and the victim hold before each test |
| SW8 | Up: the aggressor is at address 1234, below the victim. Down: at F00D, above it. The victim is at BEEF |
| SW17 | Down for MATS+, a short test from the literature. Up for the test that Nemotron designed |
| LEDG8 or LEDR17 | Green if the memory passes the test, red if the test has found a fault |
| HEX3 to HEX0 | The address of the first wrong read |
| HEX7 and HEX6 | The number of the test's step that read it |
| LEDG0 | On if AnTT has proven that the test finds this fault with these bits, off if it has proven that it doesn't |
| LEDR16 | On if the board and the proof disagree. It has to stay off |

| SW3 to SW0 | Fault | x, on SW4 | d, on SW5 |
|---|---|---|---|
| 0001 | The victim is stuck | the bit that it always holds | |
| 0010 | The victim can't change | the bit that it can't change to | |
| 0011 | The aggressor's address reaches the victim instead | | |
| 0100 | The aggressor's address reaches both cells, and reads give the AND | | |
| 0101 | The same, and reads give the OR | | |
| 0110 | A change of the aggressor flips the victim | | what the aggressor changes to |
| 0111 | A change of the aggressor sets the victim | what the victim becomes | what the aggressor changes to |
| 1000 | The state of the aggressor holds the victim | what the victim holds | what the aggressor holds |
| 1001 | A read of the victim flips it, and gives the wrong bit | the bit that it flips | |
| 1010 | A read of the victim flips it, but still gives the right bit | the bit that it flips | |
| 1011 | A read of the victim gives the wrong bit | the bit that is read wrong | |
| 1100 | Writing the same bit to the victim again flips it | that bit | |
| 1101 | A read of the aggressor sets the victim | what the victim becomes | what the aggressor holds |
| 1110 | Writing the same bit to the aggressor again sets the victim | what the victim becomes | that bit |

To load it, follow the steps for the [decoder](../../testbench-agent/board/de2_115/README.md#load-it) with `march_board.qpf`.

## Try it

1. Put all switches down. LEDG8 is on, because the memory has no fault.
2. Put SW0 up. The victim is stuck at 0. LEDR17 comes on, the displays show the address BEEF, and LEDG0 says that this was
   proven.
3. Put SW2 and SW1 up as well, so that SW3 to SW0 are 0111, and also SW5 and SW8. Now a change of the aggressor from 0 to 1 sets
   the victim to 0. LEDG8 is on although the fault is still there: MATS+ overlooks it, as proven.
4. Put SW17 up for Nemotron's test. It finds the fault.

The fault is planted by the circuit in `../rtl/faulty_ram.sv`. The FPGA's own memory is fine.

The lights and the displays were checked in simulation for all 1,024 settings of the switches that are used, on the source and
on the circuit that Yosys builds from it. `march_board_tb.sv` is that simulation. A real board gave
[the same for every setting](../../testbench-agent/board/usb_check/README.md). There, Nemotron's test found the fault in all 448
settings that plant one, and MATS+ in 302.

These pictures are from a video of that. SW8 and SW5 are up, SW4, SW6 and SW7 are down, and SW3 to SW0 go through the 14 faults:

![Fourteen faults planted on the board, one after the other. MATS+ finds 9 of them, and the test that Nemotron designed finds all 14](on_board.gif)
