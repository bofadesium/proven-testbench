"""Asks a model on Nebius Token Factory for a proven reference model, then tests circuits against it.

A person owns the contract. The model writes only the function's body and its proof. Rattle accepts or
refuses the proof, and a refusal goes back to the model until one passes or the attempts run out.
"""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path

from simulate import simulate

HERE = Path(__file__).resolve().parent
DESIGNS = HERE / "designs"
WORKSPACE = HERE / "rattle"
RESULTS = HERE / "results"

MODEL = os.environ.get("NEBIUS_MODEL", "nvidia/Nemotron-3.5-Super-VL")
BASE_URL = os.environ.get("NEBIUS_BASE_URL", "https://api.tokenfactory.nebius.com/v1/")
PRICE_INPUT, PRICE_OUTPUT = 0.30, 0.90  # US dollars per million tokens, from Nebius's page on 2026-12-26
MAX_OUTPUT_TOKENS = 16384  # the model's reasoning and its answer share this
MAX_FEEDBACK = 8000  # characters of compiler output sent back to the model

PROOF_HEADER = """from RattleGenerated.Prelude use ThisTarget
mod proofs ⦃this_target : ThisTarget⦄ where

"""
DEFAULT_PROOF = "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n"

# Without these, counting braces is enough to show that the body stays inside its function.
BANNED = ["//", "/*", '"', "#", "ghost", "unsafe", "extern"]


class Rejected(Exception):
    """An answer that is refused before it reaches the compiler."""


def banned_words(name: str) -> list[str]:
    return BANNED + (DESIGNS / name / "banned.txt").read_text().split()


def parse(answer: str, banned: list[str]) -> tuple[str, str]:
    """Returns the body and the proof, and refuses an answer that could change the contract."""
    blocks = dict(re.findall(r"```(rattle|antt)[ \t]*\n(.*?)```", answer, re.S))
    if "rattle" not in blocks:
        raise Rejected("There is no ```rattle block with the function's body.")
    body, proof = blocks["rattle"].strip(), blocks.get("antt", DEFAULT_PROOF)
    for word in banned:
        if word in body:
            raise Rejected(f"The body may not contain {word!r}.")
    depth = 0
    for char in body:
        depth += (char == "{") - (char == "}")
        if depth < 0:
            break
    if depth:
        raise Rejected("The braces do not balance. Leave out the signature and the function's own braces.")
    if re.search(r"^\s*mod\s+proofs\b", proof, re.M):
        raise Rejected("Leave out the proof file's first two lines, since they are added for you.")
    return body, proof


def prove(name: str, body: str, proof: str) -> tuple[bool, str]:
    """Builds the program that prints the answer key. It builds only if every proof checks."""
    design, crate = DESIGNS / name, WORKSPACE / name
    files = {
        "src/lib.rt": f"{(design / 'contract.rt').read_text()}{{\n{body}\n}}\n",
        "specs/Lib.antt": (design / "spec.antt").read_text(),
        "proofs/Lib.antt": PROOF_HEADER + proof,
    }
    for path, text in files.items():
        (crate / path).parent.mkdir(parents=True, exist_ok=True)
        (crate / path).write_text(text)
    run = subprocess.run(["bazel", "build", "--noshow_progress", "--color=no", f"//{name}_key"],
                         cwd=WORKSPACE, capture_output=True, text=True)
    return run.returncode == 0, run.stderr


def write_key(name: str) -> Path:
    """Runs the proven program."""
    RESULTS.mkdir(exist_ok=True)
    key = RESULTS / f"{name}.key"
    with key.open("w") as out:
        subprocess.run([WORKSPACE / f"bazel-bin/{name}_key/{name}_key"], check=True, stdout=out)
    return key


def first_messages(name: str, manuals: list[str]) -> list[dict]:
    design = DESIGNS / name
    system = ("You write reference models in Rattle, a Rust-like language whose proofs are written in AnTT. "
              "Neither is Rust, Lean or Agda, so follow these manuals.\n\n" + "\n\n".join(manuals))
    user = f"""Specification:
{(design / "spec.md").read_text()}
The contract is fixed:
```
{(design / "contract.rt").read_text()}```
It uses this specs/Lib.antt, which is fixed too:
```
{(design / "spec.antt").read_text()}```
Answer with two fenced blocks.

A ```rattle block has only the statements inside the function, without its signature or outer braces.
It may not contain any of: {" ".join(banned_words(name))}

An ```antt block has proofs/Lib.antt without its first two lines, which are added for you.
Start with the line below, and add lemmas or answers only for goals that stay open.
{DEFAULT_PROOF}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def ask(client, messages: list[dict]) -> tuple[str, float]:
    """Returns the model's answer and its estimated cost in US dollars."""
    response = client.chat.completions.create(
        model=MODEL, messages=messages, max_tokens=MAX_OUTPUT_TOKENS, temperature=0.6, top_p=0.95)
    usage = response.usage
    cost = (usage.prompt_tokens * PRICE_INPUT + usage.completion_tokens * PRICE_OUTPUT) / 1e6
    return response.choices[0].message.content or "", cost


def run_once(client, name: str, manuals: list[str], attempts: int) -> dict:
    """One fresh conversation, which ends at the first proof that checks."""
    messages, log, cost = first_messages(name, manuals), [], 0.0
    for number in range(1, attempts + 1):
        answer, spent = ask(client, messages)
        cost += spent
        started = time.monotonic()
        try:
            proven, output = prove(name, *parse(answer, banned_words(name)))
        except Rejected as error:
            proven, output = False, str(error)
        log.append({"proven": proven, "check_seconds": round(time.monotonic() - started, 1),
                    "answer": answer, "output": output})
        print(f"  attempt {number}: {'proved' if proven else 'refused'}", flush=True)
        if proven:
            break
        messages += [
            {"role": "assistant", "content": answer},
            {"role": "user", "content": f"Refused:\n{output[-MAX_FEEDBACK:]}\n\nSend both blocks again, corrected."},
        ]
    return {"proven": log[-1]["proven"], "cost_usd": round(cost, 5), "attempts": log}


def ask_model(name: str, rattle: Path, runs: int, attempts: int) -> Path | None:
    """Repeats the test and saves every answer. Returns the answer key of the last run that proved."""
    from openai import OpenAI
    client = OpenAI(api_key=os.environ["NEBIUS_API_KEY"], base_url=BASE_URL)
    manuals = [(rattle / "skills" / manual / "SKILL.md").read_text() for manual in ("rattle", "antt")]
    done, key = [], None
    for number in range(1, runs + 1):
        print(f"run {number} of {runs}")
        done.append(run_once(client, name, manuals, attempts))
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / f"{name}.json").write_text(json.dumps({"model": MODEL, "runs": done}, indent=2))
        if done[-1]["proven"]:
            key = write_key(name)
    print(f"{sum(run['proven'] for run in done)} of {runs} runs proved, "
          f"about ${sum(run['cost_usd'] for run in done):.4f}")
    return key


def check_answer(name: str, path: Path) -> Path | None:
    """Checks a saved answer, without a model."""
    proven, output = prove(name, *parse(path.read_text(), banned_words(name)))
    print(f"{path.name}: {'proved' if proven else 'refused'}")
    if not proven:
        print(output)
    return write_key(name) if proven else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="a folder of designs/, such as sat_add")
    parser.add_argument("circuits", type=Path, nargs="*", help=".sv files to test against the proven answer key")
    parser.add_argument("--answer", type=Path, help="check this saved answer instead of asking the model")
    parser.add_argument("--rattle", type=Path, help="a clone of github.com/anthropics/rattle, for its manuals")
    parser.add_argument("--runs", type=int, default=1, help="fresh conversations with the model")
    parser.add_argument("--attempts", type=int, default=5, help="answers allowed in each run")
    args = parser.parse_args()
    if args.answer:
        key = check_answer(args.name, args.answer)
    elif args.rattle:
        key = ask_model(args.name, args.rattle, args.runs, args.attempts)
    else:
        parser.error("give --rattle to ask the model, or --answer to check a saved answer")
    if key is None:
        raise SystemExit("There is no proven answer key, so no circuit was tested.")
    for circuit in args.circuits:
        found = simulate(circuit, DESIGNS / args.name / f"{args.name}_tb.sv", key)
        first = f", first at {found['first']}" if found["first"] else ""
        print(f"{circuit.name}: {found['failures']} of {found['cases']} cases fail{first}")


if __name__ == "__main__":
    main()
