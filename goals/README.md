# Rattle Goals

Extract the failed postcondition, source line and reported argument values from a Rattle compiler log. Runs offline on Python 3.11+ with no third-party runtime dependencies.

## Try the included failure

```sh
python3 rattle_goals.py fixtures/distance.log
```

```text
distance-bad/src/lib.rt:6  distance  returns-clause-case2
  ⟦b ≤ a → b + result ≡ a⟧
  prover reported a=1, b=0
```

The [fixture](fixtures/distance.log) is the compiler output for an incorrect unsigned distance implementation. It handles ascending inputs only. The example was captured with Rattle revision `3237c1496` during [RattleBench](https://github.com/rattle-stack/rattlebench) testing.

## Install from a local checkout

From this directory in a Python virtual environment:

```sh
python -m pip install .
rattle-goals --json fixtures/distance.log
```

Use a log file as the positional argument or pipe an unprefixed Rattle diagnostic stream into stdin. When piping Bazel output, keep the compiler exit status. The reader alone cannot verify a build.

```bash
set -o pipefail
bazel build //your_package:your_library --color=no 2>&1 | rattle-goals
```

The default exit status is 0 after parsing. With `--fail-on-goals`, recognized goals produce status 1. Unreadable files and invalid arguments produce status 2. A log with no recognized goals can also be a syntax error, a broken toolchain or a different compiler version.

## Python API

```python
from rattle_goals import parse

with open("fixtures/distance.log", encoding="utf-8") as stream:
    for goal in parse(stream):
        print(goal.function, goal.name, goal.reported_arguments)
```

The `rattle-goals/1` JSON object has a count and a list of goals. Each goal has a function, path, declaration line, goal line, name, statement, reported arguments and ID. Its ID hashes the path, function, goal name and statement. Moving code within the file leaves the ID intact. Identical repeated goals may share an ID.

Only named, unsigned decimal inputs are extracted. Values are strings to avoid losing precision. Some values are partial or depend on an abstract proof context. They need not form a runnable counterexample. The parser never runs input as a program.

## Inspect AnTT errors

A handwritten proof can fail before Rattle reports any open goals. Select `--proof-errors` to read diagnostics that point into `.antt` files:

```sh
rattle-goals --proof-errors fixtures/earliest.log
rattle-goals --proof-errors --json fixtures/earliest.log
```

The [second fixture](fixtures/earliest.log) is a return-type mismatch from the RattleBench repair pilot. The compiler reports two distinct terms. The reader preserves both when available. For truncated diagnostic blocks, missing types are represented by JSON null.

This mode has its own `rattle-proof-errors/1` schema, with a count and an array named `errors`. Each record gives the path, line, column, message, expected type and found type. Import `parse_proof_errors` for streaming use in Python. With this mode, `--fail-on-goals` exits 1 for recognized AnTT errors. The default goals mode is unchanged.

## Development

Run `python3 -m unittest discover -v` in this folder. This independent project parses a human-readable diagnostic format, so recheck the fixtures when upgrading Rattle.

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for the origin of the Rattle and AnTT diagnostic fixtures.
