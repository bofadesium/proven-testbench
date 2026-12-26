"""Tries a fact about a circuit's registers on a simulated run, before AnTT looks for its proof.

A fact that is false in the run is wrong, and the run shows where. That says more than a failed proof, which may only mean
that another fact is missing. What this reader doesn't understand is left to AnTT.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass

TOKEN = re.compile(r"\s*(\d+|«[^»]*»|[^\W\d][\w.]*|&&|\|\||[→↔⊎×≡≢<≤+*/%^():-])")
LEVELS = {"→": -1, "↔": 0, "⊎": 1, "×": 2, "≡": 4, "≢": 4, "||": 30, "&&": 35, "<": 50, "≤": 50, "+": 65, "-": 65, "*": 70,
          "/": 70, "%": 70, "^": 75}  # how tightly AnTT's library has each operator bind
TO_THE_RIGHT = {"→", "⊎", "×", "^"}  # a → b → c is a → (b → c)
ALONE = {"↔", "≡", "≢", "<", "≤"}  # a ≡ b ≡ c is a mistake
NUMBERS = 100  # that a fact about all numbers is tried for
SHOWN = 10  # of these numbers, when a fact is false


class Unclear(Exception):
    """A text or a value that this reader doesn't know."""


@dataclass
class State:
    """What a simulated run has before one step."""
    counts: dict[str, int]
    lists: dict[str, list[int]]
    registers: dict[str, int]
    memories: dict[str, list[int]]


def parse(text: str) -> tuple:
    """Nested tuples: the kind, the text, and the parts."""
    tokens, at, text = [], 0, text.strip()
    while at < len(text):
        match = TOKEN.match(text, at)
        if not match:
            raise Unclear(text[at:])
        tokens.append((match[1], match.start(1), match.end(1)))
        at = match.end()
    tokens.append(("", len(text), len(text)))
    place = 0

    def take(expected=None):
        nonlocal place
        token = tokens[place]
        if not token[0] or expected and token[0] != expected:
            raise Unclear(text)
        place += 1
        return token

    def since(start):
        return text[tokens[start][1]:tokens[place - 1][2]]

    def atom():
        start = place
        token = take()[0]
        if token == "(":
            inner = expression(-1)
            take(")")
            return inner
        if token.isdigit():
            return "number", token, int(token)
        if token in LEVELS or token in (")", ":", "if", "then", "else"):
            raise Unclear(text)
        return "name", since(start), token.strip("«»")

    def expression(least):
        start = place
        if [token[0] for token in tokens[place:place + 1] + tokens[place + 2:place + 5]] == ["(", ":", "ℕ", ")"]:
            take()
            name = take()[0]
            for sign in (":", "ℕ", ")", "→"):
                take(sign)
            left = expression(-1)
            return "all", since(start), name, left
        if tokens[place][0] == "if":
            parts = []
            for word in ("if", "then", "else"):
                take(word)
                parts.append(expression(0))
            return "if", since(start), *parts
        left = atom()
        while tokens[place][0] not in ("", ")", ":", "then", "else", *LEVELS):
            left = ("apply", None, left, atom())
            left = ("apply", since(start), *left[2:])
        while tokens[place][0] in LEVELS and LEVELS[tokens[place][0]] >= least:
            sign = take()[0]
            right = expression(LEVELS[sign] + (sign not in TO_THE_RIGHT))
            if sign in ALONE and LEVELS[sign] in (LEVELS.get(left[0]), LEVELS.get(right[0])):
                raise Unclear(text)
            left = (sign, since(start), left, right)
        return left

    result = expression(-1)
    if tokens[place][0]:
        raise Unclear(text)
    return result


KNOWN = {"true": True, "false": False, "eqb": lambda a: lambda b: a == b, "ltb": lambda a: lambda b: a < b,
         "leb": lambda a: lambda b: a <= b, "not": lambda a: not a, "bit": lambda a: int(bool(a)),
         "min": lambda a: lambda b: min(a, b), "max": lambda a: lambda b: max(a, b)}
OPERATORS = {"≡": lambda a, b: a == b, "≢": lambda a, b: a != b, "<": lambda a, b: a < b, "≤": lambda a, b: a <= b,
             "+": lambda a, b: a + b, "-": lambda a, b: max(a - b, 0), "*": lambda a, b: a * b, "/": lambda a, b: a // b,
             "%": lambda a, b: a % b, "^": lambda a, b: a ** b, "↔": lambda a, b: a == b}


def word(words: list[int], what: str) -> Callable[[int], int]:
    def at(number):
        if number >= len(words):
            raise Unclear(f"{what} has no word {number}")
        return words[number]
    return at


def value(e: tuple, state: State, numbers: dict[str, int]):
    """The value of an expression, or whether a statement is true. A single bit may be 0 or False, which Python takes as equal."""
    kind, _, *parts = e
    if kind == "number":
        return parts[0]
    if kind == "name":
        name = parts[0]
        own = name.removeprefix("s.").strip("«»")
        if name in numbers:
            return numbers[name]
        if name == "past":
            return name
        if name.startswith("s.") and own in state.registers:
            return state.registers[own]
        if name.startswith("s.") and own in state.memories:
            return word(state.memories[own], name)
        if name in state.counts:
            return lambda past: state.counts[name]
        if name in state.lists:
            return lambda past: lambda number: state.lists[name][number] if number < len(state.lists[name]) else 0
        if name in KNOWN:
            return KNOWN[name]
        raise Unclear(name)
    if kind == "all":
        return all(value(parts[1], state, numbers | {parts[0]: number}) for number in range(NUMBERS))
    if kind == "→":
        return not value(parts[0], state, numbers) or value(parts[1], state, numbers)
    if kind in ("×", "&&"):
        return value(parts[0], state, numbers) and value(parts[1], state, numbers)
    if kind in ("⊎", "||"):
        return value(parts[0], state, numbers) or value(parts[1], state, numbers)
    if kind == "if":
        return value(parts[1 if value(parts[0], state, numbers) else 2], state, numbers)
    a, b = (value(part, state, numbers) for part in parts)
    return a(b) if kind == "apply" else OPERATORS[kind](a, b)


def mistake(e: tuple, states: list[State], numbers: dict[str, int]) -> str:
    """The part of a false statement that is wrong. Of several states, the first one is where it is false."""
    kind, text, *parts = e
    if kind == "all":
        number = next(n for n in range(NUMBERS) if not value(parts[1], states[0], numbers | {parts[0]: n}))
        return f"for {parts[0]} = {number}, {mistake(parts[1], states, numbers | {parts[0]: number})}"
    if kind == "→":
        return mistake(parts[1], states, numbers)
    if kind == "×":
        return mistake(parts[bool(value(parts[0], states[0], numbers))], states, numbers)
    if kind in ("≡", "≢", "<", "≤"):
        shown = []
        for part, other in zip(parts, reversed(parts)):
            values = {str(value(part, state, numbers)) for state in states}
            if part[0] != "number" and part[1] not in KNOWN:
                shown.append(f"{part[1]} is {values.pop() if len(values) == 1 else '?'}")
            if kind == "≡" and part[0] == "apply" and part[2][0] == "name":  # a word of memory, which may be somewhere else
                words = states[0].memories.get(part[2][2].removeprefix("s."), [])
                at = [str(number) for number, one in enumerate(words) if one == value(other, states[0], numbers)]
                if len(at) == 1:
                    shown.append(f"{words[int(at[0])]} is at address {at[0]}, not at {value(part[3], states[0], numbers)}")
        return f"{text} is wrong, because {' and '.join(shown)}"
    return f"{text} is wrong"


def words_in(e: tuple, states: list[State]) -> list[str]:
    """What the memories and lists hold that a statement is about."""
    if e[0] != "name":
        return [found for part in e[2:] if isinstance(part, tuple) for found in words_in(part, states)]
    name = e[2]
    for holders in ([state.lists for state in states], [state.memories for state in states]):
        words = [holder.get(name.removeprefix("s.").strip("«»")) for holder in holders]
        if words[0]:
            return [f"{name} has the words " + ", ".join(str(one[0]) if len(set(one)) == 1 else "?" for one in zip(*words))]
    return []


def places(e: tuple, runs: list[list[State]]) -> dict[int, int]:
    """For a fact that a memory has certain words, one for each number k: the address at which the runs have word k."""
    if e[0] != "all":
        return {}
    conditions, statement, found = [], e[3], {}
    while statement[0] == "→":
        conditions.append(statement[2])
        statement = statement[3]
    if statement[0] == "≡":
        left, right = statement[2:]
        for one, other in ((left, right), (right, left)):
            memory = one[2][2].removeprefix("s.") if one[0] == "apply" and one[2][0] == "name" else ""
            for states in zip(*runs) if memory in runs[0][0].memories else ():
                contents = list(zip(*(state.memories[memory] for state in states)))
                for number in range(NUMBERS):
                    if all(value(condition, states[0], {e[2]: number}) for condition in conditions):
                        wanted = value(other, states[0], {e[2]: number})
                        at = [address for address, words in enumerate(contents) if set(words) == {wanted}]
                        if len(at) == 1:
                            found.setdefault(number, at[0])
    return found


def false_in(fact: str, runs: list[list[State]]) -> tuple[int, str] | None:
    """The first step before which a fact is false in one of the runs, and why. The runs have the same inputs."""
    try:
        e = parse(fact)
        for number, states in enumerate(zip(*runs), 1):
            for state in states:
                if not value(e, state, {}):
                    says, at = [mistake(e, [state, *states], {})], places(e, runs)
                    there = [f"{name} past is {count}" for name, count in state.counts.items()] + words_in(e, states)
                    if there:
                        says.append("There " + " and ".join(dict.fromkeys(there)))
                    if len(at) > 1:
                        says.append("In the whole run the right words are at address "
                                    + ", ".join(f"{at[k]} for {e[2]} = {k}" for k in sorted(at)[:SHOWN]))
                    return number, ". ".join(says)
    except (Unclear, ZeroDivisionError, TypeError):
        pass
    return None
