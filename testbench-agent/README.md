# Testbench agent with a proven answer key

This agent tests a SystemVerilog circuit against a contract that you approve. Whatever the model says about the circuit has
to pass a proof checker or a simulator before the agent believes it.

**A circuit without memory**, such as a decoder or an ALU. The contract is the function table in its datasheet.

1. NVIDIA Nemotron 3.5 Super VL, on Nebius Token Factory, copies the table from a picture. It makes five copies of the whole
   table, and also reads each row and each formula by itself. The agent takes the most common reading of every cell, but what
   was read by itself counts more.
2. You compare the table with the picture and approve it. The agent marks each cell that wasn't always read in the same way.
3. Nemotron writes a model of the circuit in AnTT, the proof language of Anthropic's
   [Rattle](https://github.com/anthropics/rattle). AnTT accepts the model only with a proof that it meets the contract for
   every input. A refusal goes back to Nemotron.
4. AnTT works out the answer key from the proven model. Verilator runs the circuit on every input, and the agent reports
   how many are wrong and the first one.

**A circuit with memory**, such as a queue. The contract says what the outputs have to be, given what happened since the
last reset.

1. Verilator runs the circuit on 2,000 random sequences of inputs. If one of them breaks the contract, the agent makes it as
   short as it can and shows it to you.
2. If they all pass, Nemotron reads the circuit. It can finish in two ways: with facts about the registers from which AnTT
   proves the circuit right for every sequence of inputs, or with a sequence on which Verilator shows that it is wrong.

So you check a short contract. You don't have to trust any code that a model wrote.

## Examples

`designs/lab9ALU` has the ALU of a small calculator. Its overflow light has a real bug, and `fixed.sv` is the corrected
version.

```
$ python3 agent.py designs/lab9ALU/lab9ALU.sv designs/lab9ALU/fixed.sv --table designs/lab9ALU/table.png
...
model 1: proved
lab9ALU.sv: 8,192 of 32,768 cases fail, first at A=0, B=1, operation=1: expected overflow=0, result=63, got overflow=1, result=63
fixed.sv: all 32,768 cases pass
```

0 - 1 is -1, which fits in 6 bits, but the circuit lights the overflow light.

`designs/lab9Queue` has the memory of the same calculator, which stores up to eight entries and reads them again in order.
The digits have to keep the entry that was read last, but when the memory gets full, they jump to the newest one.

```
$ python3 agent.py designs/lab9Queue/lab9Queue.sv designs/lab9Queue/fixed.sv --contract designs/lab9Queue/contract.json
...
lab9Queue.sv: 1,288 of 2,000 random sequences fail. This is the shortest one that was found:
step  write  press  data_in  data_out  full  empty
   1      1      1        1         -     0      1
   2      1      1        0         -     0      0
   3      0      1        0         -     0      0
4-10      1      1        0         1     0      0
  11      0      0        0         0     1      0
At step 11, data_out has to be 1.

fixed.sv: all 2,000 random sequences of 100 steps pass
AnTT's copy of the circuit does the same as the simulation
answer 1: 7 facts proven, 1 false in a simulation, 1 without a proof
answer 2: 9 facts proven, and the outputs are right
fixed.sv: proven right for every sequence of inputs, from the 9 facts that nvidia/Nemotron-3.5-Super-VL found for $0.013
```

[Its page](designs/lab9Queue/README.md) has the steps that show this bug on a DE2-115 board.

`designs/fifo8` has a queue of eight bytes, and a version of it that drops its bytes after 256 clock edges without a read.
The random test never waits that long.

```
$ python3 agent.py designs/fifo8/fifo8.sv designs/fifo8/fifo8_buggy.sv --contract designs/fifo8/contract.json
...
fifo8.sv: all 2,000 random sequences of 100 steps pass
AnTT's copy of the circuit does the same as the simulation
answer 1: 5 facts proven, and the outputs are right
fifo8.sv: proven right for every sequence of inputs, from the 5 facts that nvidia/Nemotron-3.5-Super-VL found for $0.004

fifo8_buggy.sv: all 2,000 random sequences of 100 steps pass
AnTT's copy of the circuit does the same as the simulation
nvidia/Nemotron-3.5-Super-VL found inputs that break the contract, for $0.002. The simulation confirms it:
 edge  wr_en  wr_data  rd_en  rd_data  full  empty
    1      1        0      0        -     0      1
2-256      0        0      0        0     0      0
  257      0        0      0        -     0      1
At edge 257, empty has to be 0.
```

## Set up

You need x86-64 Linux, or WSL2 on Windows. These steps were tested on Ubuntu 22.04.

```sh
sudo apt update && sudo apt install python3-venv g++ make perl git curl
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # also installs Verilator 5 and Yosys
./get_antt.sh                          # builds the proof checker: needs Rust (https://rustup.rs) and about 5 minutes
```

If you have Rattle's source code already, use `./get_antt.sh /path/to/rattle`. It takes the proof checker from there if
Rattle was built, and otherwise builds only the proof checker. The full Rattle compiler isn't needed.

Try it without an API key. `python3 replay.py` shows what the agent did in live runs, from [recorded answers](recorded/README.md)
of Nemotron. No model is called, but AnTT checks the recorded models again, and Verilator runs the circuits. The next commands use a
saved model and saved facts, and have them proven again:

```sh
python3 agent.py designs/lab9ALU/lab9ALU.sv designs/lab9ALU/fixed.sv \
    --contract designs/lab9ALU/contract.json --model designs/lab9ALU/model.antt
python3 agent.py designs/fifo8/fifo8.sv --contract designs/fifo8/contract.json --facts designs/fifo8/facts.antt
```

To let Nemotron do the work, put `NEBIUS_API_KEY=...` in a file named `.env`, with a key from
[Token Factory](https://tokenfactory.nebius.com). Then run the examples above. Each takes one to two minutes. The first
costs about 4 cents, and the others 1 to 3 cents.

## Use it for your own circuit

The module's header has to declare the ports, as in `module gate (input logic [3:0] a, output logic y);`, and can't have
parameters. Afterwards `out/NAME` has the contract, a testbench, what was proven, and any failing sequence.

### Without memory

```sh
python3 agent.py CIRCUIT.sv --table TABLE.png
```

It shows the table that it read and asks for your approval. Below each heading is what the column stands for, such as `sel[1:0]`,
whose highest bit comes first. A question mark follows a cell that wasn't always read in the same way, and the number of a row
that couldn't be compared with the picture. The lines below the table say what was read there. They also name what is missing: a
line or a column of the picture that isn't in the table, an input that the table doesn't mention, and a row that no input meets.
If something is wrong, say no, correct `out/NAME/contract.json`, and pass that file with `--contract`.

The agent tries every input in two different orders, and with up to 8 input bits also every input after every other one. Undefined
values are 0, then 1, then random in 16 runs. So a circuit fails if an output that the contract gives is undefined, or if a latch
holds an old value that shows. The agent also warns about a latch, a register or a loop that the test doesn't notice.

The circuit can have at most 20 input bits. Comments beside the ports help Nemotron match them with the picture. It never
sees the rest of the circuit.

### With memory

Write the contract yourself, as a JSON file. This one is for the queue:

```json
{
 "clock": "clk",
 "reset": "rst",
 "counts": {"writes": "wr_en && !full", "reads": "rd_en && !empty"},
 "lists": {"written": {"at": "writes", "word": "wr_data"}},
 "rules": [
  {"then": {"full": "writes - reads == 8", "empty": "writes == reads"}},
  {"when": "!empty", "then": {"rd_data": "written[reads]"}}
 ]
}
```

- A count goes up at each clock edge at which its condition holds. A list takes in a word at each of those edges.
- The rules say what the outputs have to be before each clock edge. Without a rule that applies, an output can be anything.
- For a reset that is active low, write `!rst_n`.
- If the circuit takes four clock edges for each thing that it does, add `"clocks_per_step": 4`. The inputs then stay the same
  for four edges, except those that you list, as in `"pulses": ["press"]`. They are only on at the first one.
- `python3 agent.py CIRCUIT.sv --contract CONTRACT.json --unproven` only runs the random test, without a proof.
- If a clocked block sets a register with `=` and another one reads it, a simulation can differ from the hardware. The agent
  names the lines, and tests the circuit as Yosys builds it.

- An output can't be compared with itself, a number has to fit its output, and an unknown key is an error.
- A warning names each rule that never applied in the random test. A circuit that never answers keeps every promise about its
  answers, and a proof would accept it too. Another warning says if an output is too narrow for what it has to count.

The circuit needs one clock and a reset. If it has something that the agent can't translate for the proof, the agent says so
and runs only the random test.

### What a pass means

- **The hardware counts too.** The agent tests the source and also the netlist that Yosys builds from it. So a circuit fails if
  it is right only in a simulator, for example because of an `` `ifdef ``. It also fails if nothing drives an output, or if two
  parts drive the same wire. A warning says if Yosys can't build the circuit, if the circuit uses something that only a
  simulator has, such as `$random`, or if it has other code for a macro that the test didn't set.
- **Every version needs the same ports.** A version with a wider, narrower, missing or additional port isn't tested, and doesn't
  count as passed. A copied table's `contract.json` also lists the `ports` that it was approved for. You can add
  `"ports": {"a": 4, "y": 1}` to a contract of your own, with the number of bits of each port.
- **A contract says what it shows.** The agent refuses one that it could only guess at. Examples are a column without a signal
  or a condition, a number that doesn't fit, a misspelled key, and `01` with the meaning `2'b10`.
- **For scripts:** the exit status is 0 only if every circuit passed, and was proven unless you used `--unproven`.
- **What can still get past the random test:** a bug that needs a rare word or a long wait. Only the proof covers that.

`test_tricks.py` has the wrong circuits and contracts that used to get a pass.

## Results

Measured on 2026-12-26 with `nvidia/Nemotron-3.5-Super-VL`, and the copying on 2026-12-28 and 29:

| Step | Result |
|---|---|
| Copying a table | Right in 18 of 18 runs, over six simple circuits and 12 changed versions of their tables |
| Copying TI's table of the SN74HC138 from a screenshot | All 154 cells right in 4 of 4 runs |
| Copying the same table with 8 changed cells | Right in 4 of 4 runs |
| Copying the LS181 table, with 48 functions (2026-12-29) | Right in 7 of 10 runs, two of them after four rows had exchanged their outputs. The other three had 1, 1 and 4 wrong formulas, each with a question mark. Before the agent read each formula by itself, no run was right |
| Writing a model that AnTT proves | 24 of 24 runs over eight circuits, 22 of them on the first try |
| Finding bugs with the proven keys | 49 of 49 over seven circuits, and no false alarm |
| Random test of the queue with ten planted bugs | Finds nine. Its shortest failing sequences have 1 to 18 clock edges |
| Finding the tenth bug, which needs 257 clock edges | Nemotron finds it in 5 of 5 runs, and the simulation confirms it |
| Proving the correct queue | 5 of 5 runs, for less than 1 cent each |
| Random test of the calculator's memory with its own bug and seven planted ones | Finds all eight. Its shortest failing sequences have 1 to 31 steps |
| Proving the corrected memory | 5 of 5 runs, for 1 to 3 cents each |

`compare_reading.py --exchanges 2` measures the copying of the tables in `designs/`, and `compare.py` makes the last six
measurements. For the circuits with a table, it also asks Nemotron for ordinary answer keys as a baseline: Python programs
written straight from the same picture. 29 of 30 such keys for the simple circuits were right. For the LS181 four of five were
wrong and would have reported a correct circuit as broken, and the fifth program crashed.

### Compared with ordinary tests from the same model

`compare_tests.py` has Nemotron test a circuit in three ways, each from the same picture and with nobody helping. The agent copies
the table and proves a model, but no person corrects the table. An ordinary answer key is a Python program, which is compared with
the circuit on every input. An ordinary testbench is written in SystemVerilog, and errors of the compiler go back up to twice.

A test is only usable if it passes the correct circuit. Measured on 2026-12-29 over 16 circuits, nine of them new.

These runs used the agent as it was before it [read each formula by itself](#why-it-reads-each-formula-by-itself), and before it tried
every input in two orders. They haven't been repeated since. In them, the agent always got the LS181 wrong. The agent as it is
now copied that table right in 7 of 10 other runs.

| | Agent | Ordinary key | Ordinary testbench |
|---|---|---|---|
| Usable tests, 14 circuits | **42 of 42** | 127 of 140 | 115 of 140 |
| Usable tests, parity generator | 0 of 3 | **10 of 10** | **10 of 10** |
| Usable tests, LS181 | 0 of 3 | 0 of 10 | 0 of 10 |
| Bugs that the usable tests miss | none | none | 90 of 2,701 |
| Right keys for a changed table, on the same 28 pictures (14 circuits) | **28 of 28** | 19 of 28 | not measured |
| Cost of a test | $0.042 | $0.003 | $0.004 |

- **A changed table is where the agent wins.** Two pairs of rows exchange their outputs, so the page differs from the usual
  part. For five changed versions of each of 15 tables, 27 of 75 ordinary keys were wrong, and 8 of those were exactly right for the
  unchanged part. More keys don't help much: a vote of three was right for 9 of 14 changed tables.
- **For a table as it usually is, the agent isn't worth its price.** The vote of five ordinary keys was right in 29 of 32 cases, for
  a third of the cost. Two of the three wrong votes are for the LS181.
- **The agent can't use the parity generator's table**, where a row says "0, 2, 4, 6, 8" inputs are high. It gives up with an error.
- **It never gave a wrong key without a warning.** It got the LS181 wrong in all five runs, two of them with a changed table. Each
  time, correcting only the cells and rows with a question mark makes the contract right.
- **An ordinary testbench fails more often.** 25 of 160 reported a correct circuit as broken, and 10 stopped or ran without an end. None
  of those that tried every input missed a bug.
- **Circuits with memory are the hardest for a testbench.** From the same contract that the agent uses, 7 of 10 testbenches for the
  queue of eight bytes were usable, and they found 52 of 70 bugs. For the calculator's memory it was 4 of 10, and 12 of 32 bugs.
  None found the bug that needs 257 clock edges.

A right key finds every bug, because it is compared on every input, so the first rows matter most. The bugs are seven or so per
circuit that we planted, and up to 20 more that `mutants.py` made by changing one sign or bit. We drew all the tables ourselves and made
up the changes. The agent had 3 runs per circuit and the others 10. `measured/compare_tests.jsonl` has every answer, and
`python3 compare_tests.py --summary` counts them again without a key.

### Why it reads each row by itself

When Nemotron sees a whole table, it may write down what it expects instead of what is there. To measure that, we changed 8
cells in a screenshot of the function table in TI's
[SN74HC138 datasheet](https://www.ti.com/lit/ds/symlink/sn74hc138.pdf). The screenshot isn't in this repository.

- Of 35 copies of the whole changed table, 5 were right. 12 had the real chip's table in all 8 cells.
- The vote of five copies was wrong in 5 of 5 runs. In two of them it was the real chip's table, so a correct decoder would pass
  on a page that it doesn't match.
- A row by itself doesn't show what to expect. Since the agent reads the rows as well, the table was right in 4 of 4 runs, and
  the decoder failed as it should.

It isn't only the chip's name that does this. In our own drawing of this table, without the name and with the same cells
changed, 3 of 8 copies had old values too. In the 12 other changed drawings, it was 2 of 60 copies.

### Why it reads each formula by itself

In the LS181's table, a short bar over one letter decides between A AND NOT B and NOT (A AND B). In the whole table, and also in
a row by itself, Nemotron often misread it: before this step, 2 to 24 of the 112 cells were wrong in each of 17 runs.

- **Reading:** the agent cuts out each cell that has more than one sign, enlarges it, and moves a letter with a bar away from
  its neighbours. Then 323 of 324 readings were right, over the LS181's formulas in four fonts and sizes. In the full runs, all
  112 cells were copied right in 13 of 14.
- **Meaning:** the notes below the table say that + means OR, but many copies took it for plus. So if a formula is in doubt,
  the agent also asks five times only for what the texts mean. If four answers agree, that counts. Three are enough if most
  copies say the same. The last wrong formulas in the results above are of this kind, or a bar that was misread again.

The six simpler tables stayed right in 16 of 16 runs with this step, nine of them with exchanged rows.

### Why it works out examples

Nemotron is better at an example than at a formula. The subtraction of the LS381 depends on a carry, and about half of the
copies had a wrong formula for it. But when it was asked for the result with certain numbers, it was right 24 of 24 times. So
where the copies understand the same text in different ways, and asking for the meaning doesn't settle it, the agent asks for the
output on inputs that tell the formulas apart, and takes the formula that fits.

## What the proof covers

- The proof shows that the answer key, or the circuit with memory, follows the contract. It can't show that the contract says
  what you mean, which is why you approve it.
- For a small table, the agent can also work the contract out for every input, and it checks the proven key against that.
  The proof matters most for circuits with memory, because no test can try every sequence of inputs.
- The proof for a circuit with memory is about a translation of it, which Yosys and `netlist.py` make. Before each proof,
  AnTT works out the translated circuit on two simulated runs of 40 steps, and it has to do the same as in Verilator. If they
  can't be compared, the verdict says so. A mistake in the translation that only shows for a rare word could get past that.
- That proof starts from any values in the registers. It covers one reset, and any inputs after it.
- AnTT is a research preview.
- The tables in `designs/` are drawings by `draw_tables.py`. They are not copies of a manufacturer's page.

## Files

| File | What it does |
|---|---|
| `agent.py` | The command line, and the steps above |
| `read_table.py`, `row_check.py`, `cell_check.py`, `table.py` | Copying a table, comparing the copies with the single rows and formulas, and turning a table into rules |
| `rules.py` | The contract's rules: SystemVerilog expressions, and checks that they cover every input and never disagree |
| `clauses.py`, `antt.py`, `write_model.py` | The rules in AnTT, running the proof checker, and asking Nemotron for a model |
| `simulate.py` | The testbench for a circuit without memory, and running Verilator |
| `clocked.py`, `sequences.py` | The contract of a circuit with memory, and testing it on sequences of inputs |
| `netlist.py`, `invariant.py`, `facts.py` | Translating a circuit with memory to AnTT, asking Nemotron for facts, and trying each fact on a simulated run |
| `plain_key.py`, `plain_testbench.py` | The baselines: an ordinary answer key and an ordinary testbench |
| `bugs.py`, `mutants.py` | The bugs that we planted, and small ones that a program makes |
| `compare.py`, `compare_reading.py`, `compare_tests.py` | The measurements. `measured/` has the answers of the last one |
| `replay.py`, `recorded/` | Demonstrations without an API key, and the recorded answers that they use |
| `designs/` | The circuits with their contracts, proven models or facts, and bugs |
| `board/de2_115/`, `designs/lab9ALU/board/` | The decoder and the ALU on a DE2-115 board, each beside its answer key |
| `board/usb_check/` | Tries every switch setting on the real board, and compares it with the simulation |

`python3 -m unittest` runs the tests without calling a model. `test_tricks.py` has those that try to fool the agent, and
`test_boards.py` goes through every switch setting of the two boards.
