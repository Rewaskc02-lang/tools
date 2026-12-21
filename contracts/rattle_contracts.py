"""Read and compare Rattle function headers without running any source."""

from __future__ import annotations

import argparse
import json
import re
import sys
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import NoReturn


class ContractError(ValueError):
    """The input falls outside the supported declaration syntax."""


@dataclass(frozen=True)
class Position:
    line: int
    column: int
    offset: int


@dataclass(frozen=True)
class Span:
    """Half-open range of Unicode code points in the original source."""

    start: Position
    end: Position


@dataclass(frozen=True)
class Parameter:
    name: str
    type: str


@dataclass(frozen=True)
class Signature:
    public: bool
    attributes: tuple[str, ...]
    parameters: tuple[Parameter, ...]
    return_type: str | None
    text: str = field(compare=False)
    span: Span = field(compare=False)


@dataclass(frozen=True)
class Clause:
    kind: str
    label: str | None
    expression: str = field(compare=False)
    text: str = field(compare=False)
    span: Span = field(compare=False)
    _tokens: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True)
class CrateAttribute:
    name: str
    text: str = field(compare=False)
    span: Span = field(compare=False)


@dataclass(frozen=True)
class GhostImport:
    module: str
    names: tuple[str, ...]
    text: str = field(compare=False)
    span: Span = field(compare=False)


@dataclass(frozen=True)
class Function:
    name: str
    signature: Signature
    clauses: tuple[Clause, ...]
    stub: bool = field(compare=False)
    text: str = field(compare=False)
    span: Span = field(compare=False)
    crate_attributes: tuple[CrateAttribute, ...] = ()
    ghost_imports: tuple[GhostImport, ...] = ()

    def as_stub(self) -> str:
        """Include file-level contract context without changing the original header span."""
        prefix = [item.text for item in (*self.crate_attributes, *self.ghost_imports)]
        return "\n".join([*prefix, self.text + ";"])


@dataclass(frozen=True)
class Change:
    name: str
    kind: str
    fields: tuple[str, ...]
    before: Function | None
    after: Function | None


@dataclass(frozen=True)
class _Token:
    value: str
    start: int
    end: int


# Keep compound operators, identifiers and literals atomic. For example, a
# comment between two names must never collapse them into one identifier.
_TOKEN = re.compile(
    r"(?P<trivia>\s+|//[^\r\n]*)"
    r"|(?P<block>/\*)|\*/"
    r'|(?P<raw>r#*")'
    r'|"(?:[^"\\]|\\[\s\S])*"'
    r"|'(?:[^'\\\r\n]|\\[^\r\n])'"
    r"|\w+|::|->|=>|==|!=|<=|>=|&&|\|\||\.\.=|\.\.|<<|>>|[^\s]"
)
_COMMENT = re.compile(r"/\*|\*/")
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_PAIRS = {"(": ")", "{": "}", "[": "]"}
_KEYWORDS = {"fn", "pub", "use", "requires", "ensures", "ghost"}
_IMPORT_SCOPE = (
    "Ghost imports are compared by module and names. "
    "Ordinary use imports and imported definitions are not compared."
)


class _Parser:
    def __init__(self, source: str, path: str):
        self.source = source
        self.path = path
        self.lines = [0, *(m.end() for m in re.finditer(r"\r\n?|\n", source))]
        invalid = re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", source)
        if invalid:
            self.fail("unsupported control character", invalid.start())
        self.tokens = list(self.lex())
        self.index = 0

    def position(self, offset: int) -> Position:
        line = bisect_right(self.lines, offset)
        return Position(line, offset - self.lines[line - 1] + 1, offset)

    def fail(self, message: str, offset: int | None = None) -> NoReturn:
        pos = self.position(self.current.start if offset is None else offset)
        raise ContractError(f"{self.path}:{pos.line}:{pos.column}: {message}")

    def lex(self) -> Iterator[_Token]:
        source = self.source
        i = 0
        while i < len(source):
            match = _TOKEN.match(source, i)
            assert match is not None
            value = match.group()
            end = match.end()
            if match.lastgroup == "block":
                depth = 1
                for marker in _COMMENT.finditer(source, end):
                    depth += 1 if marker.group() == "/*" else -1
                    if not depth:
                        end = marker.end()
                        break
                else:
                    self.fail("unclosed block comment", i)
            elif match.lastgroup == "raw":
                terminator = '"' + value[1:-1]
                close = source.find(terminator, end)
                if close < 0:
                    self.fail("unclosed raw string", i)
                end = close + len(terminator)
                yield _Token(source[i:end], i, end)
            elif value == "*/":
                self.fail("unexpected block comment terminator", i)
            elif value in {'"', "'"}:
                self.fail("unclosed or unsupported quoted literal", i)
            elif match.lastgroup != "trivia":
                yield _Token(value, i, end)
            i = end
        yield _Token("", i, i)

    @property
    def current(self) -> _Token:
        return self.tokens[self.index]

    def accept(self, value: str) -> bool:
        if self.current.value != value:
            return False
        self.index += 1
        return True

    def expect(self, value: str) -> None:
        if not self.accept(value):
            self.fail(f"expected {value!r}, found {self.current.value!r}")

    def name(self, context: str) -> str:
        value = self.current.value
        if not _NAME.fullmatch(value) or value in _KEYWORDS:
            self.fail(f"expected {context}, found {value!r}")
        self.index += 1
        return value

    def excerpt(self, start: int) -> tuple[str, Span]:
        end = self.tokens[self.index - 1].end
        return self.source[start:end], Span(self.position(start), self.position(end))

    def group(self) -> None:
        """Consume a balanced group without recursively interpreting its contents."""
        stack = [self.current]
        self.index += 1
        while stack:
            token = self.current
            if not token.value:
                self.fail(f"unclosed {stack[-1].value!r}", stack[-1].start)
            if token.value in _PAIRS:
                stack.append(token)
            elif token.value in _PAIRS.values():
                expected = _PAIRS[stack.pop().value]
                if token.value != expected:
                    self.fail(f"expected {expected!r}, found {token.value!r}")
            self.index += 1

    def use(self) -> None:
        self.name("import name")
        while self.accept("::"):
            if self.accept("{"):
                self.name("import name")
                while self.accept(",") and self.current.value != "}":
                    self.name("import name")
                self.expect("}")
                break
            self.name("import name")
        self.expect(";")

    def ghost_import(self, bound: set[str]) -> GhostImport:
        """Only accept an explicit list of names from one dotted module."""
        start = self.current.start
        self.expect("ghost")
        self.expect("{")
        self.expect("from")
        module = self.name("ghost module name")
        while self.accept("."):
            module += "." + self.name("ghost module name")
        self.expect("use")
        names = []
        while True:
            token = self.current
            name = self.name("ghost import name")
            if name in bound:
                self.fail(f"duplicate ghost import {name!r}", token.start)
            bound.add(name)
            names.append(name)
            if not self.accept(","):
                break
        self.expect("}")
        self.expect(";")
        return GhostImport(module, tuple(names), *self.excerpt(start))

    def type_name(self, depth: int = 0) -> str:
        if depth > 64:
            self.fail("type nesting exceeds 64 levels")
        if self.accept("("):
            items = []
            while self.current.value != ")":
                items.append(self.type_name(depth + 1))
                if not self.accept(","):
                    if len(items) == 1:
                        self.fail("expected ',' in single-element tuple type")
                    break
            self.expect(")")
            return "(" + ", ".join(items) + (",)" if len(items) == 1 else ")")
        name = self.name("type name")
        while self.accept("::"):
            name += "::" + self.name("type name")
        if name in {"MaybeNan", "core::num::MaybeNan"}:
            self.expect("<")
            if self.current.value not in {"f32", "f64"}:
                self.fail("expected f32 or f64 as the MaybeNan argument")
            name += f"<{self.current.value}>"
            self.index += 1
            self.expect(">")
        elif self.current.value == "<":
            self.fail(f"unsupported generic type {name!r}")
        return name

    def signature(self) -> tuple[str, Signature]:
        start = self.current.start
        attributes = []
        while self.accept("#"):
            self.expect("[")
            attributes.append(self.name("attribute name"))
            self.expect("]")
        public = self.accept("pub")
        self.expect("fn")
        name = self.name("function name")
        self.expect("(")
        parameters = []
        names = set()
        while self.current.value != ")":
            token = self.current
            param = self.name("parameter name")
            if param in names:
                self.fail(f"duplicate parameter {param!r}", token.start)
            names.add(param)
            self.expect(":")
            parameters.append(Parameter(param, self.type_name()))
            if not self.accept(","):
                break
        self.expect(")")
        result = self.type_name() if self.accept("->") else None
        return name, Signature(
            public, tuple(attributes), tuple(parameters), result, *self.excerpt(start)
        )

    def clause(self) -> Clause:
        keyword = self.current
        self.index += 1
        label = None if self.current.value == "{" else self.name("clause label or '{'")
        opening = self.current
        if opening.value != "{":
            self.fail(f"expected '{{' after {keyword.value} clause label")
        first = self.index + 1
        self.group()
        if first == self.index - 1:
            self.fail(f"empty {keyword.value} clause", opening.start)
        terms = tuple(t.value for t in self.tokens[first : self.index - 1])
        expr = self.source[opening.end : self.tokens[self.index - 1].start].strip()
        return Clause(keyword.value, label, expr, *self.excerpt(keyword.start), terms)

    def function(
        self, attributes: tuple[CrateAttribute, ...], imports: tuple[GhostImport, ...]
    ) -> Function:
        start = self.current.start
        name, signature = self.signature()
        clauses = []
        labels = set()
        while self.current.value in {"requires", "ensures"}:
            clause = self.clause()
            if clause.label:
                key = clause.kind, clause.label
                if key in labels:
                    self.fail(
                        f"duplicate {clause.kind} label {clause.label!r}", clause.span.start.offset
                    )
                labels.add(key)
            clauses.append(clause)
        text, span = self.excerpt(start)
        stub = self.accept(";")
        if not stub:
            if self.current.value != "{":
                self.fail("expected a clause, function body '{...}' or provider stub ';'")
            self.group()
        return Function(name, signature, tuple(clauses), stub, text, span, attributes, imports)

    def parse(self) -> tuple[Function, ...]:
        functions = {}
        attributes = ()
        imports = []
        bound = set()
        while self.current.value:
            if self.current.value == "#" and self.tokens[self.index + 1].value == "!":
                if self.index:
                    self.fail("crate attribute must be first and appear only once")
                start = self.current.start
                for token in ("#", "!", "[", "total", "]"):
                    self.expect(token)
                attributes = (CrateAttribute("total", *self.excerpt(start)),)
                continue
            if self.accept("use"):
                self.use()
                continue
            if self.current.value == "ghost":
                if functions:
                    self.fail("ghost imports must precede function declarations")
                imports.append(self.ghost_import(bound))
                continue
            if self.current.value not in {"#", "pub", "fn"}:
                self.fail(f"unsupported top-level item {self.current.value!r}")
            function = self.function(attributes, tuple(imports))
            if function.name in functions:
                self.fail(f"duplicate function {function.name!r}", function.span.start.offset)
            functions[function.name] = function
        if not functions:
            self.fail("expected at least one function declaration")
        return tuple(functions.values())


def parse(source: str, path: str = "<input>") -> tuple[Function, ...]:
    """Read a complete Rattle source file or semicolon-terminated provider stubs."""
    return _Parser(source, path).parse()


def _changed_fields(before: Function, after: Function) -> tuple[str, ...]:
    fields = [
        key
        for key in ("public", "attributes", "parameters", "return_type")
        if getattr(before.signature, key) != getattr(after.signature, key)
    ]
    if before.crate_attributes != after.crate_attributes:
        fields.append("crate_attributes")
    if before.ghost_imports != after.ghost_imports:
        fields.append("ghost_imports")
    if before.clauses != after.clauses:
        groups = [
            kind
            for kind in ("requires", "ensures")
            if [c for c in before.clauses if c.kind == kind]
            != [c for c in after.clauses if c.kind == kind]
        ]
        fields.extend(groups or ["clause_order"])
    return tuple(fields)


def compare(before: Sequence[Function], after: Sequence[Function]) -> tuple[Change, ...]:
    """Match declarations by name. Preserve clause order and token boundaries."""
    old = {f.name: f for f in before}
    new = {f.name: f for f in after}
    if len(old) != len(before) or len(new) != len(after):
        raise ContractError("each comparison input must have unique function names")
    changes = []
    for name in sorted(old.keys() | new.keys()):
        left, right = old.get(name), new.get(name)
        if left == right:
            continue
        if left is None or right is None:
            kind = "added" if left is None else "removed"
            changes.append(Change(name, kind, (), left, right))
        else:
            changes.append(Change(name, "modified", _changed_fields(left, right), left, right))
    return tuple(changes)


def _summary(path: str, function: Function) -> str:
    sig = function.signature
    prefix = "".join(f"#![{attr.name}] " for attr in function.crate_attributes)
    prefix += "".join(f"#[{attr}] " for attr in sig.attributes)
    if sig.public:
        prefix += "pub "
    params = ", ".join(f"{p.name}: {p.type}" for p in sig.parameters)
    result = f" -> {sig.return_type}" if sig.return_type else ""
    requires = sum(c.kind == "requires" for c in function.clauses)
    ensures = len(function.clauses) - requires
    suffix = "  [stub]" if function.stub else ""
    if function.ghost_imports:
        suffix += f"  [ghost imports: {len(function.ghost_imports)}]"
    return (
        f"{path}:{function.span.start.line}  {prefix}fn {function.name}({params}){result}"
        f"  {requires} requires, {ensures} ensures{suffix}"
    )


def _marked(
    sign: str, fragment: CrateAttribute | GhostImport | Signature | Clause
) -> Iterator[str]:
    start = fragment.span.start
    for number, text in enumerate(fragment.text.splitlines(), start.line):
        if number > start.line:
            indent = min(start.column - 1, len(text) - len(text.lstrip(" \t")))
            text = text[indent:]
        yield f"{sign} {number:>4}  {text}"


def _fragments(
    function: Function | None,
) -> tuple[CrateAttribute | GhostImport | Signature | Clause, ...]:
    if function is None:
        return ()
    return (
        *function.crate_attributes,
        *function.ghost_imports,
        function.signature,
        *function.clauses,
    )


def _render_diff(old: str, new: str, changes: Sequence[Change]) -> Iterator[str]:
    if not changes:
        yield "No signature or contract changes."
        return
    yield f"--- {old}"
    yield f"+++ {new}"
    for change in changes:
        fields = f" ({', '.join(change.fields)})" if change.fields else ""
        yield f"@@ {change.name} {change.kind}{fields} @@"
        left, right = _fragments(change.before), _fragments(change.after)
        matcher = SequenceMatcher(None, left, right, autojunk=False)
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag != "equal":
                for part in left[a:b]:
                    yield from _marked("-", part)
                for part in right[c:d]:
                    yield from _marked("+", part)


def _read(path: str, public: bool) -> tuple[Function, ...]:
    try:
        data = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
        source = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ContractError(f"{path}: {error}") from error
    functions = parse(source, path)
    return tuple(f for f in functions if f.signature.public or not public)


def _record(item: Function | Change) -> dict:
    return asdict(
        item,
        dict_factory=lambda pairs: {key: value for key, value in pairs if not key.startswith("_")},
    )


def _run(args: argparse.Namespace) -> int:
    report = {"schema": "rattle-contracts/1", "command": args.command, "public": args.public}
    if args.command == "diff":
        if args.old == args.new == "-":
            raise ContractError("only one input can be stdin")
        old, new = _read(args.old, args.public), _read(args.new, args.public)
        changes = compare(old, new)
        if args.json:
            report.update(
                old=args.old,
                new=args.new,
                import_scope=_IMPORT_SCOPE,
                count=len(changes),
                changes=[_record(c) for c in changes],
            )
        else:
            for line in _render_diff(args.old, args.new, changes):
                print(line)
            if any(fn.ghost_imports for fn in (*old, *new)):
                print(_IMPORT_SCOPE)
        status = int(bool(changes))
    else:
        functions = _read(args.file, args.public)
        if args.command == "show":
            functions = tuple(f for f in functions if f.name == args.name)
            if not functions:
                raise ContractError(f"{args.file}: no matching function {args.name!r}")
        if args.json:
            report.update(
                path=args.file, count=len(functions), functions=[_record(f) for f in functions]
            )
        elif args.command == "show":
            print(functions[0].as_stub())
        else:
            for function in functions:
                print(_summary(args.file, function))
            if not functions:
                print("No public functions.")
        status = 0
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return status


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rattle-contracts",
        description="Inspect Rattle signatures and clauses offline. Use - to read stdin.",
        epilog="Diff exits 1 for syntactic changes. All commands exit 2 on errors.",
    )
    parser.set_defaults(json=False, public=False)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="list functions with clause counts")
    show = commands.add_parser("show", help="print one function as a provider stub")
    diff = commands.add_parser(
        "diff", help="compare headers by name, ignoring bodies", epilog=_IMPORT_SCOPE
    )
    for command in (parser, listing, show, diff):
        command.add_argument(
            "--json",
            action="store_true",
            default=argparse.SUPPRESS,
            help="print a versioned JSON report",
        )
        command.add_argument(
            "--public",
            action="store_true",
            default=argparse.SUPPRESS,
            help="include only pub fn declarations",
        )
    for command in (listing, show):
        command.add_argument("file", metavar="FILE", help="Rattle source, provider stubs or -")
    show.add_argument("name", metavar="NAME", help="exact function name")
    diff.add_argument("old", metavar="OLD", help="original file or -")
    diff.add_argument("new", metavar="NEW", help="revised file or -")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ContractError as error:
        print(f"rattle-contracts: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
