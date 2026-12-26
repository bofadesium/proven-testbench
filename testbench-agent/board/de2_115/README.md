# The decoder on a DE2-115 board

The board shows the outputs of the decoder in `designs/dec138` beside its proven answer key. You can switch to a copy of
the decoder with a planted bug and see where it goes wrong.

| On the board | What it is |
|---|---|
| SW5 to SW0 | The inputs G1, /G2A, /G2B, C, B and A |
| SW17 | Down for the correct decoder, up for the one with the bug |
| LEDR7 to LEDR0 | The decoder's outputs, /Y7 to /Y0 |
| LEDG7 to LEDG0 | What the answer key says they should be |
| LEDR17 | On when the two rows differ |
| LEDG8 or LEDR16 | Green if the decoder is right for all 64 inputs, red if it isn't. The board tries them all the time |

## Load it

1. If you use Quartus on Windows and the agent in WSL, put this repository in a Windows folder such as `C:\work`. WSL
   sees the same folder as `/mnt/c/work`.
2. In Quartus, choose File > Open Project and open `dec138_board.qpf`.
3. Choose Processing > Start Compilation.
4. Set SW19 on the board to RUN, connect the USB cable to the USB Blaster port, and switch the board on.
5. Choose Tools > Programmer. If it says "No Hardware", pick the USB-Blaster under Hardware Setup.
6. Press Start. If the list is empty, add `output_files/dec138_board.sof` first.

## Try it

- Put SW5 up and all other switches down. One light goes out in each row, LEDR0 and LEDG0, because an active output is
  low. SW2 to SW0 choose which one.
- Put SW17 up to get the copy with the bug. LEDR16 comes on at once. With SW5 and SW0 up, the two rows differ and LEDR17
  comes on.

`key_check.sv` does the comparing. Its parameters set the number of inputs and outputs, so another combinational circuit
can use it too.

This was checked in simulation for all 64 inputs and both circuits, and Yosys builds it for this FPGA family. It has not
been compiled in Quartus or run on a board yet.
