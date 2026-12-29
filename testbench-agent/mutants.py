"""Small mistakes made by a program instead of by us: one sign or one bit of a circuit is changed at a time."""
import random
import re

from rules import read_ports
from simulate import responses

MOST = 20  # mutants of one circuit
SWAPS = {"&&": "||", "||": "&&", "==": "!=", "!=": "==", ">=": ">", ">": ">=", "<": "<=", "+": "-", "-": "+", "&": "|", "|": "&",
         "^": "|", "!": "", "~": ""}
PLACES = re.compile(r"(?P<comment>//.*)|(?P<word>\d+'b[01]+)|(?P<code>\d+'d\d+)|(?P<index>(?<=\w)\[\d+\])"
                    r"|(?P<keep><=|<<|>>|\+\+|--|\+:|-:)|(?P<sign>&&|\|\||==|!=|>=|[<>+\-&|^!~])")


def candidates(source: str) -> list[tuple[str, str]]:
    """Every mutant that these edits can make, with its name. The module's header stays as it is."""
    start, found = re.search(r"\)\s*;", source).end(), []
    for place in PLACES.finditer(source, start):
        old, news = place[0], []
        if place.lastgroup == "sign":
            news = [SWAPS[old]]
        elif place.lastgroup == "word":
            size, digits = old.split("'b")
            news = [f"{size}'b{digits[:n]}{1 - int(digit)}{digits[n + 1:]}" for n, digit in enumerate(digits)]
        elif place.lastgroup == "code":
            size, digits = old.split("'d")
            news = [f"{size}'d{(int(digits) + 1) % 2 ** int(size)}"]
        elif place.lastgroup == "index":
            news = [f"[{int(old[1:-1]) - 1}]"] if old != "[0]" else ["[1]"]
        line = source.count("\n", 0, place.start()) + 1
        found += [(f"line {line}: {old} becomes {new or 'nothing'} at {place.start()}",
                   source[:place.start()] + new + source[place.end():]) for new in news]
    return found


def mutants(source: str, seed: int = 0) -> dict[str, str]:
    """A random choice of the mutants that build and that differ from the circuit for at least one input."""
    name, inputs, outputs = read_ports(source)
    made = candidates(source)
    random.Random(seed).shuffle(made)

    def differing(part: list[tuple[str, str]]) -> dict[str, str]:
        try:
            good, *rest = responses(name, inputs, outputs, [source, *(text for _, text in part)])
        except RuntimeError:  # one of them doesn't build
            half = len(part) // 2
            return differing(part[:half]) | differing(part[half:]) if half else {}
        return {title: text for (title, text), answers in zip(part, rest) if answers != good}

    found: dict[str, str] = {}
    while made and len(found) < MOST:
        found |= differing(made[:MOST])
        made = made[MOST:]
    return dict(list(found.items())[:MOST])
