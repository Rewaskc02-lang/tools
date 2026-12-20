"""Read Rattle proof diagnostics without executing a compiler or a submitted program."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from typing import Iterable, Iterator


# Match actual Rattle diagnostic headers. Ignore build progress and snippets.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_HEADER = re.compile(r"^error: `([^`]+)` has goals that its tactic doesn't prove")
_LOCATION = re.compile(r"^\s*--> (.+):(\d+):(\d+)\s*$")
_GOAL = re.compile(r"^\s+goal ([^\s,]+), line (\d+)\s*:\s*(.*)$")
_VALUE = re.compile(r"`known\.args\.([a-zA-Z_][a-zA-Z_0-9]*)`\s*=\s*`([0-9]+)`")
_END = re.compile(r"^(?:found \d+ errors?|ERROR:|INFO:|error:|\s+if a goal is false)")


@dataclass
class Goal:
    function: str
    path: str | None
    declaration_line: int | None
    name: str
    line: int
    statement: str
    reported_arguments: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """An identifier that survives line moves, for comparisons within a project."""
        text = json.dumps([self.path, self.function, self.name, self.statement], ensure_ascii=False)
        return sha256(text.encode()).hexdigest()

    def record(self) -> dict:
        return {"id": self.key, **asdict(self)}


def parse(lines: Iterable[str]) -> Iterator[Goal]:
    """Extract goals from an unprefixed terminal log, preserving their original order."""
    function = path = declaration = current = None
    reading_values = False
    for raw in lines:
        line = _ANSI.sub("", raw.rstrip("\r\n"))
        if header := _HEADER.match(line):
            if current is not None:
                yield current
            function = header[1]
            path = declaration = current = None
            reading_values = False
            continue
        if not function:
            continue
        if _END.match(line):
            if current is not None:
                yield current
            function = current = None
            continue
        if current is None and (location := _LOCATION.match(line)):
            path, declaration = location[1], int(location[2])
        if match := _GOAL.match(line):
            if current is not None:
                yield current
            current = Goal(function, path, declaration, match[1], int(match[2]),
                           match[3].split(" where ", 1)[0].strip())
            reading_values = False
        elif current is not None:
            if not line.lstrip().startswith("--"):
                reading_values = False
                continue
            if "hypotheses hold" in line or "goal fails" in line:
                reading_values = True
            if reading_values:
                # These are solver values and can omit inputs. Never invent defaults.
                current.reported_arguments.update(_VALUE.findall(line))
    if current is not None:
        yield current


def render(goals: list[Goal], *, as_json: bool) -> str:
    if as_json:
        return json.dumps({
            "schema": "rattle-goals/1",
            "count": len(goals),
            "goals": [goal.record() for goal in goals],
        }, ensure_ascii=False)
    if not goals:
        return "No recognized open goals. Check the compiler exit status separately."
    output = []
    for goal in goals:
        output.append(f"{goal.path or '<unknown>'}:{goal.line}  {goal.function}  {goal.name}")
        output.append(f"  {goal.statement}")
        if goal.reported_arguments:
            values = ", ".join(f"{k}={v}" for k, v in goal.reported_arguments.items())
            output.append(f"  prover reported {values}")
    return "\n".join(output)


@dataclass
class ProofError:
    path: str
    line: int
    column: int
    message: str
    expected: str | None = None
    found: str | None = None


def parse_proof_errors(lines: Iterable[str]) -> Iterator[ProofError]:
    """Read compiler errors attached to AnTT files, including partial diagnostics."""
    message = None
    current = None
    for raw in lines:
        line = _ANSI.sub("", raw.rstrip("\r\n"))
        if _END.match(line):
            if current is not None:
                yield current
            current = None
            message = line[7:] if line.startswith("error: ") else None
            continue
        if message is not None and (location := _LOCATION.match(line)):
            if location[1].endswith(".antt"):
                current = ProofError(location[1], int(location[2]), int(location[3]), message)
            message = None
            continue
        if current is not None:
            match = re.fullmatch(r"\s*(expected type|but this has type) `(.*)`\s*", line)
            if match and match[1] == "expected type":
                current.expected = match[2]
            elif match:
                current.found = match[2]
    if current is not None:
        yield current


def render_proof_errors(errors: list[ProofError], *, as_json: bool) -> str:
    if as_json:
        return json.dumps({
            "schema": "rattle-proof-errors/1",
            "count": len(errors),
            "errors": [asdict(item) for item in errors],
        }, ensure_ascii=False)
    if not errors:
        return "No recognized AnTT errors. Check the compiler exit status separately."
    output = []
    for item in errors:
        output.append(f"{item.path}:{item.line}:{item.column}  {item.message}")
        if item.expected:
            output.append(f"  expected  {item.expected}")
        if item.found:
            output.append(f"  found     {item.found}")
    return "\n".join(output)


def main(argv=None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("log", nargs="?", type=Path, help="compiler log, default stdin")
    cli.add_argument("--json", action="store_true", help="write one structured JSON object")
    cli.add_argument("--proof-errors", action="store_true",
                     help="show errors attached to AnTT files instead of open goals")
    cli.add_argument("--fail-on-goals", action="store_true",
                     help="exit 1 if the selected diagnostic kind was found")
    args = cli.parse_args(argv)
    reader = parse_proof_errors if args.proof_errors else parse
    formatter = render_proof_errors if args.proof_errors else render
    try:
        if args.log is None:
            goals = list(reader(sys.stdin))
        else:
            with args.log.open(encoding="utf-8", errors="replace") as stream:
                goals = list(reader(stream))
    except OSError as exc:
        cli.error(str(exc))
    print(formatter(goals, as_json=args.json))
    return int(bool(goals) and args.fail_on_goals)


if __name__ == "__main__":
    sys.exit(main())
