"""Summarize contract changes between two commits as Markdown, for a CI job."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from rattle_contracts import (
    ContractError,
    Declaration,
    Function,
    _render_diff,
    compare,
    compare_declarations,
    outline,
)

_LIMIT = 60_000  # GitHub drops a step summary that is over 1 MiB, and nobody reads one that long.


def _git(repo: Path, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if done.returncode:
        raise ContractError(done.stderr.decode("utf-8", "replace").strip() or "git failed")
    return done.stdout


def changed_files(repo: Path, base: str, head: str) -> Iterator[tuple[str | None, str | None]]:
    """Yield old and new paths of each changed Rattle file. A missing side is None."""
    raw = _git(repo, "diff", "--name-status", "-z", "-M", base, head, "--", "*.rt")
    fields = iter(raw.decode("utf-8", "surrogateescape").split("\0"))
    for status in fields:
        if not status:
            return
        old = next(fields)
        if status[0] in "RC":
            yield old, next(fields)
        else:
            yield (None if status[0] == "A" else old), (None if status[0] == "D" else old)


def _fenced(lines: Sequence[str], language: str = "") -> str:
    """Use a fence that is longer than any run of backticks in the source."""
    text = "\n".join(lines)
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}{language}\n{text}\n{fence}"


def _declaration_diff(before: Declaration | None, after: Declaration | None) -> Iterator[str]:
    """Show bounded excerpts at the first differing line of a declaration."""
    left, right = (d.text.splitlines() if d else [] for d in (before, after))
    offset = 0
    for a, b in zip(left, right):
        if a != b:
            break
        offset += 1
    # Include one context line for a pure insertion or removal at the end.
    start = max(0, offset - 1)
    if start:
        yield f"        ... {start} unchanged lines"
    for sign, item, lines in (("-", before, left), ("+", after, right)):
        if item is None:
            continue
        for number, line in enumerate(lines[start:start + 10], item.span.start.line + start):
            shown = line if len(line) <= 240 else line[:237] + "..."
            yield f"{sign} {number:>4}  {shown}"
        remaining = len(lines) - start - 10
        if remaining > 0:
            yield f"{sign}       ... {remaining} more lines"


# Ignore ordinary private helpers. Public signatures and totality
# promises still matter when no requires/ensures clause was written.
def _needs_review(fn: Function, declarations: Sequence[Declaration]) -> bool:
    if fn.clauses or fn.signature.public or "total" in fn.signature.attributes:
        return True
    return any(
        item.kind == "mark" and item.name.endswith("#![total]")
        and fn.name.startswith(item.name.removesuffix("#![total]"))
        for item in declarations
    )


def report(repo: Path, base: str, head: str) -> tuple[str, int, int]:
    """Return the summary, how many files changed a contract, and how many were unreadable."""
    start = _git(repo, "merge-base", base, head).decode().strip()
    sections, unreadable, count = [], [], 0
    for old, new in changed_files(repo, start, head):
        count += 1
        name = new or old
        try:
            sides = [
                outline(_git(repo, "show", f"{commit}:{path}").decode("utf-8"), path)
                if path
                else ((), ())
                for commit, path in ((start, old), (head, new))
            ]
        except (ContractError, UnicodeDecodeError) as error:
            detail = str(error)
            unreadable.append(detail if detail.startswith(f"{name}:") else f"{name}: {detail}")
            continue
        (before, before_others), (after, after_others) = sides
        changes = tuple(
            c for c in compare(before, after)
            if c.kind == "modified" or _needs_review(
                c.before or c.after, before_others if c.before else after_others
            )
        )
        others = compare_declarations(before_others, after_others)
        if not (changes or others):
            continue
        left, right = old or "/dev/null", new or "/dev/null"
        lines = list(_render_diff(left, right, changes)) if changes else [f"--- {left}", f"+++ {right}"]
        if others:
            previous = {(d.kind, d.name): d for d in before_others}
            for change, item in others:
                lines.append(f"@@ {item.kind} {item.name} {change} @@")
                old_item = previous.get((item.kind, item.name))
                lines.extend(_declaration_diff(old_item, None if change == "removed" else item))
        sections.append(_fenced(lines, "diff"))
    text = ["## Rattle contract changes", ""]
    if sections:
        text.append(f"{len(sections)} of {count} changed `.rt` files need a contract review.")
    elif unreadable:
        text.append(f"Review incomplete. Could not read {len(unreadable)} of {count} changed `.rt` files.")
    else:
        text.append(f"No contract changes in {count} changed `.rt` files.")
    for section in sections:
        text += ["", section]
    if unreadable:
        text += ["", "These files could not be read, so check them by hand.", ""]
        text.append(_fenced(unreadable))
    text += [
        "",
        ("This compares text and does not run the compiler. Contracts on closures and nested "
         "functions inside a body are not compared."),
        "",
    ]
    result = "\n".join(text)
    if len(result) > _LIMIT:
        result = (
            f"## Rattle contract changes\n\n{len(sections)} of {count} changed `.rt` files need a "
            f"contract review and {len(unreadable)} could not be read. The full diff is too long "
            "to show here. Run `rattle-contracts diff --whole-file` on each file.\n"
        )
    return result, len(sections), len(unreadable)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exits 2 on errors, and 1 with --fail-on-change if anything needs a review.",
    )
    parser.add_argument("base", help="commit that the change starts from")
    parser.add_argument("head", help="commit to review")
    parser.add_argument("--repo", type=Path, default=Path("."), help="path to the checkout")
    parser.add_argument("--fail-on-change", action="store_true")
    args = parser.parse_args(argv)
    if args.base.startswith("-") or args.head.startswith("-"):
        parser.error("a commit can't start with a dash")
    try:
        text, changed, unreadable = report(args.repo, args.base, args.head)
    except ContractError as error:
        print(f"pull_request: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(text.encode("utf-8", "replace"))
    return int(args.fail_on_change and bool(changed or unreadable))


if __name__ == "__main__":
    raise SystemExit(main())
