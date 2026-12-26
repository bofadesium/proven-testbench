"""Circuits with one planted bug each. A bug is a list of edits, which have to fit exactly one place in the circuit."""
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Bug:
    name: str
    edits: tuple[tuple[str, str], ...]  # (old text, new text)

    def plant(self, source: str) -> str:
        """Finds every place in the original text first, so that one edit can't change what another one looks for."""
        places = []
        for old, new in self.edits:
            if source.count(old) != 1:
                raise ValueError(f"{self.name}: {old!r} occurs {source.count(old)} times")
            places.append((source.index(old), old, new))
        for at, old, new in sorted(places, reverse=True):
            source = source[:at] + new + source[at + len(old):]
        return source


def bugs_of(folder: Path) -> list[Bug]:
    return [Bug(item["name"], tuple(tuple(edit) for edit in item["edits"]))
            for item in json.loads((folder / "bugs.json").read_text())]


def versions_of(folder: Path) -> tuple[str, dict[str, str]]:
    """The correct circuit in a folder, and its versions with a bug, by the name of the bug.

    A circuit that came with a bug of its own has a correct version beside it, in fixed.sv.
    """
    circuit, fixed = folder / f"{folder.name}.sv", folder / "fixed.sv"
    good = (fixed if fixed.exists() else circuit).read_text()
    buggy = {bug.name: bug.plant(good) for bug in bugs_of(folder)}
    if fixed.exists():
        buggy["The bug that the circuit came with"] = circuit.read_text()
    return good, buggy
