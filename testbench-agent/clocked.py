"""The contract of a circuit with memory: what its outputs have to be before every clock edge that follows a reset.

An output may depend on the past. So a contract can count the edges at which something happened, and list a word at each
of them. A queue of eight words, for example, is full when it has taken in eight words more than it has given out.
"""
import random

from clauses import Clauses, spelled
from rules import Port, Rule, RuleError, check, check_keys, check_output, evaluate, in_cell, names_in, parse, read_ports

SAMPLES = 1000  # random moments on which a rule is tried that compares an output with itself


class ClockedContract:
    """A module's ports, the counts and lists of its past, and the rules about its outputs."""

    def __init__(self, source: str, data: dict):
        check_keys(data, "clock reset clocks_per_step pulses counts lists rules ports", "the contract")
        self.name, inputs, self.outputs = read_ports(source)
        self.clock, reset = data["clock"], str(data.get("reset", "")).replace(" ", "")
        self.reset = (reset.lstrip("!"), int(not reset.startswith("!")))  # the port, and its value during a reset
        for name in (self.clock, self.reset[0]):
            if Port(name, 1) not in inputs:
                raise RuleError(f"the clock and the reset have to be inputs of one bit, and {name!r} isn't one")
        self.inputs = [port for port in inputs if port.name not in (self.clock, self.reset[0])]
        self.clocks, self.pulses = data.get("clocks_per_step", 1), data.get("pulses", [])
        if type(self.clocks) is not int or self.clocks < 1:
            raise RuleError(f'"clocks_per_step" has to be a number from 1 on, not {self.clocks!r}')
        if not set(self.pulses) <= {port.name for port in self.inputs if port.bits == 1}:
            raise RuleError("the pulses have to be inputs of one bit")
        self.moment = "step" if self.clocks > 1 else "clock edge"
        moment = {port.name: port for port in self.inputs + self.outputs}

        self.counts, self.lists, self.ports, self.rules, self.written = {}, {}, dict(moment), [], data["rules"]
        for name, when in data.get("counts", {}).items():
            self.counts[name] = (self._read(when, moment), when)
            self._name(Port(name, 32, "count"))
        for name, entry in data.get("lists", {}).items():
            check_keys(entry, "at word", f"the list {name}")
            if entry["at"] not in self.counts:
                raise RuleError(f"the list {name} needs a count at whose edges it takes a word")
            if entry["word"] not in moment:
                raise RuleError(f"the list {name} has to take the words of a port")
            self.lists[name] = (entry["at"], entry["word"])
            self._name(Port(name, moment[entry["word"]].bits, "list"))
        for number, rule in enumerate(data["rules"], 1):
            try:
                self.rules.append(self._rule(rule))
            except RuleError as error:
                raise RuleError(f"rule {number}: {error}") from error
        for port in self.outputs:
            if not any(port.name in rule.then for rule in self.rules):
                raise RuleError(f"no rule is about the output {port.name}")

    def _name(self, port: Port) -> None:
        if port.name in self.ports or not port.name.isidentifier():
            raise RuleError(f"{port.name!r} can't be the name of a count or a list")
        self.ports[port.name] = port

    def _read(self, text: str, ports: dict[str, Port], bits: int = 0) -> tuple:
        e = parse(str(text), ports)
        check(e, ports, bits)
        return e

    def _rule(self, rule: dict) -> Rule:
        names = [port.name for port in self.outputs]
        if not rule.get("then") or not set(rule["then"]) <= set(names):
            raise RuleError(f'"then" has to be about outputs: {", ".join(names)}')
        check_keys(rule, "when then", "a rule")
        when = self._read(rule.get("when", "1"), {name: port for name, port in self.ports.items() if port.kind != "list"})
        then = {name: self._read(e, self.ports, self.ports[name].bits) for name, e in rule["then"].items()}
        for name, e in then.items():
            check_output(name, e, self.ports[name].bits)
            if self._says_nothing(name, e):
                raise RuleError(f"it compares {name} with itself, so every circuit would pass")
        condition = f"when {rule['when']}: " if "when" in rule else ""
        return Rule(when, then, condition + ", ".join(f"{name} = {e}" for name, e in rule["then"].items()))

    def _says_nothing(self, name: str, e: tuple) -> bool:
        """Whether the value of an output is always the output itself, as in "y": "y | 0"."""
        if name not in names_in(e) or any(self.ports[one].kind == "list" for one in names_in(e)):
            return False
        chosen, bits = random.Random(1), self.ports[name].bits
        moments = ({one: chosen.randrange(2 ** self.ports[one].bits) for one in names_in(e)} for _ in range(SAMPLES))
        return all(evaluate(e, moment, self.ports, bits) % 2 ** bits == moment[name] for moment in moments)

    def unused(self) -> list[str]:
        """The inputs that the contract doesn't mention."""
        used = {word for _, word in self.lists.values()}.union(
            *(names_in(when) for when, _ in self.counts.values()),
            *(names_in(e) for rule in self.rules for e in (rule.when, *rule.then.values())))
        return [port.name for port in self.inputs if port.name not in used]

    def timing(self) -> str:
        """What a step is, if it is more than one clock edge."""
        if self.clocks == 1:
            return ""
        pulses = " and ".join(f"`{name}`" for name in self.pulses)
        return (f"A step is {self.clocks} rising edges of `{self.clock}`. The inputs stay the same during a step"
                + (f", but {pulses} can only be on at its first edge." if pulses else "."))

    def markdown(self) -> str:
        """The contract as a person approves it."""
        start = f"follows a reset (`{'' if self.reset[1] else '!'}{self.reset[0]}`)"
        moment = "step" if self.clocks > 1 else f"rising edge of `{self.clock}`"
        lines = [f"# What `{self.name}` has to do", "", *([self.timing(), ""] if self.clocks > 1 else []),
                 f"Before every {moment} that {start}:", "", "| Output | Has to be |", "|---|---|"]
        for port in self.outputs:
            rules = [rule for rule in self.written if port.name in rule["then"]]
            cases = [f"`{rule['then'][port.name]}`" + (f" when `{rule['when']}`" if "when" in rule else "") for rule in rules]
            if all("when" in rule for rule in rules):
                cases.append("otherwise anything")
            lines.append(f"| `{port.name}` | {in_cell(', '.join(cases))} |")
        lines.append("")
        for name, (_, when) in self.counts.items():
            lines.append(f"- `{name}` counts the {'steps' if self.clocks > 1 else 'edges'} so far at which `{when}`.")
        for name, (count, word) in self.lists.items():
            lines.append(f"- `{name}` lists `{word}` at each time that `{count}` counts. `{name}[0]` is the first.")
        return "\n".join(lines) + "\n"


class Moments(Clauses):
    """Writes the rules about one moment: `now` is what the ports show, and `past` has the moments before."""

    def __init__(self, contract: ClockedContract):
        super().__init__(contract, "now")

    def spelled(self, name: str) -> str:
        return f"({spelled(name)} past)" if self.ports[name].kind == "count" else f"now.{spelled(name)}"

    def shown(self, port: Port) -> str:
        return self.spelled(port.name)

    def item(self, name: str, index: tuple) -> str:
        plus, minus = self.index(index)
        return f"({spelled(name)} past {plus if minus == '0' else f'({plus} - {minus})'})"

    def index(self, e: tuple) -> tuple[str, str]:
        """Two numbers whose difference is an index."""
        return self.sides(("==", e, ("number", 0, 32, False)))

    def inside(self, e: tuple) -> list[str]:
        """That every list in an expression has the word that it is asked for."""
        found = [text for part in e[1:] if isinstance(part, tuple) for text in self.inside(part)]
        if e[0] == "item":
            (plus, minus), count = self.index(e[2]), self.spelled(self.contract.lists[e[1]][0])
            if minus != "0":
                found.append(f"({minus} ≤ {plus})")
            found.append(f"({plus} < {count}{'' if minus == '0' else f' + {minus}'})")
        return found

    def rule(self, rule: Rule) -> str:
        parts = [text for e in rule.then.values() for text in self.inside(e)]
        parts += [self.output(self.ports[name], e) for name, e in rule.then.items()]
        then = " × ".join(dict.fromkeys(parts))
        return then if rule.when[0] == "number" and rule.when[1] else f"({self.holds(rule.when)} → {then})"

    def module(self) -> str:
        """The contract in AnTT, without the lines that bring in the library."""
        def kind(bits):
            return "Bool" if bits == 1 else "ℕ"

        contract = self.contract
        lines = [f"-- what the ports show before a {contract.moment}", "pub record Moment : Type 0 where",
                 *(f"  pub {spelled(port.name)} : {kind(port.bits)}" for port in contract.inputs + contract.outputs), ""]
        for name, (when, text) in contract.counts.items():
            own = spelled(name)
            lines += [f"-- the number of {contract.moment}s at which {text}", f"unfoldable pub {own} : List Moment → ℕ", f"{own} [] = 0",
                      f"{own} (now ∷ past) = if {self.boolean(when)} then {own} past + 1 else {own} past", ""]
        for name, (count, word) in contract.lists.items():
            own, bits, when = spelled(name), self.ports[name].bits, self.boolean(contract.counts[count][0])
            lines += [f"-- {word} at the {contract.moment}s that {count} counts, by their number from 0",
                      f"unfoldable pub {own} : List Moment → ℕ → {kind(bits)}",
                      f"{own} [] number = {'false' if bits == 1 else '0'}",
                      f"{own} (now ∷ past) number =",
                      f"  if {when} && eqb number ({spelled(count)} past) then {self.spelled(word)} else {own} past number", ""]
        rules = "\n    × ".join(self.rule(rule) for rule in contract.rules)
        lines += ["-- the rules", "abbrev pub Contract : List Moment → Moment → Type 0", f"Contract past now =\n    {rules}"]
        return "\n".join(lines) + "\n"
