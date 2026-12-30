# The calculator's ALU on a DE2-115 board

The board shows the ALU's answer beside the one in its proven answer key. SW17 changes between the corrected ALU and the
original one.

| On the board | What it is |
|---|---|
| SW14 to SW12 | The operation: 000 add, 001 subtract, 100 equal, 101 greater, 110 less, 111 A is 0 |
| SW11 to SW6 | A |
| SW5 to SW0 | B |
| SW17 | Down for the corrected ALU, up for the original with its bug |
| HEX7 and HEX6, HEX5 and HEX4 | A and B in decimal, without their signs |
| HEX2 to HEX0 | The ALU's result in decimal, with its sign |
| LEDR6 to LEDR0 | The ALU's overflow light, then its result in binary |
| LEDG6 to LEDG0 | What the answer key says they should be |
| LEDR17 | On when the two rows differ |
| LEDG8 or LEDR16 | Green if the ALU is right for all 32,768 inputs, red if it isn't. The board tries them all in 1.3 ms, over and over |

To load it, follow the steps for the [decoder](../../../board/de2_115/README.md#load-it) with `lab9ALU_board.qpf`.

## Try it

1. Put SW17, SW12 and SW0 up and all other switches down. The original ALU works out 0 - 1. The displays show 0, 1 and -1,
   which is right, but its overflow light LEDR6 is on. LEDR17 and LEDR16 are on too.

   ![The original ALU on the board at 0 - 1. The digits show 0, 1 and -1. The ALU has its overflow light on, and its answer key has it off](on_board.jpg)

2. Put SW11 up as well, for -32 - 1. The displays show 32, 1 and 31. The true answer is -33, which doesn't fit in 6 bits,
   and now the original leaves the overflow light off.
3. Put SW17 down. The corrected ALU turns the overflow light on, as the key says, and LEDG8 replaces LEDR16.

This was checked in simulation for all 65,536 settings of the switches that are used, on the source and on the circuit that
Yosys builds from it. The lights and the displays are right for every one, and the two rows of LEDs differ for 8,192, all with
the original ALU. The pins match the user manual of the board. A real board gave
[the same lights and digits](../../../board/usb_check/README.md) for every setting.
`lab9ALU_board_tb.sv` is the simulation, and `python3 -m unittest test_boards` in the agent's folder runs it.
