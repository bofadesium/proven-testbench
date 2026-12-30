# Every switch setting on the real board

`usb_check.py` sets the switches of a board project over the USB cable, reads the lights and digits, and compares them with a
simulation of the same source:

```sh
python3 usb_check.py alu                      # or decoder, or ram
python3 usb_check.py alu --quartus ~/intelFPGA_lite/22.1std/quartus/bin
```

It needs Quartus, the agent's Verilator, and a DE2-115 that is [connected and switched on](../de2_115/README.md#load-it). Quartus
adds a small block to the project for this, "In-System Sources and Probes". The result replaces what was on the board, so load
the project again afterwards.

## Results

Measured on 2026-12-30 with Quartus Prime Lite 22.1:

| | Settings | Time | Different from the simulation |
|---|---|---|---|
| Decoder | 128 | 0.1 s | 0 |
| ALU | 65,536 | 55 s | 0 |
| RAM test | 1,024 | 54 s | 0 |

So this holds on the real chip:

- The decoder with the planted bug is wrong for 4 of its 64 inputs, and the correct one for none.
- The original ALU has its overflow light wrong for 8,192 of its 32,768 inputs, and the corrected one for none.
- The RAM test that Nemotron designed finds the planted fault in all 448 settings that have one. MATS+, the short test from the
  literature, finds it in 302. For every setting, that is what AnTT has proven.

The program reads the signals that go to the lights, and not the lights themselves. So we filmed the board too, during the last
898 settings of the RAM test. The lights and digits fit in all 1,468 frames. The switches are set inside the chip, so this says
nothing about the board's own switches.

## With two computers, or without a board

`--only board` leaves out the simulation, and `--only simulation` the board. Both print a hash of what they saw, and the two have
to be the same. These are the hashes from the real board:

```
773b5fe519d8b12020a1ddd44db1f0a23271e3fb619d65038d7a2afc1322b8f0  decoder
c5c483b626e67faadc4880df9f24da0195e4ca4a3aa3b48c22cb54b6dfc153eb  alu
f7089b30c653d627f93cbe277665b9e8a1e49a6fd1537bbaac3c8b355c8b7c46  ram
```

The simulation of the RAM test takes about 7 minutes on 4 cores, and the others less than one. `test_boards.py` in the agent's
folder compares the first two with every run.
