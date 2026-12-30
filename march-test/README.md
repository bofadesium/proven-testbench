# March tests with a proof

A march test checks a RAM: it sweeps through all addresses, and writes and reads each cell on the way. NVIDIA Nemotron 3.5
Super VL, on Nebius Token Factory, designs such tests here. AnTT, the proof checker of Anthropic's
[Rattle](https://github.com/anthropics/rattle) language, decides which kinds of fault each one catches, for a memory of any size.

| Part | Who wrote it | What is known about it |
|---|---|---|
| What each kind of fault does, `proof/src/Contract.antt` | Claude | A person has to agree with it |
| The rule that decides whether a test catches a fault, `proof/src/Decide.antt` | Claude | **Proven** right by AnTT for every test, every fault between two cells, and any size |
| The tests | Nemotron, and the literature | **Proven** to catch or to overlook each kind of fault |
| The circuit that runs a test, and the memory with planted faults, `rtl` | Claude | **Tested** in simulation, not proven |

## What the proof says

A fault concerns two cells, the aggressor and the victim. `Contract.antt` has 14 kinds, such as "when the aggressor changes from 0
to 1, the victim becomes 0". With their variants for 0 and 1 they are 33 faults.

- **Caught** means: in a memory of any size, with the two cells at any two addresses and any bits at power-up, a read comes out
  wrong (`catches_right`).
- **Overlooked** means: for one order of the two addresses and some bits at power-up, no read ever comes out wrong, again in a
  memory of any size (`overlooks_right`).
- A memory without a fault passes (`passes_right`).

The idea behind it: the steps at all other addresses change neither of the two cells. So it is enough to work out what happens
to two cells, for both orders and all bits, and AnTT proves that nothing gets lost by that.

**What it doesn't cover:** kinds of fault that aren't in the list, two faults at once, faults between three or more cells, cells that
lose their bit over time, faults that depend on speed, and faults between the bits of one word. The cells here hold one bit each.

## Results

Measured on 2026-12-27. In brackets: the number of steps, which is how often a test goes to each address.

```
Fault                   MATS+ (5)  MATS++ (6)  March X (6)  March Y (8)  March C- (10)  March SS (22)  Nemotron, basic (10)  Nemotron, full (22)
memory without a fault  passes     passes      passes       passes       passes         passes         passes                passes
 1 stuck_at             all        all         all          all          all            all            all                   all
 2 no_change_to         1 of 2     all         all          all          all            all            all                   all
 3 wrong_cell           all        all         all          all          all            all            all                   all
 4 both_cells_and       all        all         all          all          all            all            all                   all
 5 both_cells_or        all        all         all          all          all            all            all                   all
 6 change_flips         1 of 2     1 of 2      all          all          all            all            all                   all
 7 change_sets          -          -           -            -            all            all            all                   all
 8 held_while           2 of 4     2 of 4      2 of 4       2 of 4       all            all            all                   all
 9 read_flips           all        all         all          all          all            all            all                   all
10 read_flips_later     -          -           -            all          -              all            -                     all
11 read_wrong           all        all         all          all          all            all            all                   all
12 rewrite_flips        -          -           -            -            -              all            -                     all
13 read_sets            -          -           -            -            all            all            all                   all
14 rewrite_sets         -          -           -            -            -              all            -                     all
```

"1 of 2" means that the test catches one of the two variants. The first six tests are from the
literature. [March SS](https://repository.tudelft.nl/record/uuid:674d7936-df16-490a-bbb8-bb7a81c52ecd) was made for all simple static
faults, and here too it catches everything.

**Nemotron designed a proven test for all 14 kinds.** It has 22 steps, as many as March SS, and it isn't the same test:
`up(w0) up(r0,w0,r0,w1,r1) down(r1,w1,r1,w0,r0) down(r0,w0,r0,w1,r1) up(r1,w1,r1,w0,r0) up(r0)`. We don't know whether a
shorter one exists.

| Goal | Runs that ended with a proven test | Answers until the first proven one | Steps of the shortest one in each run |
|---|---|---|---|
| The first 8 kinds | 10 of 10 | 1 to 6 | 10 to 31 |
| All 14 kinds | 5 of 10 | 4 to 14 | 22 to 32 |

Each goal had two batches of five runs, with up to 15 answers in a run. In the second batch, Nemotron had six more answers after its first
proven test to find a shorter one. The feedback matters: in a plain chat of up to 8 answers, which only named the overlooked
faults, 5 of 5 runs solved the first goal and none of 5 the second. All 30 runs together cost $3.36.

**The simulation agrees with the proof.** Verilator ran the eight tests on the circuit 466,560 times, on 16 cells with
the fault at every pair of addresses and on 4,096 cells at random ones. Every run ended as AnTT says, whether the fault was
caught or overlooked.

**The proof checker does refuse.** When a claim is changed to say that MATS+ catches a cell that can't change to 0, or that it overlooks a
stuck cell, AnTT rejects it. `test_march.py` tries both.

## Run it

Set up [`testbench-agent`](../testbench-agent/README.md#set-up) first, with the proof checker. The commands here use its Python
environment, which has Verilator, and its AnTT.

```sh
. testbench-agent/.venv/bin/activate
cd march-test
python3 check.py                                      # proves and simulates all tests of the table, without a model
python3 check.py "up(w0) up(r0,w1) down(r1,w0,r0)"    # judges your own test
python3 ../testbench-agent/replay.py ram              # judges Nemotron's answers in one of its runs again, one by one
python3 -m unittest
```

To have Nemotron design tests again, put your key in `testbench-agent/.env`:

```sh
python3 ask_nemotron.py basic    # the first 8 kinds of fault
python3 ask_nemotron.py full     # all 14
```

Each request has the best test so far, the faults that AnTT says it overlooks, and what one of them does step by step.

## Files

| File | What it does |
|---|---|
| `proof/src` | What a march test and each fault are, the decision, and the proof |
| `proven/` | The theorems about Nemotron's tests, as AnTT has accepted them |
| `march.py` | The notation for tests, and the list of faults |
| `prover.py` | Asks AnTT, and turns every answer into a theorem that AnTT has to accept |
| `ask_nemotron.py`, `nemotron_*.json` | Has Nemotron design tests, and every answer that it gave |
| `rtl/`, `simulate.py` | The circuit, and running it in Verilator |
| `check.py` | All of it except Nemotron |
| [`board/`](board/README.md) | The demonstration for a DE2-115 board, not tried on a board yet |
