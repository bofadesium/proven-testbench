# Proven testbench

AI-written tests with a proven answer key.

An AI can write tests for a circuit in seconds. But if their answer key is wrong, a broken circuit passes, or a correct one fails.

This agent tests a SystemVerilog circuit against a contract that you approve, such as the function table of a chip. NVIDIA
Nemotron does the reading and writing, but nothing that it says counts until you, a proof checker or a simulator has confirmed it.

It finds two real bugs in a calculator that was made for an FPGA board:

- **The overflow light is wrong for 8,192 of the ALU's 32,768 inputs.** For example, it comes on for 0 - 1. An
  [earlier project](https://github.com/bofadesium/rattle-couplet-fpga/blob/008bd988819b335f5c7685ef50071c3543263703/fpga/lab9/README.md)
  had found this one already.
- **The digits jump to the newest entry when the memory gets full.** The agent found this one. It isn't among the problems that
  the earlier project lists.

This is the first bug on a real board, from a video:

![The original ALU on the board at 0 - 1. The digits show 0, 1 and -1. The ALU has its overflow light on, and its answer key has it off](testbench-agent/designs/lab9ALU/board/on_board.jpg)

The corrected ALU matches its proven answer key on every input. The corrected memory is proven right for every sequence of inputs.

## How it works

Every step marked with ★ is a direct call to **NVIDIA Nemotron 3.5 Super VL** on **Nebius Token Factory**: model
`nvidia/Nemotron-3.5-Super-VL`, host `https://api.tokenfactory.nebius.com/v1/`. The calls are in
[`token_factory.py`](testbench-agent/token_factory.py), and there is no other model.

**Circuits without memory**, such as a decoder or an ALU. The contract is the circuit's function table.

1. ★ Nemotron copies the table from a picture, as a whole and row by row. The agent marks the cells where the readings differ,
   and you approve the table.
2. ★ Nemotron writes a model of the circuit. AnTT, the proof checker of Anthropic's
   [Rattle](https://github.com/anthropics/rattle), accepts it only with a proof that it follows the approved table.
3. Verilator compares the circuit, and what Yosys builds from it for hardware, with the proven answer key on every input, in two
   different orders. So a circuit that holds an old value by mistake, as with a latch, doesn't pass by luck.

**Circuits with memory**, such as a queue. You write a short contract.

1. Verilator runs the circuit on 2,000 random sequences of inputs.
2. ★ If they all pass, Nemotron has to give either facts from which AnTT proves the circuit right for every sequence, or a
   sequence that breaks it, which the simulation has to confirm.

**RAM tests.** ★ Nemotron designs a march test, and AnTT decides which kinds of fault it catches in a memory of any size.

This is the picture that Nemotron reads for the calculator's ALU. We drew it ourselves:

![The operation table of the ALU, with a row for each of the eight operations](testbench-agent/designs/lab9ALU/table.png)

And this is what the agent reports about the original ALU and the corrected one:

```
lab9ALU.sv: 8,192 of 32,768 cases fail, first at A=0, B=1, operation=1:
    expected overflow=0, result=63, got overflow=1, result=63
fixed.sv: all 32,768 cases pass
```

## Try it

You need x86-64 Linux, or WSL2 on Windows. These steps were tested on Ubuntu 22.04.

**1. Without an API key.** The replay shows what the agent did in live runs, and has the results checked again:

```sh
sudo apt update && sudo apt install python3-venv g++ make perl git curl
git clone https://github.com/bofadesium/proven-testbench
cd proven-testbench/testbench-agent
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # also installs Verilator 5 and Yosys
python3 replay.py
```

On a clean cloud machine with 4 cores, the setup took about 45 seconds and the replay about half a minute.

**No model is called in the replay.** What comes from a live run with Nemotron starts with `recorded:`. The simulator and the proof
checker aren't replayed. They run on your computer. There are four parts, and `python3 replay.py queue` shows only that one:

| Part | What you see |
|---|---|
| `alu` | The bug in the calculator's overflow light. AnTT refuses Nemotron's first model and accepts the second |
| `decoder` | A page on which four rows of a decoder's table have exchanged their outputs. The usual decoder fails, as it should |
| `queue` | A bug that 2,000 random sequences miss, and the inputs with which Nemotron showed it |
| `ram` | Nemotron's 13 answers in the design of a RAM test. AnTT says which ones overlook a fault, and proves that the seventh catches all |

Without the proof checker, the replay can only simulate. It then says that the models weren't checked, and leaves out `ram`.
[What was recorded, and what wasn't](testbench-agent/recorded/README.md)

The random test needs no model, so the next command is a live run. It finds the bug in the calculator's memory, and shows the
shortest sequence that was found for it. The corrected version passes:

```sh
python3 agent.py designs/lab9Queue/lab9Queue.sv designs/lab9Queue/fixed.sv \
    --contract designs/lab9Queue/contract.json --unproven
```

**2. With the proof checker, still without a key.** The first command builds AnTT, once, which took 5 minutes on 4 cores:

```sh
./get_antt.sh                          # needs Rust: get it from https://rustup.rs, then run . "$HOME/.cargo/env"
python3 replay.py
python3 agent.py designs/lab9Queue/fixed.sv --contract designs/lab9Queue/contract.json --facts designs/lab9Queue/facts.antt
```

Now the replay has all four parts, and takes about a minute. The last command proves the corrected memory right for every sequence
of inputs, from saved facts. The [RAM tests](march-test/README.md#run-it) also run without a key from here on, in about a minute.
In a new terminal, go back to `testbench-agent` and run `. .venv/bin/activate` first.

**3. With Nemotron.** Join the [Nebius Builder Program](https://dev.nebius.com/builders), create an API key at
[tokenfactory.nebius.com](https://tokenfactory.nebius.com), and put `NEBIUS_API_KEY=...` in a file named `.env` in the same
folder. Never commit it. Git ignores `.env`. Then Nemotron copies the picture's table, you approve it, and Nemotron writes the
model:

```sh
python3 agent.py designs/lab9ALU/lab9ALU.sv designs/lab9ALU/fixed.sv --table designs/lab9ALU/table.png
```

This takes one to two minutes and costs about 4 cents.

**[All commands, and how to test your own circuit](testbench-agent/README.md#set-up)**

## Results

Measured from 2026-12-26 to 2026-12-30. The pages of the [agent](testbench-agent/README.md#results) and the
[RAM tests](march-test/README.md#results) have the details.

| What Nemotron did | How often it worked |
|---|---|
| Copy a function table from our own drawing | 18 of 18 runs, over six simple tables and 12 changed versions of them |
| Copy the table of the LS181, an ALU with 48 functions | 7 of 10 runs. In the others, 1 to 4 formulas were wrong, each marked for a person to check |
| Copy TI's table of the SN74HC138 from a screenshot | 4 of 4 runs, with all 154 cells right |
| Write a model that AnTT proves | 24 of 24 runs, over eight circuits |
| Give facts that prove a correct circuit with memory | 10 of 10 runs, over two circuits |
| Find a planted bug that 2,000 random sequences miss | 5 of 5 runs |
| Design a RAM test that is proven to catch all 14 kinds of fault | 5 of 10 runs |

The proven answer keys found all 49 bugs in seven circuits, the ALU's own one and 48 planted ones, without a false alarm.

**Three demonstrations run on a real DE2-115 board.** For all 66,688 settings of the switches, its lights and digits were the same
as in the simulation. [They were set and read over the USB cable](testbench-agent/board/usb_check/README.md).

These pictures are from the video too. A program plants 14 faults in the FPGA's memory, one after the other. Two tests look for
them: MATS+, a short one from the literature, and one that Nemotron designed. A red light means that the test found the fault, and
a green one that it didn't:

![Fourteen faults planted on the board, one after the other. MATS+ finds 9 of them, and the test that Nemotron designed finds all 14](march-test/board/on_board.gif)

**Nemotron may write down what it expects instead of what is on the page.** We changed 8 cells in a screenshot of the table in
TI's [SN74HC138 datasheet](https://www.ti.com/lit/ds/symlink/sn74hc138.pdf). Of 35 copies of that whole table, only 5 were
right, and 12 had the real chip's table in all 8 cells. So the agent also has it read each row by itself, where nothing shows
what to expect. With that, the table was right in 4 of 4 runs.

## What isn't shown yet

- **Only one table from a real datasheet has been tested**, and only as a clean screenshot. We don't know yet how well Nemotron
  copies a scanned or photographed page.
- **The agent reads tables, not timing diagrams.** For a circuit with memory, you write the contract by hand.
- **The circuits are small.** Without memory, a circuit can have at most 20 input bits. The two examples with memory store eight
  entries each.
- **A proof covers only what the contract says**, so a person still has to check the contract.
- **For a simple table, the proof is a second check.** Answer keys that Nemotron wrote without a proof were right in 29 of 30 runs
  there. For the LS181 all five failed. No test can try every sequence of inputs, so circuits with memory need the proof most.
- AnTT is a research preview.

## What is here

| Folder | What it has |
|---|---|
| [`testbench-agent/`](testbench-agent/) | The agent, the replay, nineteen example circuits with contracts and planted bugs, and two DE2-115 board projects |
| [`march-test/`](march-test/) | RAM tests that Nemotron designs, the proof of what they catch, and a DE2-115 board project |
| [`nemotron-starter/`](nemotron-starter/) | A small web app that asks Nemotron about an image or a PDF page, with one example tool |

The calculator's circuits come from an earlier project,
[rattle-couplet-fpga](https://github.com/bofadesium/rattle-couplet-fpga). Everything else was made for the
[Nebius AI Builder Hackathon](https://nebiusaibuilderhackathon.devpost.com).

## Tests

None of them needs a key. Set up `testbench-agent` and `nemotron-starter` first. The RAM tests need the proof checker. Without
it, some of the agent's tests are skipped.

```sh
. testbench-agent/.venv/bin/activate
(cd testbench-agent && python3 -m unittest)
(cd march-test && python3 -m unittest)
(cd nemotron-starter && .venv/bin/python -m unittest discover tests)
```

## License

Apache 2.0. See [LICENSE](LICENSE).
