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
3. Choose Processing > Start Compilation. It has to end with 0 errors. Or run `quartus_sh --flow compile dec138_board` in
   this folder.
4. Set SW19 on the board, the RUN/PROG switch, to RUN, connect the USB cable to the USB Blaster port, and switch the board on.
5. Choose Tools > Programmer. If it says "No Hardware", pick the USB-Blaster under Hardware Setup.
6. Press Start. If the list is empty, add `output_files/dec138_board.sof` first. The progress bar has to reach 100%.

The board forgets the circuit when it is switched off. Then only steps 4 to 6 are needed again.

If something goes wrong:

| What you see | What to do |
|---|---|
| The device EP4CE115F29C7 isn't found | Add Cyclone IV support to Quartus. It is a separate download |
| A `.key` or `.hex` file can't be opened | Open the project from its own folder, with the whole repository around it |
| No USB-Blaster in the list, on Windows | In the Device Manager, update the driver of the USB-Blaster from `drivers\usb-blaster` in Quartus's folder |
| No USB-Blaster in the list, on Linux | Allow your user to use USB device 09fb:6001 with a udev rule |
| No USB-Blaster in WSL | WSL doesn't see USB devices by itself. Use the Programmer on Windows |

Warnings about unused switches and about LEDs that are stuck at GND are expected, because not all of them are used.

## Try it

- Put SW5 up and all other switches down. One light goes out in each row, LEDR0 and LEDG0, because an active output is
  low. SW2 to SW0 choose which one.
- Put SW17 up to get the copy with the bug. LEDR16 comes on at once. With SW5 and SW0 up, the two rows differ and LEDR17
  comes on.

`key_check.sv` does the comparing. Its parameters set the number of inputs and outputs, so another combinational circuit
can use it too.

This was checked in simulation for all 64 inputs and both circuits, on the source and on the circuit that Yosys builds from
it. The pins match the user manual of the board. It has not been compiled in Quartus or run on a board yet.
`dec138_board_tb.sv` is the simulation, and `python3 -m unittest test_boards` in the agent's folder runs it.
