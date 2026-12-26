# Proven testbench

An agent, still in development, that tests a digital circuit against an answer key whose correctness is
proved, not just generated. NVIDIA Nemotron 3.5 Super VL on [Nebius Token Factory](https://tokenfactory.nebius.com)
writes the answer key, [Rattle](https://github.com/anthropics/rattle) has to accept a proof that the key
meets a contract, and Verilator compares a SystemVerilog circuit with it.

A proof covers only what the contract says, so a person still has to read the contract.

## Status

As of 2026-12-26:

| Part | State |
|---|---|
| Adder circuit, planted bug and testbench | Run in Verilator 5.020 with a Python answer key, over all 65,536 inputs. The correct adder passes and the planted bug is caught |
| `testbench-agent/agent.py` | Its own logic passes 7 tests with a scripted model and compiler. This version has not been run end to end |
| Rattle proofs | Still being tested. No proven answer key yet |
| `nemotron-starter/` | Works with the real model on a sample receipt, as an image and as a PDF |

## What is here

| Folder | What it has |
|---|---|
| `testbench-agent/` | The agent, its simulator script, and the first design, an 8-bit saturating adder |
| `nemotron-starter/` | A small web app that asks Nemotron about an image or PDF page, with one example tool. `nemotron.py` has the model calls |

## Get a key

Join the [Nebius Builder Program](https://dev.nebius.com/builders), then create an API key at
[tokenfactory.nebius.com](https://tokenfactory.nebius.com). Never commit it. Git ignores `.env`.

## Run the starter app

You need Python 3.10 or newer.

Windows (PowerShell):

```powershell
cd nemotron-starter
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
.venv\Scripts\python app.py
```

Linux, WSL2 or macOS:

```sh
cd nemotron-starter
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
nano .env
.venv/bin/python app.py
```

Paste the key after `NEBIUS_API_KEY=` in `.env`. Then open <http://127.0.0.1:5000>, click
**Use the sample receipt** and click **Ask**. The receipt is made up, and its total is wrong on purpose:
the items add up to 31.25, and it says 33.25. A question about it cost about $0.0007 on 2026-12-26.

## Run the testbench agent

You need x86-64 Linux with AVX2, 16 GB of memory, Verilator 5,
[Bazelisk](https://bazel.build/install/bazelisk) installed as `bazel`, and `pip install openai`.

Clone Rattle and [build its compiler](https://github.com/anthropics/rattle/blob/main/rattle/README.md#building-from-source),
which takes hours. Then tell Bazel where the clone is:

```sh
cd testbench-agent
echo "common --override_module=rattle=/path/to/rattle/rattle" > rattle/user.bazelrc
```

These are the intended commands. They depend on the Rattle step that is still being tested.

```sh
# Check a saved answer, without a model
python3 agent.py sat_add --answer designs/sat_add/reference.md designs/sat_add/sat_add.sv designs/sat_add/sat_add_buggy.sv

# Ask the model
export NEBIUS_API_KEY=...
python3 agent.py sat_add --rattle /path/to/rattle --runs 5 designs/sat_add/sat_add.sv designs/sat_add/sat_add_buggy.sv
```

## Tests

Neither set needs a key.

```sh
(cd testbench-agent && python3 -m unittest)
(cd nemotron-starter && .venv/bin/python -m unittest discover tests)
```

## License

Apache 2.0. See [LICENSE](LICENSE).
