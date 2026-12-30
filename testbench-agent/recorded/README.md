# Recorded answers

`replay.py` reads these files, so that the agent can be tried without an API key. They are the unchanged output of three live runs
on 2026-12-29 with `nvidia/Nemotron-3.5-Super-VL` on Nebius Token Factory. The agent was at commit `ab16020`. Since then it has also
learned to read each formula of a table by itself, so a live run now asks a few more questions about a table.

| Folder | The run | What was recorded |
|---|---|---|
| `alu/` | `lab9ALU.sv` and `fixed.sv` with `--table designs/lab9ALU/table.png --yes` | Both answers with a model, word for word, in `attempts.json`. AnTT refused the first |
| `decoder/` | `dec138.sv` with `--table changed_table.png --yes`, our own drawing with four rows changed | The one answer with a model, word for word |
| `queue/` | `fifo8_buggy.sv` with the contract of `designs/fifo8` | The inputs that break the contract, in `fifo8_buggy-search.json` |

**What is missing.** The agent didn't save the answers in which Nemotron copied a table, only the table that came out of them
(`contract.json`) and how often the copies agreed (`contract.md`). It didn't save the words of the answer about the queue either,
only the inputs, after the agent had made them as short as it could. Nothing was filled in, and `replay.py` says so where it shows them.

With `--yes`, no person approved the two tables. `log.txt` is what each run printed.

The answers for the RAM test are in [`march-test/nemotron_full.json`](../../march-test/nemotron_full.json), each with its last 1,500
characters.
