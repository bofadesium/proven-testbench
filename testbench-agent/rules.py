"""The contract: rules over a circuit's ports, in the operators of SystemVerilog.

A rule says what the outputs are when a condition holds. This module reads rules, evaluates them, and checks that
they leave no input out and never disagree. Widths and signs follow SystemVerilog: an operand is extended to the
width of its context, and values are unsigned unless $signed says otherwise.
"""
import re
from dataclasses import dataclass
from itertools import product

TOKEN = re.compile(r"\s*(?:(\d+)?'(s?)([bdh])([0-9a-fA-F_]+)|(\d+)|(\$signed|[A-Za-z_]\w*)"
                   r"|(<<|>>|<=|>=|==|!=|&&|\|\||[-+&|^~!<>()\[\]{}:,]))")
BASES = {"b": 2, "d": 10, "h": 16}
PRECEDENCE = {"||": 1, "&&": 2, "|": 3, "^": 4, "&": 5, "==": 6, "!=": 6, "<": 7, "<=": 7, ">": 7, ">=": 7,
              "<<": 8, ">>": 8, "+": 9, "-": 9}
COMPARISONS = {"==", "!=", "<", "<=", ">", ">="}
MOST_INPUT_BITS = 20  # of a circuit without memory, which is tested on every input


class RuleError(Exception):
    """A rule that can't be used, with a message that the model or a person can act on."""


@dataclass(frozen=True)
class Port:
    name: str
    bits: int
    kind: str = "port"  # the contract of a circuit with memory also has names for a "count" and a "list"


@dataclass(frozen=True)
class Rule:
    when: tuple
    then: dict  # an output's name to an expression
    text: str


# --- Reading ---------------------------------------------------------------------------------------------

def parse(text: str, ports: dict[str, Port]) -> tuple:
    """Reads an expression into nested tuples, such as ('<', ('port', 'a'), ('number', 3, 4, False)).

    A number has its value, its width, and whether it is signed.
    """
    tokens, at = [], 0
    text = text.strip()
    while at < len(text):
        match = TOKEN.match(text, at)
        if not match:
            raise RuleError(f"can't read {text[at:]!r} in {text!r}")
        size, s, base, digits, decimal, name, sign = match.groups()
        if base:
            bits = int(size or 32)
            try:
                number = int(digits.replace("_", ""), BASES[base])
            except ValueError:
                raise RuleError(f"{match[0].strip()!r} in {text!r} has a digit that doesn't go with '{base}") from None
            if not bits:
                raise RuleError(f"{match[0].strip()!r} in {text!r} has no bits")
            if number >= 2 ** bits or s and base == "d" and number > 2 ** (bits - 1):  # -4'sd8 is the usual way to write -8
                raise RuleError(f"{match[0].strip()!r} in {text!r} doesn't fit in {bits} {'signed ' if s else ''}bit{'s' * (bits > 1)}")
            tokens.append(("number", number, bits, bool(s)))
        elif decimal:
            tokens.append(("number", int(decimal), 32, True))
        elif name == "$signed":
            tokens.append(name)
        elif name:
            if name not in ports:
                raise RuleError(f"{name!r} in {text!r} is not a port. The ports are {', '.join(ports)}")
            tokens.append(("port", name))
        else:
            tokens.append(sign)
        at = match.end()

    def take(expected=None):
        if not tokens or (expected and tokens[0] != expected):
            raise RuleError(f"expected {expected or 'more'} in {text!r}")
        return tokens.pop(0)

    def constant():
        token = take()
        if token[0] != "number":
            raise RuleError(f"an index has to be a number in {text!r}")
        return token[1]

    def operand():
        token = take()
        if token in ("!", "~", "-"):
            return (token, operand())
        if token == "$signed":
            take("(")
            inner = expression(0)
            take(")")
            return ("signed", inner)
        if token == "(":
            inner = expression(0)
            take(")")
            return inner
        if token == "{":
            parts = [expression(0)]
            while tokens and tokens[0] == ",":
                take()
                parts.append(expression(0))
            take("}")
            return ("join", *parts)
        if token[0] == "port":
            if ports[token[1]].kind == "list":
                take("[")
                index = expression(0)
                take("]")
                return ("item", token[1], index)
            if tokens and tokens[0] == "[":
                take()
                high = low = constant()
                if tokens and tokens[0] == ":":
                    take()
                    low = constant()
                take("]")
                if not 0 <= low <= high < ports[token[1]].bits:
                    raise RuleError(f"[{high}:{low}] is outside {token[1]} in {text!r}")
                return ("bits", token, high, low)
            return token
        if token[0] == "number":
            return token
        raise RuleError(f"unexpected {token!r} in {text!r}")

    def expression(least):
        left = operand()
        while tokens and tokens[0] in PRECEDENCE and PRECEDENCE[tokens[0]] > least:
            sign = take()
            left = (sign, left, expression(PRECEDENCE[sign]))
        return left

    result = expression(0)
    if tokens:
        raise RuleError(f"unexpected {tokens[0]!r} in {text!r}")
    return result


def uncommented(source: str) -> str:
    """The source with spaces in place of its comments, so that everything else stays where it is."""
    return re.sub(r"//[^\n]*|/\*.*?\*/", lambda comment: re.sub(r"[^\n]", " ", comment[0]), source, flags=re.S)


def read_ports(source: str) -> tuple[str, list[Port], list[Port]]:
    """Finds a module's name, inputs and outputs. All values count as unsigned until a rule says $signed."""
    source = uncommented(source)
    module = re.search(r"\bmodule\s+(\w+)\s*\((.*?)\)\s*;", source, re.S)
    if not module:
        raise RuleError("the module has parameters. Write fixed numbers instead" if re.search(r"\bmodule\s+\w+\s*#", source)
                        else "there is no module with a list of ports")
    found, way, bits = {"input": [], "output": []}, None, 1
    for item in module[2].split(","):
        port = re.fullmatch(r"\s*(input|output)?\s*((?:logic|wire|reg)\b)?\s*(?:\[\s*(\d+)\s*:\s*0\s*\])?\s*(\w+)\s*", item)
        if not port or not (port[1] or way):
            raise RuleError(f"can't read the port {item.strip()!r}. Write it as in: input logic [3:0] a")
        if port[1] or port[2] or port[3]:  # otherwise it is one more name in a list, such as b in: input [3:0] a, b
            way, bits = port[1] or way, int(port[3]) + 1 if port[3] else 1
        found[way].append(Port(port[4], bits))
    return module[1], found["input"], found["output"]


def check_size(name: str, inputs: list[Port]) -> None:
    """Refuses a circuit that has too many inputs to try them all."""
    bits = sum(port.bits for port in inputs)
    if bits > MOST_INPUT_BITS:
        raise RuleError(f"{name} has {bits} input bits, and {MOST_INPUT_BITS} is the most for a circuit without memory, "
                        "because it is tested on every input")


# --- Evaluating ------------------------------------------------------------------------------------------

def width(e: tuple, ports: dict[str, Port]) -> int:
    kind = e[0]
    if kind == "number":
        return e[2]
    if kind in ("port", "item"):
        return ports[e[1]].bits
    if kind == "bits":
        return e[2] - e[3] + 1
    if kind == "join":
        return sum(width(part, ports) for part in e[1:])
    if kind in COMPARISONS or kind in ("!", "&&", "||"):
        return 1
    if kind == "signed" or kind in ("~", "-") and len(e) == 2 or kind in ("<<", ">>"):
        return width(e[1], ports)
    return max(width(e[1], ports), width(e[2], ports))


def is_signed(e: tuple) -> bool:
    kind = e[0]
    if kind == "number":
        return e[3]
    if kind in ("~", "-") and len(e) == 2 or kind in ("<<", ">>"):
        return is_signed(e[1])
    if kind in ("+", "-", "&", "|", "^"):
        return is_signed(e[1]) and is_signed(e[2])
    return kind == "signed"


def to_signed(value: int, bits: int) -> int:
    return value - (value >> bits - 1 << bits)


def evaluate(e: tuple, values: dict[str, int], ports: dict[str, Port], context: int = 0, signed: bool | None = None) -> int:
    """The value as a word of the context's width. The context also decides whether operands are signed."""
    kind, context = e[0], max(context, width(e, ports))
    signed, limit = is_signed(e) if signed is None else signed, 2 ** context

    def sub(part, wide=context, sign=signed):
        return evaluate(part, values, ports, wide, sign)

    def alone(part):  # an operand that the context doesn't reach
        return evaluate(part, values, ports)

    if kind == "number":
        return to_signed(e[1], e[2]) % limit if signed else e[1]
    if kind == "port":
        return values[e[1]]
    if kind == "bits":
        return values[e[1][1]] >> e[3] & 2 ** (e[2] - e[3] + 1) - 1
    if kind == "signed":
        return to_signed(alone(e[1]), width(e[1], ports)) % limit if signed else alone(e[1])
    if kind == "join":
        total = 0
        for part in e[1:]:
            total = total << width(part, ports) | alone(part)
        return total
    if kind == "!":
        return int(alone(e[1]) == 0)
    if kind == "~":
        return limit - 1 - sub(e[1])
    if kind == "&&":
        return int(alone(e[1]) != 0 and alone(e[2]) != 0)
    if kind == "||":
        return int(alone(e[1]) != 0 or alone(e[2]) != 0)
    if kind in COMPARISONS:
        wide, sign = max(width(e[1], ports), width(e[2], ports)), is_signed(e[1]) and is_signed(e[2])
        a, b = sub(e[1], wide, sign), sub(e[2], wide, sign)
        if sign:
            a, b = to_signed(a, wide), to_signed(b, wide)
        return int({"==": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[kind])
    if kind == "-" and len(e) == 2:
        return -sub(e[1]) % limit
    if kind in ("<<", ">>"):
        a, b = sub(e[1]), alone(e[2])
        return (a << b if kind == "<<" else a >> b) % limit
    a, b = sub(e[1]), sub(e[2])
    return {"+": a + b, "-": a - b, "&": a & b, "|": a | b, "^": a ^ b}[kind] % limit


# --- What looks right but isn't --------------------------------------------------------------------------

def check(e: tuple, ports: dict[str, Port], kept: int = 0, context: int = 0) -> None:
    """Refuses an expression that means something else in SystemVerilog than a person would read in it.

    Only the lowest bits are kept of an output, and the bits above them can't change those in most operators.
    """
    kind, context = e[0], max(context, width(e, ports))
    kept = kept or context
    if kind in ("number", "port", "bits"):
        return
    if kind == "item":
        if width(e[2], ports) < 32:  # a count has 32 bits, and what is taken from it may be more
            fits(e[2], ports, f"the index of {e[1]}")
        return check(e[2], ports)
    if kind == "~" and width(e[1], ports) < kept and not is_signed(e[1]):
        raise RuleError(f"~ would invert {kept} bits here, because SystemVerilog first extends its operand of "
                        f"{width(e[1], ports)} with zeros. Use ! for a single bit, and sized numbers such as 4'd5")
    if kind == ">>":
        fits(e[1], ports, "what >> shifts", kept)
    if kind in COMPARISONS or kind in ("+", "-", "&", "|", "^") and len(e) == 3:
        signs = {sign for part in e[1:] for sign in signs_of(part)}
        if len(signs) == 2:
            raise RuleError("signed and unsigned values are mixed, and SystemVerilog would treat both as unsigned. "
                            "Write $signed(...) around every operand")
    if kind in COMPARISONS:
        wide, sign = max(width(part, ports) for part in e[1:]), is_signed(e[1]) and is_signed(e[2])
        (a, b), (c, d) = (bounds(part, ports, wide) for part in e[1:])
        for low, high in ((a, b), (c, d)):
            if kind in ("==", "!=") and max(b - c, d - a) < 2 ** wide:
                break  # the sides are too close for different values to look the same once they are cut to the width
            if low < (-2 ** (wide - 1) if sign else 0) or high >= 2 ** (wide - 1 if sign else wide):
                raise RuleError(f"one side of {kind} can be from {low} to {high}, which doesn't fit in the {wide} "
                                f"{'signed' if sign else 'unsigned'} bits that SystemVerilog compares. Compare with a "
                                "number without a size, such as 255, and use $signed(...) if it can be negative")
        inside = [(0, wide)] * 2
    elif kind in ("join", "signed", "!", "&&", "||"):
        inside = [(0, 0)] * (len(e) - 1)
    elif kind in ("<<", ">>"):
        inside = [(kept if kind == "<<" else max(kept, context), context), (0, 0)]
    else:
        inside = [(kept, context)] * (len(e) - 1)
    for part, (bits, wide) in zip(e[1:], inside):
        check(part, ports, bits, wide)


def fits(e: tuple, ports: dict[str, Port], what: str, context: int = 0) -> None:
    """Refuses an operand that SystemVerilog would cut, although its upper bits matter."""
    bits = max(context, width(e, ports))
    low, high = bounds(e, ports, bits)
    if low < 0 or high >= 2 ** bits:
        raise RuleError(f"{what} can be from {low} to {high}, which doesn't fit in the {bits} bit{'s' * (bits > 1)} "
                        "that SystemVerilog uses there")


def signs_of(e: tuple) -> set[bool]:
    """Whether the values in an expression are signed. A number without a size goes with either."""
    kind = e[0]
    if kind == "number":
        return set() if e[2] == 32 else {e[3]}
    if kind in ("~", "-") and len(e) == 2 or kind in ("<<", ">>"):
        return signs_of(e[1])
    if kind in ("+", "-", "&", "|", "^"):
        return signs_of(e[1]) | signs_of(e[2])
    return {kind == "signed"}


def bounds(e: tuple, ports: dict[str, Port], context: int) -> tuple[int, int]:
    """The least and the greatest value that an expression could have if nothing were cut off."""
    kind = e[0]
    if kind == "number":
        return (e[1], e[1]) if e[2] == 32 or not e[3] else (to_signed(e[1], e[2]),) * 2
    if kind == "signed":
        half = 2 ** (width(e[1], ports) - 1)
        return -half, half - 1
    if kind in ("+", "-"):
        parts = [bounds(part, ports, context) for part in e[1:]]
        if len(parts) == 1:
            parts.insert(0, (0, 0))
        (a, b), (c, d) = parts
        return (a + c, b + d) if kind == "+" else (a - d, b - c)
    if kind == "<<" and e[2][0] == "number":
        low, high = bounds(e[1], ports, context)
        return low << e[2][1], high << e[2][1]
    if kind == "port" and ports[e[1]].kind == "count":
        return 0, 2 ** 31 - 1  # it is written as a word of 32 bits, but no test gets that far
    if kind in ("&", "|", "^"):  # an operand may have a carry or a sign, and the comparison sees both
        parts = [bounds(part, ports, context) for part in e[1:]]
        if kind == "&" and any(low >= 0 for low, _ in parts):
            return 0, min(high for low, high in parts if low >= 0)
        most = 2 ** max(max(high, -1 - low).bit_length() for low, high in parts)
        return -most if any(low < 0 for low, _ in parts) else 0, most - 1
    if kind == ">>" and e[2][0] == "number":
        low, high = bounds(e[1], ports, context)
        return (low >> e[2][1], high >> e[2][1]) if low >= 0 else (0, 2 ** context - 1)
    if kind == "~" and is_signed(e):
        low, high = bounds(e[1], ports, context)
        return -1 - high, -1 - low
    return 0, 2 ** (context if kind in ("~", "<<", ">>") else width(e, ports)) - 1


def names_in(e) -> set[str]:
    """The ports, counts and lists that an expression uses."""
    own = {e[1]} if e[0] in ("port", "item") else set()
    return own.union(*(names_in(part) for part in e[1:] if isinstance(part, tuple)))


def check_output(name: str, e: tuple, bits: int) -> None:
    """Refuses a number that the output can't show. Its lowest bits alone could match by accident."""
    value = e[1] if e[0] == "number" else -e[1][1] if e[0] == "-" and len(e) == 2 and e[1][0] == "number" else 0
    if not -2 ** (bits - 1) <= value < 2 ** bits:
        raise RuleError(f"{name} has {bits} bit{'s' * (bits > 1)} and can't be {value}")


def check_keys(data: dict, known: str, what: str) -> None:
    """Refuses a key that means nothing, because it is probably a slip that would go unnoticed."""
    unknown = sorted(data.keys() - set(known.split()))
    if unknown:
        raise RuleError(f"{what} can't have {', '.join(map(repr, unknown))}. It can have {', '.join(known.split())}")


def in_cell(text: str) -> str:
    """A text for a cell of a Markdown table, in which a line break or a | would start another cell."""
    return " ".join(text.split()).replace("|", "\\|")


class Contract:
    """A module's ports and its rules. Those of a table come row by row, and once more for each other mode of its outputs."""

    def __init__(self, name: str, inputs: list[Port], outputs: list[Port], rules: list[dict], rows: int = 0):
        check_size(name, inputs)
        self.name, self.inputs, self.outputs, self.rules, self.rows = name, inputs, outputs, [], rows
        self.ports = {port.name: port for port in inputs}
        for number, rule in enumerate(rules, 1):
            try:
                self.rules.append(self._rule(rule))
            except RuleError as error:
                raise RuleError(f"rule {number}: {error}") from error
        if not self.rules:
            raise RuleError("there are no rules")

    def _rule(self, rule: dict) -> Rule:
        if not isinstance(rule, dict) or not isinstance(rule.get("then"), dict) or "when" not in rule:
            raise RuleError('a rule needs a "when" and a "then"')
        check_keys(rule, "when then", "a rule")
        names = [port.name for port in self.outputs]
        if set(rule["then"]) != set(names):
            raise RuleError(f'"then" has to give every output once: {", ".join(names)}')
        when = parse(str(rule["when"]), self.ports)
        then = {name: parse(str(rule["then"][name]), self.ports) for name in names}
        check(when, self.ports)
        for port in self.outputs:
            check(then[port.name], self.ports, port.bits)
            check_output(port.name, then[port.name], port.bits)
        text = f"when {rule['when']}: " + ", ".join(f"{name} = {rule['then'][name]}" for name in names)
        return Rule(when, then, text)

    def unused(self) -> list[str]:
        """The inputs that no rule mentions."""
        used = set().union(*(names_in(e) for rule in self.rules for e in (rule.when, *rule.then.values())))
        return [port.name for port in self.inputs if port.name not in used]

    def idle(self) -> list[int]:
        """The numbers of the rules that no input meets, or of the rows for a table. They may be misread."""
        left = {}
        for number, rule in enumerate(self.rules):
            left.setdefault(number % (self.rows or len(self.rules)) + 1, []).append(rule)
        for values in self.cases():
            left = {number: rules for number, rules in left.items()
                    if not any(evaluate(rule.when, values, self.ports) for rule in rules)}
            if not left:
                break
        return list(left)

    def input_bits(self) -> int:
        return sum(port.bits for port in self.inputs)

    def cases(self):
        """Every input, in the order of the answer key: the first port has the most significant bits."""
        for values in product(*(range(2 ** port.bits) for port in self.inputs)):
            yield dict(zip(self.ports, values))

    def outputs_of(self, rule: Rule, values: dict[str, int]) -> dict[str, int]:
        return {port.name: evaluate(rule.then[port.name], values, self.ports, port.bits) % 2 ** port.bits
                for port in self.outputs}

    def expected(self) -> list[int]:
        """What the rules say for every input, each time as one word that starts with the first output."""
        key = []
        for values in self.cases():
            rule = next(rule for rule in self.rules if evaluate(rule.when, values, self.ports))
            word, outputs = 0, self.outputs_of(rule, values)
            for port in self.outputs:
                word = word << port.bits | outputs[port.name]
            key.append(word)
        return key

    def problem(self) -> str | None:
        """Finds an input that no rule covers, or on which two rules disagree."""
        for values in self.cases():
            shown = ", ".join(f"{name} = {value}" for name, value in values.items())
            found = None
            for number, rule in enumerate(self.rules, 1):
                if evaluate(rule.when, values, self.ports):
                    outputs = self.outputs_of(rule, values)
                    if found and found[1] != outputs:
                        return f"rules {found[0]} and {number} disagree at {shown}: {found[1]} and {outputs}"
                    found = found or (number, outputs)
            if not found:
                return f"no rule covers {shown}"
        return None

    def text(self) -> str:
        def listed(ports):
            return ", ".join(port.name + (f"[{port.bits - 1}:0]" if port.bits > 1 else "") for port in ports)

        return "\n".join([f"{self.name}: {listed(self.inputs)} -> {listed(self.outputs)}"]
                         + [f"{number:3}. {rule.text}" for number, rule in enumerate(self.rules, 1)])
