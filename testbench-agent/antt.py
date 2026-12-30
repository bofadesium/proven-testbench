"""Has AnTT, the proof checker of the Rattle language, accept or refuse a model of a circuit.

Contract.antt comes from the rules that a person approved. Model.antt is what Nemotron wrote. Check.antt states once more,
out of the model's reach, that the model meets the contract, and holds the answer key. Words.antt gives the language an
if-then-else, so that a long list of cases needs no nested parentheses.
"""
import atexit
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from clauses import Clauses, spelled
from rules import Contract, Port

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
SECONDS = 120  # for one check
PART = 2 ** 15  # the entries of an answer key that AnTT prints at a time. It can't print a much longer list
LIBRARY = {  # the names that a contract or a model may need, and where they come from
    "Prim.Native.Nat": "bit_and bit_or bit_xor max min shift_left shift_right suc zero ℕ ◌%◌ ◌*◌ ◌+◌ ◌-◌ ◌/◌ ◌<◌ ◌^◌ ◌≤◌",
    "native.Bits": "bit_and-le_left bit_or-lt-two-pow bit_xor-lt-two-pow",
    "native.Bool": "eqb leb ltb",
    "std.Bool": "Bool cond false not true ◌&&◌ ◌||◌",
    "std.List": "List [] ◌∷◌",
    "std.Logic": "inl inr ◌↔◌ ◌≢◌ ◌⊎◌",
    "std.Path": "ap refl sym ◌∙◌ ◌≡◌",
    "circuit.Words": "bit if◌then◌else◌",
}
WORDS = """from Prim.Native.Nat use ℕ
from std.Bool use Bool, cond

-- the number of a single bit
abbrev pub bit : Bool → ℕ
bit c = cond c 1 0

infixr 0 if◌then◌else◌
abbrev pub if◌then◌else◌ : {A : Type 0} → Bool → A → A → A
if c then x else y = cond c x y
"""


@dataclass
class Verdict:
    proven: bool
    output: str


def home() -> Path:
    """A folder with the checker as `antt` and its library as `lib`. The README says how to get them."""
    return Path(os.environ.get("ANTT_HOME", HERE / "tools" / "antt")).resolve()


def run(folder: Path, *arguments: str) -> subprocess.CompletedProcess:
    if not (home() / "antt").is_file():
        raise SystemExit(f"There is no proof checker at {home() / 'antt'}. The README says how to get it.")
    return subprocess.run([home() / "antt", *arguments], cwd=folder, capture_output=True, text=True, timeout=SECONDS,
                          env={**os.environ, "ANTT_CACHE_DIR": str(BUILD / "antt-cache")})


def workplace(name: str) -> Path:
    """The folder for a project's files. Each process has its own, so that two agents never check each other's files."""
    folder = BUILD / f"{name}-{os.getpid()}"
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    return folder


def imports(text: str) -> str:
    """The lines that bring in every library name that a text uses. Each ◌ in a name is the place of an argument."""
    words, lines = set(re.split(r"[\s(){},;.]+", re.sub(r"--.*", "", text))), []
    for module, known in LIBRARY.items():
        used = [name for name in known.split() if words.issuperset(filter(None, name.split("◌")))]
        if used:
            lines.append(f"from {module} use {', '.join(used)}\n")
    return "".join(lines)


# --- What the person approved, and what the model has to give --------------------------------------------

def type_of(port: Port) -> str:
    return "Bool" if port.bits == 1 else "ℕ"


def names(contract: Contract) -> str:
    return " ".join(spelled(port.name) for port in contract.inputs)


def outputs(contract: Contract) -> str:
    return " × ".join(type_of(port) for port in contract.outputs)


def signature(contract: Contract) -> str:
    """The type of the model: one argument for every input, and a tuple if there are several outputs."""
    return " → ".join([*(type_of(port) for port in contract.inputs),
                       f"({outputs(contract)})" if len(contract.outputs) > 1 else outputs(contract)])


def promise(contract: Contract) -> str:
    """That the model meets the contract for every input that fits its port."""
    inputs = " ".join(f"({spelled(port.name)} : {type_of(port)})" for port in contract.inputs)
    sizes = " → ".join(f"{spelled(port.name)} < {2 ** port.bits}" for port in contract.inputs if port.bits > 1)
    return f"{inputs} → {sizes + ' → ' if sizes else ''}Contract {names(contract)} (model {names(contract)})"


def contract_module(contract: Contract) -> str:
    clauses = Clauses(contract, "out")
    parts = [f"({clauses.rule(rule)})" for rule in contract.rules] + clauses.fits()
    comments = "".join(f"-- {number}. {rule.text}\n" for number, rule in enumerate(contract.rules, 1))
    text = ("abbrev pub Contract : "
            + " → ".join([*(type_of(port) for port in contract.inputs), f"({outputs(contract)})", "Type 0"])
            + f"\nContract {names(contract)} out =\n    " + "\n    × ".join(parts) + "\n")
    return f"{imports(text)}\n{comments}{text}"


def check_module(contract: Contract) -> str:
    """The promise once more, and the answer key: the model's outputs for every input, each as one number."""
    below, arguments = contract.input_bits(), []
    for port in contract.inputs:
        below -= port.bits
        part = f"{'index' if not below else f'index / {2 ** below}'} % {2 ** port.bits}"
        arguments.append(f"(eqb ({part}) 1)" if port.bits == 1 else f"({part})")
    word, many = "", len(contract.outputs) > 1
    for number, port in enumerate(contract.outputs):
        value = f"out.{number}" if many else "out"
        value = f"bit {value}" if port.bits == 1 else value
        word = f"({word}) * {2 ** port.bits} + {value}" if word else value
    text = f"""from circuit.Contract use Contract
from circuit.Model use model, model_right

proven : {promise(contract)}
proven = model_right

word : {f'({outputs(contract)})' if many else outputs(contract)} → ℕ
word out = {word}

entries : ℕ → ℕ → List ℕ
entries zero index = []
entries (suc more) index = word (model {' '.join(arguments)}) ∷ entries more (suc index)

"""
    size = min(2 ** contract.input_bits(), PART)
    text += "\n".join(f"key-{part} : List ℕ\nkey-{part} = entries {size} {part * size}\n"
                      for part in range(2 ** contract.input_bits() // size))
    return imports(text) + text


def check_project(name: str, modules: dict[str, str]) -> Verdict:
    """Accepts only if every module checks, with no axiom and no hole."""
    folder = workplace(name)
    shutil.rmtree(folder, ignore_errors=True)  # AnTT refuses a project with files that belong to none of its modules
    (folder / "src").mkdir(parents=True)
    library = home() / "lib"
    (folder / "antt-project.json").write_text(json.dumps({
        "name": "circuit", "mounts": {"std": str(library), "native": str(library / "native")}, "native-extensions": ["nat"]}))
    modules = {"Words": WORDS, **modules}
    modules["Lib"] = "".join(f"pub mod {module}\n" for module in modules)
    for module, text in modules.items():
        (folder / "src" / f"{module}.antt").write_text(text)
    try:
        done = run(folder, "check", "src")
    except subprocess.TimeoutExpired:
        return Verdict(False, f"The check took more than {SECONDS} seconds.")
    return Verdict(done.returncode == 0, done.stdout + done.stderr)


def prove(contract: Contract, model: str) -> Verdict:
    """Whether a model checks, together with its proof that it meets the contract."""
    return check_project(contract.name, {"Contract": contract_module(contract), "Model": model, "Check": check_module(contract)})


def answer_key(contract: Contract) -> list[int]:
    """Has AnTT work out the proven model for every input."""
    def entries(part: int) -> list[int]:
        done = run(workplace(contract.name), "nf", "--whole", "src/Check.antt", f"key-{part}")
        if done.returncode:
            raise RuntimeError(f"AnTT didn't work out the key:\n{done.stderr}")
        return [int(number) for number in re.findall(r"\d+", done.stdout)]

    with ThreadPoolExecutor(4) as pool:
        parts = pool.map(entries, range(max(2 ** contract.input_bits() // PART, 1)))
        return [entry for part in parts for entry in part]
