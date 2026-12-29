"""Proves that a circuit with memory meets its contract, for every sequence of inputs.

No test can try every sequence. A proof can cover them all, by induction over the clock edges, but it needs to know what is
always true of the circuit's registers and memories. Nemotron proposes such facts. A simulated run sorts out those that are
false. AnTT keeps a fact if a reset makes it true and every clock edge keeps it true, and the facts that it keeps have to show
that the outputs are right.

If Nemotron finds that the circuit is wrong, it gives a sequence of inputs instead, and a simulation has to confirm that.
"""
import json
import re
import time
from dataclasses import dataclass, field

import antt
from clauses import bracketed, spelled
from clocked import ClockedContract, Moments
from facts import false_in
from netlist import Circuit, NetlistError
from sequences import SEQUENCES, STEPS, Example, Failure, Step, Tester
from token_factory import MODEL, Nemotron
from write_model import MAX_FEEDBACK, Rejected

LONGEST = 100_000  # steps in a sequence that Nemotron proposes

PROMPT = """The proof checker AnTT has to show that a circuit meets its contract for every sequence of inputs. It works by
induction over the {moment}s, and for that it needs facts from you: what is always true of the circuit's registers and
memories before a {moment}, given what happened since the reset.{timing}

The circuit, which passed a test with {sequences:,} random sequences of {steps} {moment}s:
```systemverilog
{source}
```
In AnTT, the proof language of Rattle, the state s of this circuit has these parts and no others:
{state}

An example run in a simulation, with the values before each {moment}. A ? is a value that a reset leaves open, and the words
of a memory are listed from address 0 on:
{example}

The contract in AnTT. past has a Moment for every {moment} since the reset, the latest one first:
```
{contract}```
{known}AnTT keeps a fact if it can prove two things: that the fact is true after a reset, with [] for past, and that it stays true at
every {moment} if all your facts were true before. The facts that it keeps have to be enough to show that the outputs meet
the contract. So say about every register how it follows from the counts and lists of the contract, and which bounds the counts
keep. Where the words of a list are in a memory, don't go by addresses. Go by the number k of a word in the list: say which
numbers k still matter, and at which address word k is. The example run shows where the words are.

What you need of the language:
- A number is a natural number, so subtraction stops at 0. Write a ≡ b + 3, not a - b ≡ 3.
- A fact is a ≡ b, a ≢ b, a < b or a ≤ b. For a Bool c write c ≡ true or c ≡ false.
- With a condition it is a ≡ 0 → b < 4, and with two conditions a ≢ 0 → c ≡ false → b < 4. Don't join them with &&.
- A fact about all numbers k from a to b - 1: (k : ℕ) → a ≤ k → k < b → f k ≡ g k
- Arithmetic is a + b, a * b, a / b, a % b. A register of 4 bits that counts up is a count modulo 16: a ≡ b % 16
- Tests that give a Bool are eqb a b, ltb a b, leb a b, not c, c && d, c || d. bit c is 1 if c is true, and otherwise 0.
- Apply a function without commas, and put parentheses around an argument that is more than one name: f (k % 8)
- That each register and word fits its width is known already.

Reply with one ```antt block that has one fact on each line, about s and past, and nothing else.

If the circuit breaks its contract, no facts are enough. Then reply with one ```json block instead. It has inputs that lead
from a reset to a wrong output, as a list of runs of equal {moment}s, and an input that isn't named there is 0:
[{{"times": 300, "inputs": {inputs}}}, {{"times": 1, "inputs": {{}}}}]"""


@dataclass
class Findings:
    """What AnTT made of some facts."""
    kept: list[str]  # the facts that it proved
    refused: list[tuple[str, str]]  # those that it couldn't prove, with its objections
    proven: bool  # whether the outputs are right for every sequence of inputs
    objection: str = ""  # why it couldn't show that
    false: list[tuple[str, str]] = field(default_factory=list)  # the facts that a simulated run shows to be false, and where

    def __str__(self) -> str:
        parts = [f"{len(self.kept)} facts proven"]
        parts += [f"{len(self.false)} false in a simulation"] if self.false else []
        parts += [f"{len(self.refused)} without a proof"] if self.refused else []
        return ", ".join(parts) + (", and the outputs are right" if self.proven else "")


@dataclass
class Search:
    """One conversation, which ends with a proof, or with inputs that show that the circuit is wrong."""
    circuit: str
    findings: list[Findings] = field(default_factory=list)
    failure: Failure | None = None
    cost: float = 0.0  # US dollars
    seconds: float = 0.0

    @property
    def proven(self) -> bool:
        return bool(self.findings) and self.findings[-1].proven

    def to_json(self) -> dict:
        return {"circuit": self.circuit, "model": MODEL, "proven": self.proven, "cost_usd": round(self.cost, 5),
                "attempts": [vars(findings) for findings in self.findings], "failure": self.failure and vars(self.failure)}


def block(answer: str, kind: str) -> str | None:
    found = re.findall(rf"```{kind}[ \t]*\n(.*?)```", answer, re.S)
    return found[-1] if found else None


def sequence_in(answer: str, contract: ClockedContract) -> list[Step] | None:
    """Reads the inputs by which an answer wants to show that the circuit is wrong."""
    text = block(answer, "json")
    if text is None:
        return None
    names, steps = {port.name: port for port in contract.inputs}, []
    try:
        for run in json.loads(text):
            inputs = {name: int(str(int(value) if isinstance(value, bool) else value), 0) for name, value in run["inputs"].items()
                      if name not in (contract.clock, contract.reset[0])}
            for name, value in inputs.items():
                if name not in names or not 0 <= value < 2 ** names[name].bits:
                    raise Rejected(f"{name} is not an input, or {value} doesn't fit in it.")
            steps += [tuple(inputs.get(name, 0) for name in names)] * min(int(run["times"]), LONGEST + 1)
            if len(steps) > LONGEST:
                raise Rejected(f"The sequence has more than {LONGEST:,} {contract.moment}s.")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise Rejected(f"The sequence in the ```json block can't be read: {error!r}") from error
    if not steps:
        raise Rejected("The sequence is empty.")
    return steps


def facts_of(answer: str) -> list[str]:
    text = block(answer, "(?:antt)?")
    if text is None:
        raise Rejected("There is no ```antt block in the answer.")
    return facts_in(text)


def facts_in(text: str) -> list[str]:
    """Reads one fact from each line, although a long one may go on in the next."""
    facts, open_brackets = [""], 0
    for line in text.splitlines():
        line = re.sub(r"--.*|^\s*antt\s*$", "", line).strip()
        if re.match(r"(pub\s+|abbrev\s+)*Invariant\b.*[:=]", line) or line.startswith("from "):
            line = line.partition("=")[2].strip()
        goes_on = open_brackets or re.match(r"[→×≡<≤+*%/]|↔", line) or re.search(r"([→×≡<≤+*%/(]|↔)$", facts[-1])
        if line and goes_on:
            facts[-1] += " " + line
        elif line:
            facts.append(line)
        open_brackets = facts[-1].count("(") - facts[-1].count(")")
    return list(dict.fromkeys(part for fact in facts for part in split(fact)))


def split(fact: str) -> list[str]:
    """Takes a fact apart that joins several by ×, and takes off the brackets around it."""
    fact, depth, parts = fact.strip().rstrip(",;").strip(), 0, [""]
    for sign in fact:
        depth += (sign == "(") - (sign == ")")
        if sign == "×" and not depth and "→" not in parts[-1]:
            parts.append("")
        else:
            parts[-1] += sign
    parts = [part.strip() for part in parts if part.strip()]
    if len(parts) > 1:
        return [one for part in parts for one in split(part)]
    if parts and parts[0].startswith("(") and bracketed(parts[0]) == parts[0]:
        return split(parts[0][1:-1])
    return parts


class Induction:
    """What has to be proved about a circuit, in the words of AnTT."""

    def __init__(self, contract: ClockedContract, circuit: Circuit):
        self.contract, self.circuit = contract, circuit
        state = [f"(s.{name} < {2 ** len(bits)})" for name, bits in circuit.registers if len(bits) > 1]
        state += [f"((at : ℕ) → s.{name} at < {2 ** int(cell['parameters']['WIDTH'], 2)})" for name, cell in circuit.memories]
        inputs = [f"(i.{spelled(port.name)} < {2 ** port.bits})" for port in circuit.inputs if port.bits > 1]
        port, value = contract.reset
        fields = [f"{spelled(port.name)} = i.{spelled(port.name)}" for port in contract.inputs]
        fields += [f"{spelled(name)} = {text}" for name, text in circuit.shown.items()]
        self.on, self.off = (f"i.{spelled(port)} ≡ {'true' if bit else 'false'}" for bit in (value, not value))
        step, self.sizes = "next s i", "size s i sized small"  # the state after a step, and why it fits its registers
        for clock in range(1, contract.clocks):  # the pulses and a reset are over after the first clock edge of a step
            over = [f"{spelled(name)} = false" for name in contract.pulses] + [f"{spelled(port)} = {'false' if value else 'true'}"]
            if circuit.unknowns:
                over.append(f"unknown = λ n. i.unknown (n + {clock * circuit.unknowns})")
            later = f"(record i {{ {'; '.join(over)} }})"
            step, self.sizes = f"next ({step}) {later}", f"size ({step}) {later} ({self.sizes}) small"
        self.definitions = f"""-- what the ports show in the state s, with the inputs i
abbrev pub moment : State → Inputs → Moment
moment s i = record {{ {'; '.join(fields)} }}

-- the state after a step{f" of {contract.clocks} clock edges" if contract.clocks > 1 else ", which is one clock edge"}
abbrev pub step : State → Inputs → State
step s i = {step}

-- that every register, every word of memory and every input fits its width
abbrev pub Sized : State → Type 0
Sized s = {' × '.join(state) or 'Unit {0}'}

abbrev pub Small : Inputs → Type 0
Small i = {' × '.join(inputs) or 'Unit {0}'}
"""
        past = [spelled(name) for name in (*contract.counts, *contract.lists)]
        self.opened = " ".join(["next", *(name for name, _, _ in circuit.wires), *past])
        self.imports = (f"from circuit.Circuit use Inputs, State, {', '.join(self.opened.split()[:len(circuit.wires) + 1])}\n"
                        f"from circuit.Contract use {', '.join(['Contract', 'Moment', *past])}\n")

    def state(self) -> str:
        """The parts of a state, for Nemotron."""
        lines = [f"- s.{name} k, the word at address k of the memory {name}, a number below {2 ** int(cell['parameters']['WIDTH'], 2)}"
                 for name, cell in self.circuit.memories]
        lines += [f"- s.{name}, " + (f"a number below {2 ** len(bits)}" if len(bits) > 1 else "a Bool")
                  for name, bits in self.circuit.registers]
        registers = {name for name, _ in self.circuit.registers}
        others = [port.name for port in self.contract.outputs if spelled(port.name) not in registers]
        if others:
            lines.append(f"These outputs are not in s, so a fact can't use them: {', '.join(others)}")
        return "\n".join(lines)

    def module(self, facts: list[str]) -> str:
        """The facts together, and for each the two proofs that AnTT has to find. The last proof is about the outputs."""
        variables = [re.match(r"\((\S+) : ℕ\) →", fact) for fact in facts]
        known = [f"known.{number}" if len(facts) > 1 else "known" for number in range(len(facts))]
        lines = [self.definitions, "abbrev pub Invariant : List Moment → State → Type 0",
                 "Invariant past s = " + ("\n    × ".join(f"({fact})" for fact in facts) or "Unit {0}"), ""]
        for number, (fact, variable) in enumerate(zip(facts, variables), 1):
            tactic = "grind"
            if variable:  # a fact about all numbers k may follow from the same fact at k or at k + 1
                near = [f"{one} {at}" for one, other in zip(known, variables) if other
                        for at in (variable[1], f"({variable[1]} + 1)")]
                tactic = f"λ {variable[1]}. grind ({', '.join(near)})"
            lines.append(f"""pub reset-{number} : (s : State) (i : Inputs) → Sized s → Small i → {self.on}
    → (λ (past : List Moment) (s : State). {fact}) [] (step s i)
unfolding {self.opened}
reset-{number} s i sized small reset = grind

pub clock-{number} : (past : List Moment) (s : State) (i : Inputs) → Sized s → Small i → {self.off} → Invariant past s
    → (λ (past : List Moment) (s : State). {fact}) (moment s i ∷ past) (step s i)
unfolding {self.opened}
clock-{number} past s i sized small running known = {tactic}
""")
        lines.append(f"""size : (s : State) (i : Inputs) → Sized s → Small i → Sized (next s i)
unfolding {self.opened}
size s i sized small = grind

pub sizes : (s : State) (i : Inputs) → Sized s → Small i → Sized (step s i)
sizes s i sized small = {self.sizes}

pub outputs : (past : List Moment) (s : State) (i : Inputs) → Sized s → Small i → {self.off} → Invariant past s
    → Contract past (moment s i)
unfolding {self.opened}
outputs past s i sized small running known = grind
""")
        text = "\n".join(lines)
        return f"{antt.imports(text)}{self.imports}\n{text}"

    def check_module(self, facts: int) -> str:
        """The statement about every sequence of inputs, out of the facts' reach, and its proof by induction."""
        def each(lemma, arguments):
            return "(" + ", ".join(f"{lemma}-{number} {arguments}" for number in range(1, facts + 1)) + ")" if facts else "tt"

        text = f"""{self.definitions}
-- the state after some inputs, of which the last one comes first, and what the ports showed until then
after : State → List Inputs → State
after s [] = s
after s (i ∷ earlier) = step (after s earlier) i

shown : State → List Inputs → List Moment
shown s [] = []
shown s (i ∷ earlier) = moment (after s earlier) i ∷ shown s earlier

Running : List Inputs → Type 0
Running [] = Unit {{0}}
Running (i ∷ earlier) = Small i × ({self.off}) × Running earlier

always : (s : State) → Sized s → Invariant [] s → (inputs : List Inputs) → Running inputs
    → Sized (after s inputs) × Invariant (shown s inputs) (after s inputs)
unfolding after shown Running
always s sized start [] _ = (sized, start)
always s sized start (i ∷ earlier) (small, running, before) =
  let known = always s sized start earlier before in
  let then-sized = sizes (after s earlier) i known.0 small in
  (then-sized, {each('clock', '(shown s earlier) (after s earlier) i known.0 small running known.1')})

-- For every state s that the registers can be in, a clock edge with a reset, and any inputs after it, the outputs that
-- follow are right.
proven : (s : State) (r : Inputs) → Sized s → Small r → {self.on.replace('i.', 'r.', 1)}
    → (inputs : List Inputs) → Running inputs
    → (i : Inputs) → Small i → {self.off}
    → Contract (shown (step s r) inputs) (moment (after (step s r) inputs) i)
proven s r sized small reset inputs before i small-i running =
  let start : Invariant [] (step s r) = {each('reset', 's r sized small reset')} in
  let known = always (step s r) (sizes s r sized small) start inputs before in
  outputs (shown (step s r) inputs) (after (step s r) inputs) i known.0 small-i running known.1
"""
        lemmas = [f"{lemma}-{number}" for number in range(1, facts + 1) for lemma in ("clock", "reset")]
        return (f"{antt.imports(text)}{self.imports}"
                f"from circuit.Facts use {', '.join(['Invariant', *lemmas, 'outputs', 'sizes'])}\n\n{text}")

    def example_module(self, example: Example) -> str:
        """That the translated circuit does the same as the simulated one, at the reset and at each step of a run."""
        def shown(value, bits):
            return str(value) if bits > 1 else "true" if value else "false"

        def record(fields):
            return f"record {{ {'; '.join(f'{name} = {text}' for name, text in fields)} }}"

        (port, active), outputs = self.contract.reset, self.contract.outputs
        moments = [example.reset[0], *(moment for moment, _ in example.first)]
        states = [example.state(*example.reset), *example.states()[0]]
        lines = [self.definitions]
        for number, (moment, state) in enumerate(zip(moments, states)):
            memories = [(name, "λ at. " + "".join(f"if eqb at {at} then {word} else " for at, word in enumerate(words)) + "0")
                        for name, words in state.memories.items()]
            registers = [(name, shown(state.registers[name], len(bits))) for name, bits in self.circuit.registers]
            inputs = [(spelled(one.name), shown(moment[one.name], one.bits)) for one in self.contract.inputs]
            inputs.append((spelled(port), shown(active != bool(number), 1)))
            inputs += [("unknown", "λ n. 0")] if self.circuit.unknowns else []
            lines += [f"abbrev state-{number} : State", f"state-{number} = {record(memories + registers)}",
                      f"abbrev inputs-{number} : Inputs", f"inputs-{number} = {record(inputs)}", ""]
        for number, moment in enumerate(moments):
            now, after = f"state-{number} inputs-{number}", f"state-{number + 1}"
            says = [f"(moment {now}).{spelled(one.name)} ≡ {shown(moment[one.name], one.bits)}" for one in outputs]
            if number + 1 < len(states):
                says += [f"(step {now}).{name} ≡ {after}.{name}" for name, _ in self.circuit.registers]
                says += [f"(step {now}).{name} {at} ≡ {after}.{name} {at}"
                         for name, words in states[number].memories.items() for at in range(len(words))]
            lines += [f"same-{number} : " + "\n    × ".join(f"({one})" for one in says), f"unfolding {self.opened}",
                      f"same-{number} = {'(' * (len(says) > 1)}{', '.join(['refl'] * len(says))}{')' * (len(says) > 1)}", ""]
        text = "\n".join(lines)
        return f"{antt.imports(text)}{self.imports}\n{text}"

    def project(self, modules: dict[str, str]) -> antt.Verdict:
        both = {"Contract": Moments(self.contract).module(), "Circuit": self.circuit.text()}
        return antt.check_project(self.contract.name, {name: f"{antt.imports(text)}\n{text}" for name, text in both.items()} | modules)

    def compare(self, example: Example) -> str:
        """Checks the translation against a simulated run, because a proof is only about the translated circuit.

        Raises an error if they differ, and returns the reason if they can't be compared.
        """
        first = example.states()[0][0]
        hidden = [name for name, _ in self.circuit.registers if name not in first.registers]
        hidden += [name for name, _ in self.circuit.memories if name not in first.memories]
        if hidden:
            return f"the simulation can't show {', '.join(hidden)}"
        verdict = self.project({"Example": self.example_module(example)})
        if verdict.proven:
            return ""
        if self.circuit.unknowns:  # it was 0 here, and may have been something else in the simulation
            return "a value in the circuit is undefined"
        raise NetlistError(f"the translation does something else than the simulation:\n{verdict.output[:1500]}")

    def check(self, facts: list[str]) -> tuple[bool, dict[str, str]]:
        """Whether everything is proved, and AnTT's objections by the name of what it couldn't prove."""
        verdict = self.project({"Facts": self.module(facts), "Check": self.check_module(len(facts))})
        objections = {}
        for part in re.split(r"^(?=src/|antt-project)", verdict.output, flags=re.M):
            error = re.match(r"src/(\w+)\.antt:\d+:\d+: (?!warning|note|DependsOnUnadmitted)(\w+): (.*)", part, re.S)
            if error:
                place = re.search(r"\(?in `(\S+)`[:)]", error[3])
                name = place[1] if place and error[1] == "Facts" else error[1]
                objections.setdefault(name, re.sub(r"\n  \(to paste this, add: .*", "", part).strip())
        return verdict.proven, objections

    def settle(self, facts: list[str]) -> Findings:
        """Drops the facts that can't be proved, one round after another, because the others may have rested on them."""
        refused = []
        while True:
            proven, objections = self.check(facts)
            if proven:
                return Findings(facts, refused, True)
            bad = {}
            for name, objection in objections.items():
                lemma = re.fullmatch(r"(?:reset|clock)-(\d+)", name)
                if lemma:
                    bad.setdefault(int(lemma[1]) - 1, objection)
            if not bad:
                return Findings(facts, refused, False, "\n".join(objections.values()))
            refused += [(facts[number], objection) for number, objection in sorted(bad.items())]
            facts = [fact for number, fact in enumerate(facts) if number not in bad]


def feedback(findings: Findings) -> str:
    """Tells Nemotron what became of its facts."""
    lines = []
    if findings.false:
        lines.append("These facts are false in the example run:")
        lines += [f"{fact}\n{where}" for fact, where in findings.false]
    if findings.refused:
        lines.append("AnTT could not prove these facts. It shows the values of a state that all your facts allow. If the circuit "
                     "can never be in that state, a fact that rules it out is missing. Otherwise the refused fact is wrong. "
                     "It will try them again together with your next facts.")
        lines += [f"{fact}\n{objection[:900]}" for fact, objection in findings.refused[:4]]
    lines.append("It keeps these facts:\n" + "\n".join(findings.kept) if findings.kept else "It keeps none of the facts.")
    lines.append(f"They are not enough to show that the outputs are right:\n{findings.objection[:1500]}")
    lines.append("Send corrected or additional facts, in the same form. The facts that were kept stay.")
    return "\n\n".join(lines)[:2 * MAX_FEEDBACK]


def tried(facts: list[str], example: Example) -> tuple[list[str], list[tuple[str, str]]]:
    """Tries facts on the example run. Those that are false there need no proof attempt."""
    states, moment = example.states(), example.contract.moment
    places = {fact: false_in(fact, states) for fact in facts}
    return ([fact for fact, place in places.items() if not place],
            [(fact, f"Before {moment} {place[0]}, {place[1]}.{example.left_open(place[0])}") for fact, place in places.items() if place])


def constants(induction: Induction, example: Example) -> list[str]:
    """That a register always holds one value, for each that does so in the example run."""
    facts, states = [], [state for run in example.states() for state in run]
    for name, bits in induction.circuit.registers:
        values = {state.registers.get(name) for state in states}
        if len(values) == 1 and None not in values:
            value = values.pop()
            facts.append(f"s.{name} ≡ {value if len(bits) > 1 else 'true' if value else 'false'}")
    return facts


def prompt(induction: Induction, source: str, example: Example, known: list[str]) -> str:
    contract = induction.contract
    timing = contract.timing() and f"\n\n{contract.timing()}\nWhat the registers hold during a step doesn't matter."
    if known:
        known = ["AnTT has proved these facts already, so leave them out:", *known, "", ""]
    return PROMPT.format(source=source.strip(), state=induction.state(), contract=Moments(contract).module(),
                         example=example.text(), known="\n".join(known), moment=contract.moment, timing=timing,
                         sequences=SEQUENCES, steps=STEPS,
                         inputs=json.dumps({contract.inputs[0].name: 1} if contract.inputs else {}))


def find_facts(model: Nemotron, induction: Induction, source: str, tester: Tester, attempts: int = 5,
               effort: str = "medium") -> Search:
    """Asks Nemotron for facts until AnTT can show with them that the circuit is right, or until it is shown to be wrong."""
    started, contract, example = time.monotonic(), induction.contract, tester.example
    search, kept, waiting = Search(contract.name), induction.settle(constants(induction, example)).kept, []
    messages = [{"role": "user", "content": prompt(induction, source, example, kept)}]
    for _ in range(attempts):
        reply = model.ask(messages, effort)
        search.cost += reply.cost
        try:
            steps = sequence_in(reply.text, contract)
            search.failure = steps and tester.fails(steps)
            if search.failure:
                break
            if steps:
                raise Rejected(f"The outputs are right at each {contract.moment} of that sequence. At the last one, {tester.last(steps)}")
            facts, false = tried(facts_of(reply.text), example)
            findings = induction.settle(list(dict.fromkeys(kept + facts + waiting)))
            findings.false = false
            kept, answer = findings.kept, feedback(findings)
            waiting = [fact for fact, objection in findings.refused if "NoProofFound" in objection]  # it may only lack another fact
        except Rejected as error:
            findings, answer = Findings(kept, [], False, str(error)), str(error)
        search.findings.append(findings)
        if findings.proven:
            break
        messages += [{"role": "assistant", "content": reply.text}, {"role": "user", "content": answer}]
    search.seconds = round(time.monotonic() - started, 1)
    return search
