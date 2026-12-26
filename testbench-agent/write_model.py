"""Has Nemotron write a model of a contract, until AnTT accepts the proof that it meets the contract."""
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import antt
from rules import Contract
from token_factory import MODEL, Nemotron

TACTICS = ("grind_qf", "grind")  # AnTT looks for the proof itself, in these ways
MAX_FEEDBACK = 3000  # characters of the checker's output that go back to the model

PROMPT = """Write a function in AnTT, the proof language of Rattle. It has to meet this contract for every input:
```
{contract}```
The function is called model, and out is what it returns:
```
model : {signature}
model {names} = ...
```
What you need of the language:
- A number is a natural number, so subtraction stops at 0. To subtract b from a in 6 bits, write (a + (64 - b)) % 64.
- Cases are written as below. A line that continues a definition starts with a space.
  if eqb op 0 then a + b
  else if ltb a 8 && not (eqb op 1) then max a b
  else 0
- Tests are eqb a b (equal), ltb a b (a < b), leb a b (a ≤ b), not c, c && d, c || d. The signs ≡, < and ≤ are only for
  the contract, and can't be used in a function. true and false are Bools, not numbers: bit c is 1 if c is true, else 0.
- Arithmetic is a + b, a - b, a * b, a / b, a % b, min a b, max a b, bit_and a b, bit_or a b, bit_xor a b.
- Apply a function without commas: ltb (a + b) 64. Put parentheses around each argument that is more than one name or
  number, and spaces around each operator.
- Several outputs are a tuple, such as (true, a % 64). So if c then (true, 1) else (false, 0) is fine.
- You may define helper functions above model, each with its type on the line before:
  top : ℕ → Bool
  top w = leb 32 w

Reply with one ```antt block that has model and any helpers. The imports and the proof are added for you."""


class Rejected(Exception):
    """An answer that is refused before it reaches the checker."""


@dataclass
class Attempt:
    proven: bool
    seconds: float  # that the check took
    answer: str
    output: str  # the checker's, or the reason why the answer never got there
    text: str = ""  # the definitions in the answer


@dataclass
class Proof:
    """One conversation, which ends at the first proof that checks."""
    contract: Contract
    attempts: list[Attempt] = field(default_factory=list)
    cost: float = 0.0  # US dollars

    @property
    def proven(self) -> bool:
        return bool(self.attempts) and self.attempts[-1].proven

    def to_json(self) -> dict:
        return {"circuit": self.contract.name, "model": MODEL, "proven": self.proven, "cost_usd": round(self.cost, 5),
                "attempts": [asdict(attempt) for attempt in self.attempts]}


def definitions(answer: str, wanted: str = "model") -> str:
    """Takes the definitions out of an answer. Imports are dropped, because the right ones are added later."""
    blocks = re.findall(r"```(?:antt)?[ \t]*\n(.*?)```", answer, re.S)
    if not blocks:
        raise Rejected("There is no ```antt block in the answer.")
    lines = [line for line in blocks[-1].splitlines() if not re.match(r"\s*(pub\s+)?from\s", line)]
    text = re.sub(r"^(?:(?:pub|abbrev|unfoldable)\s+)+", "", "\n".join(lines).strip(), flags=re.M)
    if not re.search(rf"^{wanted}\b.*=", text, re.M | re.S):
        raise Rejected(f"The block has no definition of {wanted}.")
    return text


def lemmas(contract: Contract, text: str) -> str:
    """What AnTT doesn't know by itself: that and, or and xor of two numbers are no wider than the numbers."""
    if "bit_" not in text + antt.contract_module(contract):
        return ""
    widths = sorted({port.bits for port in contract.inputs + contract.outputs if port.bits > 1})
    return f" ({', '.join(['bit_and-le_left', *(f'bit_{name}-lt-two-pow {n}' for name in ('or', 'xor') for n in widths)])})"


def model_module(contract: Contract, text: str, tactic: str) -> str:
    """The model's definitions, with the proof that AnTT has to find."""
    opened = " ".join(dict.fromkeys(re.findall(r"^([^\s:]+)\s*:", text, re.M)))
    inputs = " ".join(f"small-{port.name}" for port in contract.inputs if port.bits > 1)
    text = f"""{re.sub(r"^model(?= *:)", "pub model", text, flags=re.M)}

pub model_right : {antt.promise(contract)}
unfolding {opened}
model_right {antt.names(contract)} {inputs} = {tactic}{lemmas(contract, text)}
"""
    return f"{antt.imports(text)}from circuit.Contract use Contract\n\n{text}"


def complaints(output: str, module: str = "Model") -> str:
    """The part of the checker's output that is about what the model wrote. The rest only follows from it."""
    parts = re.split(r"^(?=src/|antt-project)", output, flags=re.M)
    about = [part for part in parts if re.match(rf"src/{module}\.antt:\d+:\d+: (?!DependsOnUnadmitted)", part)]
    return re.sub(r"\n  \(to paste this, add: .*", "", "".join(about)) or output


def check(contract: Contract, text: str) -> antt.Verdict:
    """Looks for a proof that these definitions meet the contract."""
    for tactic in TACTICS:
        verdict = antt.prove(contract, model_module(contract, text, tactic))
        if verdict.proven:
            break
    return verdict


def converse(model: Nemotron, contract: Contract, request: str, wanted: str, check: Callable[[str], antt.Verdict],
             module: str = "Model", attempts: int = 5, effort: str = "medium") -> Proof:
    """Asks for definitions until they check, and each time sends back why they were refused."""
    messages, proof = [{"role": "user", "content": request}], Proof(contract)
    for _ in range(attempts):
        reply = model.ask(messages, effort)
        proof.cost += reply.cost
        started, text = time.monotonic(), ""
        try:
            text = definitions(reply.text, wanted)
            verdict = check(text)
        except Rejected as error:
            verdict = antt.Verdict(False, str(error))
        proof.attempts.append(
            Attempt(verdict.proven, round(time.monotonic() - started, 1), reply.text, verdict.output, text))
        if verdict.proven:
            break
        messages += [{"role": "assistant", "content": reply.text},
                     {"role": "user", "content": f"The checker refused it:\n{complaints(verdict.output, module)[:MAX_FEEDBACK]}"
                                                 "\n\nSend the whole block again, corrected."}]
    return proof


def write_model(model: Nemotron, contract: Contract, attempts: int = 5, effort: str = "medium") -> Proof:
    """The proven model stays in the build folder, where antt.answer_key works it out."""
    request = PROMPT.format(contract=antt.contract_module(contract).split("\n\n", 1)[1], signature=antt.signature(contract),
                            names=antt.names(contract))
    return converse(model, contract, request, "model", lambda text: check(contract, text), attempts=attempts, effort=effort)
