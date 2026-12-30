"""Translates a contract's rules into propositions of AnTT, the proof language of Rattle.

A word is a natural number, and a single bit is a Bool, of which bit makes the number 1 or 0. The contract language
refuses comparisons that could wrap around, so a comparison here is one of exact sums, with the negative terms moved to
the other side.
"""
from rules import COMPARISONS, Contract, Port, Rule, RuleError, bounds, evaluate, is_signed, to_signed, width

BITWISE = {"&": "bit_and", "|": "bit_or", "^": "bit_xor"}
RESERVED = set("data record deriving module where use mod pub package open as unfoldable abbrev axiom unfold unfolding "
               "ruleset mutual infix infixl infixr elim let in do Type coe fcoe tcoe hcom com".split())
TRUE, FALSE = "(true ≡ true)", "(false ≡ true)"


def spelled(name: str) -> str:
    """A port's name in AnTT, which needs quotes around its own words, such as in and data."""
    return f"«{name}»" if name in RESERVED else name


class Clauses:
    """Writes a contract's rules about the value `result`, or about its fields if there are several outputs."""

    def __init__(self, contract: Contract, result: str = "result"):
        self.contract, self.ports, self.result = contract, contract.ports, result

    def spelled(self, name: str) -> str:
        """How the proof calls a port."""
        return spelled(name)

    def item(self, name: str, index: tuple) -> str:
        raise RuleError(f"{name} is not a list")

    def value(self, e: tuple, context: int = 0) -> tuple[str, int]:
        """A number, with the largest value that it can have."""
        kind, own = e[0], width(e, self.ports)
        context = max(context, own)
        limit = 2 ** context
        if kind == "number":
            value = to_signed(e[1], own) % limit if e[3] else e[1]
            return str(value), value
        if kind == "port":
            bits, name = self.ports[e[1]].bits, self.spelled(e[1])
            return (name, 2 ** bits - 1) if bits > 1 else (f"(bit {name})", 1)
        if kind == "item":
            bits, text = self.ports[e[1]].bits, self.item(*e[1:])
            return (text, 2 ** bits - 1) if bits > 1 else (f"(bit {text})", 1)
        if kind == "bits":
            (_, name), high, low = e[1:]
            bits = self.ports[name].bits
            if bits == 1:
                return self.value(e[1])
            name = text = self.spelled(name)
            if low:
                text += f" / {2 ** low}"
            if high < bits - 1:
                text += f" % {2 ** (high - low + 1)}"
            return (f"({text})" if text != name else name), 2 ** (high - low + 1) - 1
        if kind == "signed":
            text, top = self.value(e[1])
            if context == own:
                return text, top
            return f"({text} + {limit - 2 ** own} * bit (leb {limit_of_sign(own)} {text}))", limit - 1
        if kind == "join":
            text, top = self.value(e[1])
            for part in e[2:]:
                size = 2 ** width(part, self.ports)
                low, low_top = self.value(part)
                text, top = f"({text} * {size} + {low})", top * size + low_top
            return text, top
        if kind in COMPARISONS or kind in ("!", "&&", "||"):
            return f"(bit {self.boolean(e)})", 1
        if kind in ("+", "-"):
            text, top = self.total(e, context)
            return (f"({text})", top) if top < limit else (f"(({text}) % {limit})", limit - 1)
        if kind == "~":
            return f"({limit - 1} - {self.value(e[1], context)[0]})", limit - 1
        if kind in ("<<", ">>"):
            if e[2][0] != "number":
                raise RuleError("a shift has to be by a fixed number of bits")
            text, top = self.value(e[1], context)
            if kind == ">>":
                return f"({text} / {2 ** e[2][1]})", top >> e[2][1]
            text, top = f"({text} * {2 ** e[2][1]})", top << e[2][1]
            return (text, top) if top < limit else (f"({text} % {limit})", limit - 1)
        return f"({BITWISE[kind]} {self.value(e[1], context)[0]} {self.value(e[2], context)[0]})", limit - 1

    def total(self, e: tuple, context: int) -> tuple[str, int]:
        """A sum that hasn't been wrapped to its width yet. To subtract b from a word of 4 bits, it adds 16 - b."""
        if e[0] not in ("+", "-"):
            return self.value(e, context)
        text, top = self.total(e[1], context) if len(e) == 3 else ("", 0)
        if e[0] == "+":
            more, more_top = self.total(e[2], context)
        else:
            more, more_top = f"({2 ** context} - {self.value(e[-1], context)[0]})", 2 ** context
        return f"{text} + {more}" if text else more, top + more_top

    def narrowed(self, e: tuple, bits: int) -> tuple:
        """An expression with the same lowest bits, for an output that keeps only those.

        The low bits of a sum depend only on the low bits of its operands. So f = a - 1 with 4 bits can be worked
        out in 4 bits, although the number 1 has 32.
        """
        if e[0] == "number":
            return ("number", (to_signed(e[1], e[2]) if e[3] else e[1]) % 2 ** bits, bits, False)
        if width(e, self.ports) <= bits:
            return e
        if e[0] == "port" and self.ports[e[1]].kind == "count":  # a count has no width of its own in the proof
            return ("bits", e, bits - 1, 0)
        if e[0] in ("+", "-", "~", "&", "|", "^"):
            return (e[0], *(self.narrowed(part, bits) for part in e[1:]))
        return e

    def terms(self, e: tuple, context: int, factor: int = 1) -> tuple[int, list[tuple[int, str]]]:
        """One side of a comparison as an exact sum: a constant, and natural numbers with the factor of each."""
        kind = e[0]
        if kind == "number":
            return factor * (to_signed(e[1], e[2]) if e[3] and e[2] < 32 else e[1]), []
        if kind in ("+", "-"):
            signs = (1, -1) if kind == "-" else (1, 1)
            parts = [self.terms(part, context, factor * sign) for part, sign in zip(e[1:], signs[-len(e[1:]):])]
            return sum(part[0] for part in parts), [term for part in parts for term in part[1]]
        if kind == "<<" and e[2][0] == "number":
            return self.terms(e[1], context, factor << e[2][1])
        if kind == "signed":  # six bits show w, or w - 64 from 32 on
            text, bits = self.value(e[1])[0], width(e[1], self.ports)
            return 0, [(factor, text), (-factor * 2 ** bits, f"(bit (leb {limit_of_sign(bits)} {text}))")]
        text = self.value(e, context)[0]  # both sides have as many bits as the wider one
        if is_signed(e) and bounds(e, self.ports, context)[0] < 0:
            return 0, [(factor, text), (-factor * 2 ** context, f"(bit (leb {limit_of_sign(context)} {text}))")]
        return 0, [(factor, text)]

    def sides(self, e: tuple) -> tuple[str, str]:
        """Both sides of a comparison, without any subtraction, which would stop at 0 in natural numbers."""
        context = max(width(part, self.ports) for part in e[1:])
        (a, left), (b, right) = (self.terms(part, context) for part in e[1:])
        terms, rest = left + [(-factor, text) for factor, text in right], a - b
        sides = []
        for sign in (1, -1):
            parts = [text if factor == sign else f"{sign * factor} * {text}" for factor, text in terms if sign * factor > 0]
            if sign * rest > 0 or not parts:
                parts.append(str(max(sign * rest, 0)))
            sides.append(" + ".join(parts))
        return tuple(bracketed(side) for side in sides)

    def boolean(self, e: tuple) -> str:
        """A Bool, which is 1 or 0 where a number is wanted."""
        kind = e[0]
        if kind in ("port", "item") and self.ports[e[1]].bits == 1:
            return self.spelled(e[1]) if kind == "port" else self.item(*e[1:])
        if kind == "!":
            return f"(not {self.boolean(e[1])})"
        if kind in ("&&", "||"):
            return f"({self.boolean(e[1])} {kind} {self.boolean(e[2])})"
        if kind in COMPARISONS:
            a, b = self.sides(e)
            return {"==": f"(eqb {a} {b})", "!=": f"(not (eqb {a} {b}))", "<": f"(ltb {a} {b})",
                    ">": f"(ltb {b} {a})", "<=": f"(leb {a} {b})", ">=": f"(leb {b} {a})"}[kind]
        return f"(not (eqb {self.value(e)[0]} 0))"

    def holds(self, e: tuple, wanted: bool = True) -> str:
        """The proposition that an expression is true, or that it is false."""
        kind = e[0]
        if is_constant(e):
            return TRUE if (evaluate(e, {}, self.ports) != 0) == wanted else FALSE
        if kind == "!" or kind == "~" and width(e, self.ports) == 1:
            return self.holds(e[1], not wanted)
        both = kind == "&&" or kind == "&" and width(e, self.ports) == 1
        either = kind == "||" or kind == "|" and width(e, self.ports) == 1
        if both or either:
            parts = [e[1], e[2]]
            while parts[0][0] == kind:  # (a && b) && c needs no inner parentheses
                parts[:1] = parts[0][1:]
            return "(" + (" × " if both == wanted else " ⊎ ").join(self.holds(part, wanted) for part in parts) + ")"
        if kind in COMPARISONS:
            for bit, other in ((e[1], e[2]), (e[2], e[1])):  # a single bit against a number
                if (width(bit, self.ports) == 1 and other[0] == "number" and kind in ("==", "!=")
                        and set(bounds(bit, self.ports, max(1, other[2]))) <= {0, 1}):  # c + d can be 2 in a comparison
                    if other[1] > 1:
                        return FALSE if wanted == (kind == "==") else TRUE
                    return self.holds(bit, wanted == ((kind == "==") == (other[1] == 1)))
            if all(width(part, self.ports) == 1 for part in e[1:]) and kind in ("==", "!=") and any(
                    part[0] != "bits" for part in e[1:]):
                a, b = e[1:]
                same = wanted == (kind == "==")
                return (f"(({self.holds(a)} × {self.holds(b, same)})"
                        f" ⊎ ({self.holds(a, False)} × {self.holds(b, not same)}))")
            a, b = self.sides(e)
            if not wanted:
                kind = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}[kind]
            return {"==": f"({a} ≡ {b})", "!=": f"({a} ≢ {b})", "<": f"({a} < {b})", ">": f"({b} < {a})",
                    "<=": f"({a} ≤ {b})", ">=": f"({b} ≤ {a})"}[kind]
        if kind in ("port", "item") and self.ports[e[1]].bits == 1:
            return f"({self.boolean(e)} ≡ {'true' if wanted else 'false'})"
        return f"({self.value(e)[0]} {'≢' if wanted else '≡'} 0)"

    def shown(self, port: Port) -> str:
        """What the proof calls the value of an output: a field of the result, or the whole result."""
        outputs = self.contract.outputs
        return f"{self.result}.{outputs.index(port)}" if len(outputs) > 1 else self.result

    def output(self, port: Port, e: tuple) -> str:
        """That an output has the value of an expression."""
        name = self.shown(port)
        if port.bits > 1:
            text, top = self.value(self.narrowed(e, port.bits), port.bits)
            return f"({name} ≡ {text})" if top < 2 ** port.bits else f"({name} ≡ {text} % {2 ** port.bits})"
        if e[0] == "number":
            return f"({name} ≡ {'true' if e[1] % 2 else 'false'})"
        if width(e, self.ports) > 1:  # the lowest bit of a word
            return f"(({name} ≡ true) ↔ ({self.value(e)[0]} % 2 ≡ 1))"
        return f"(({name} ≡ true) ↔ {self.holds(e)})"

    def rule(self, rule: Rule) -> str:
        then = " × ".join(self.output(port, rule.then[port.name])
                          for port in self.contract.outputs if port.name in rule.then)
        return f"{self.holds(rule.when)} → {then}"

    def fits(self) -> list[str]:
        """That a word has no more bits than its port."""
        return [f"({self.shown(port)} < {2 ** port.bits})" for port in self.contract.outputs if port.bits > 1]


def bracketed(text: str) -> str:
    """Puts brackets around a text of several words, unless it has them already."""
    depth = 0
    for at, sign in enumerate(text):
        depth += (sign == "(") - (sign == ")")
        if not depth and sign == " " or not depth and sign == ")" and at < len(text) - 1:
            return f"({text})"
    return text


def is_constant(e: tuple) -> bool:
    return e[0] not in ("port", "bits") and all(is_constant(part) for part in e[1:] if isinstance(part, tuple))


def limit_of_sign(bits: int) -> int:
    """The least word whose top bit is set."""
    return 2 ** (bits - 1)
