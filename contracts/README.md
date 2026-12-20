# Rattle Contracts

Review the signatures and `requires` and `ensures` clauses in one Rattle file,
or compare two versions of a library. The reader accepts source files and
semicolon-terminated provider stubs like those in
[RattleBench](https://github.com/rattle-stack/rattlebench). It runs offline
on Python 3.11+ with no third-party runtime dependencies.

## Try a review

From the `contracts` directory, run these commands in order.

```sh
python3 rattle_contracts.py list examples/before.rt
python3 rattle_contracts.py show examples/before.rt reserve
python3 rattle_contracts.py diff examples/before.rt examples/provider.txt
python3 rattle_contracts.py diff examples/before.rt examples/after.rt
```

The first comparison exits 0. The source and the provider stub declare the
same two contracts. The last command exits 1 and prints the changed clauses
with line numbers from each file.

```text
--- examples/before.rt
+++ examples/after.rt
@@ reserve modified (requires, ensures) @@
-    4  requires room { used + extra ≤ 16 }
-    5  ensures exact { result ≡ used + extra }
+    4  requires room { used + extra ≤ 15 }
+    5  ensures lower { used + extra ≤ result }
+    6  ensures upper {
+    7      result ≤ used + extra + 1
+    8  }
```

For a caller, `used = 15` and `extra = 1` used to meet the input requirement.
They now exceed the limit. For `used = 4` and `extra = 2`, both versions accept
the input. The new guarantees allow a return of 7, even though the example
implementation still returns 6. These are review observations. The tool
reports syntax changes and makes no judgment about compatibility or proof success.

## Commands

To install the console command in an active virtual environment, run
`python3 -m pip install .` here. You can also use `python3 rattle_contracts.py`
in place of `rattle-contracts` without installing anything.

| Command | Output |
| --- | --- |
| `rattle-contracts list FILE` | One summary per function in source order, including its location, signature, clause counts and stub marker |
| `rattle-contracts show FILE NAME` | One header in its original formatting, followed by `;` so it can be read as a stub |
| `rattle-contracts diff OLD NEW` | Added, removed and modified functions, sorted by name, with changed headers and clauses |

Add `--public` to include only `pub fn` declarations. By default private
functions are included. A visibility change appears as an addition or removal
when using `--public`. Each input is parsed in full before filtering. Use `-`
for one UTF-8 input from stdin.

```sh
rattle-contracts show examples/after.rt reserve | rattle-contracts list -
rattle-contracts list examples/provider.txt --public --json
rattle-contracts diff --json examples/before.rt examples/after.rt
```

| Exit | Meaning |
| --- | --- |
| 0 | Successful list or show, or no detected changes in a diff |
| 1 | Diff found at least one syntactic change |
| 2 | Invalid arguments, unreadable input, unsupported declaration syntax or missing function |

Errors go to stderr, with a path, line and column for parse errors. There is
no partial report when parsing fails.

## What the diff compares

Functions match by exact name within one file on each side. A rename produces
a removal and an addition. The comparison tracks visibility, ordered attributes,
parameter names and types, return type, clause kinds, labels, order and expression
tokens. It preserves repeated unnamed clauses. Rewriting `x + y` as `y + x`
counts as a change.

The comparison ignores implementation bodies, the distinction between a stub
and a definition, function order, imports, comments, layout and trailing commas
in parameter lists and multi-element tuple types. Whitespace that splits a token
still matters. Changes to imported definitions, implementations or proofs can
affect callers even when the diff is empty.

## JSON and Python

`--json` emits a `rattle-contracts/1` object. Every report includes `command`,
`public` and `count`. List and show include `path` and `functions`. Diff includes
`old` and `new` paths and a `changes` array. Each change has `name`, `kind`
(`added`, `removed` or `modified`), changed `fields`, and full `before` and
`after` records. An absent side is JSON `null`.

A function contains `name`, `signature`, ordered `clauses`, `stub`, `text` and
`span`. Signatures include `public`, `attributes`, `parameters` with `name` and
`type`, and `return_type`. A missing return annotation is `null`. Each clause
contains `kind`, optional `label` and the `expression` inside its braces with
only outer whitespace trimmed.

Functions, signatures and clauses retain the original `text` and `span`.
A function spans the first attribute or declaration keyword through the last
clause or signature token. The body and terminating semicolon are excluded.
Comments inside this range are preserved. Start and end positions have one-based
`line` and `column` and a zero-based Unicode code point `offset`. The end is
exclusive. Tabs count as one character, and CRLF is preserved.

```python
from pathlib import Path
from rattle_contracts import compare, parse

source = Path("examples/before.rt").read_bytes().decode("utf-8")
old = parse(source, "examples/before.rt")
new = parse(Path("examples/after.rt").read_text(encoding="utf-8"))
for change in compare(old, new):
    print(change.name, change.fields)

clause = old[0].clauses[0]
assert source[clause.span.start.offset:clause.span.end.offset] == clause.text
```

## Supported subset

- One or more top-level functions, with simple `use` paths or grouped imports,
  ASCII names, optional `pub`, simple attributes like `#[total]`, named typed
  parameters, path types, tuple types and optional return annotations.
- Named or unnamed, possibly multiline `requires` and `ensures` clauses, followed
  by a balanced body or `;`. A missing terminator is an error. The reader handles
  `//` comments, nested `/* ... */` comments and quoted literals.
- Unsupported items such as modules, generics, methods and conditional attributes
  cause an error. Empty inputs, bare body fragments, duplicate functions,
  duplicate labels of the same kind, empty clauses and unmatched delimiters
  also cause errors.

The reader checks declaration structure and balanced delimiters. It treats
clause expressions and bodies as opaque token sequences. It does not resolve
names, interpret AnTT, validate every possible syntax error, execute input or
run the Rattle compiler. Use the compiler to check actual programs and proofs.

Run `python3 -m unittest discover -v` from this directory to test the parser,
the comparison rules and the command-line interface.

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for
repository attribution.
