# Testbench agent with a proven answer key

This agent tests a SystemVerilog circuit against the function table in its datasheet.

1. NVIDIA Nemotron 3.5 Super VL, on Nebius Token Factory, copies the table from a picture. It makes five copies, and the
   agent takes the most common reading of every cell.
2. You compare the copy with the picture and approve it. The approved table is the contract.
3. Nemotron writes a model of the circuit in AnTT, the proof language of Anthropic's
   [Rattle](https://github.com/anthropics/rattle). AnTT accepts the model only with a proof that it meets the contract for
   every input. A refusal goes back to Nemotron.
4. AnTT works out the answer key from the proven model. Verilator runs the circuit on every input, and the agent reports
   how many are wrong and the first one.

So you check a short table. You don't have to trust any code that a model wrote.

## Example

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

## Set up

You need x86-64 Linux, or WSL2 on Windows. These steps were tested on Ubuntu 22.04.

```sh
sudo apt install python3-venv g++ make perl git
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt        # also installs Verilator 5, because Ubuntu 22.04 only has version 4
./get_antt.sh                          # builds the proof checker, which needs Rust and takes about 17 minutes on 4 cores
```

If you have Rattle's source code already, use `./get_antt.sh /path/to/rattle`. It takes the proof checker from there if
Rattle was built, and otherwise builds only the proof checker. The full Rattle compiler isn't needed.

Try it without an API key. This checks a saved model against the saved contract, and tests both ALUs:

```sh
python3 agent.py designs/lab9ALU/lab9ALU.sv designs/lab9ALU/fixed.sv \
    --contract designs/lab9ALU/contract.json --model designs/lab9ALU/model.antt
```

To let Nemotron do the work, put `NEBIUS_API_KEY=...` in a file named `.env`, with a key from
[Token Factory](https://tokenfactory.nebius.com). Then run the example above. It takes about a minute and costs about 4 cents.

## Use it for your own circuit

```sh
python3 agent.py CIRCUIT.sv --table TABLE.png
```

It shows the table that it read and asks for your approval. If a cell is wrong, say no, correct `out/NAME/contract.json`,
and pass that file with `--contract`. Afterwards `out/NAME` has the contract, the proven model, the answer key and a
testbench.

The circuit has to be combinational, with at most 20 input bits. Comments beside the ports help Nemotron match them with
the picture. It never sees the rest of the circuit.

## Results

Measured on 2026-12-26 with `nvidia/Nemotron-3.5-Super-VL`:

| Step | Result |
|---|---|
| Copying a table | Right for all six simple circuits after the vote. 31 of 33 single copies had no mistake |
| Copying the LS181 table, with 48 functions | Wrong in all 5 copies: small bars over letters are misread. Its contract here was corrected by hand |
| Writing a model that AnTT proves | 24 of 24 runs over eight circuits, 22 of them on the first try |
| Finding bugs with the proven keys | 49 of 49 over seven circuits, and no false alarm |

`compare.py` measures the last line. As a baseline, it also asks Nemotron for ordinary answer keys: Python programs written
straight from the same picture. In that run 29 of 30 ordinary keys for the simple circuits were right. For the LS181 four
of five were wrong and would have reported a correct circuit as broken, and the fifth program crashed.

## What the proof covers

- The proof shows that the answer key follows the contract. It can't show that the contract says what the datasheet means,
  which is why you approve it.
- For a small table, the agent can also work the contract out for every input, and it checks the proven key against that.
  The proof matters more for circuits with too many inputs to try, which the agent can't test yet.
- AnTT is a research preview.
- The tables in `designs/` are drawings by `draw_tables.py`. They are not copies of a manufacturer's page.

## Files

| File | What it does |
|---|---|
| `agent.py` | The command line, and the four steps above |
| `read_table.py`, `table.py` | Copying a table, comparing copies, and turning a table into rules |
| `rules.py` | The contract's rules: SystemVerilog expressions, and checks that they cover every input and never disagree |
| `clauses.py`, `antt.py`, `write_model.py` | The rules in AnTT, running the proof checker, and asking Nemotron for a model |
| `simulate.py` | The testbench, and running it in Verilator |
| `plain_key.py`, `bugs.py`, `compare.py` | The baseline, the planted bugs, and the comparison |
| `designs/` | Eight circuits with their tables, approved contracts, proven models and bugs |
| `board/de2_115/`, `designs/lab9ALU/board/` | The decoder and the ALU on a DE2-115 board, each beside its answer key |

`python3 -m unittest` runs the tests without calling a model.
