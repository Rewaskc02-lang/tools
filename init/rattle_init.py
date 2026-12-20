"""Create a new Bazel Rattle library without invoking a build or installing tools."""

import argparse
import json
from pathlib import Path
import re
import sys


# The name must work in Bazel, a Rattle import and generated AnTT modules.
_RESERVED = frozenset("""
    all bazel_tools core platforms rattle std
    as break const continue crate else ensures enum extern false fn for ghost if
    impl in let loop match mod mut pub requires result return self struct super
    trait true type unsafe use while
    abbrev elim from record unfoldable unfolding where
""".split())

_SOURCE = """#[total]
pub fn identity(value: u16) -> u16
    ensures preserved { result ≡ value }
{
    value
}
"""

_PROOFS = """from RattleGenerated.Prelude use ThisTarget
mod proofs ⦃this_target : ThisTarget⦄ where

pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic
"""

_GUIDE = (
    "https://github.com/anthropics/rattle/blob/"
    "3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md"
)


def _name(value: str) -> str:
    if not re.fullmatch(r"[a-z](?:[a-z0-9_]*[a-z0-9])?", value):
        raise argparse.ArgumentTypeError(
            "use a single lowercase ASCII name such as packet_2, starting with a letter "
            "and ending with a letter or digit"
        )
    if value in _RESERVED or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", value):
        raise argparse.ArgumentTypeError(f"{value!r} is reserved, choose another name")
    return value


def _build_args(name: str, module: str) -> list[str]:
    return [
        "--ignore_all_rc_files", "build", "--jobs=3",
        f"--override_module=rattle={module}", "--color=no", "--noshow_progress",
        f"//:{name}",
    ]


def _tasks(name: str) -> str:
    task = {
        "label": f"Check Rattle {name}",
        "type": "process",
        "command": "bazel",
        "args": _build_args(name, "${env:RATTLE_HOME}/rattle"),
        "group": {"kind": "build", "isDefault": True},
        "problemMatcher": "$rattle",
    }
    return json.dumps({"version": "2.0.0", "tasks": [task]}, indent=2) + "\n"


def _readme(name: str, command: str, vscode: bool) -> str:
    editor = ""
    if vscode:
        editor = """
## VS Code

Install [Rattle and AnTT](https://github.com/rattle-stack/tools/tree/main/vscode)
for the `$rattle` problem matcher. Open this directory with `RATTLE_HOME` set
in VS Code's environment and run **Tasks: Run Build Task**. Check **Problems**
for source locations and the terminal for proof details.
"""
    return f"""# {name}

The `identity` function in [src/lib.rt](src/lib.rt) promises to return
its input for every `u16` value. The `preserved` clause states that promise.
[proofs/Lib.antt](proofs/Lib.antt) selects the automatic AnTT tactic.

## Check the library

Use x86-64 Linux with AVX2, GCC, Bazel 9.3.1 and a built Rattle toolchain.
Set `RATTLE_HOME` to the absolute directory containing `rattle/MODULE.bazel`
and `rattle/build/rattle`. Run this command from the project root.

```sh
{command}
```

To see a failed proof, change only the body of `identity` to `0` and rebuild.
Look for `returns-clause-preserved` in the output. Restore `value` and
run the build again. A successful build should exit with status 0.
{editor}
## Attribution

The proof template and build layout follow the [Rattle guide]({_GUIDE}).
Rattle, copyright 2026 Anthropic PBC. This product includes software developed
at Anthropic PBC. See the [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0).
"""


def _files(name: str, command: str, vscode: bool) -> dict[str, str]:
    files = {
        "MODULE.bazel": f'module(name = "{name}")\n\nbazel_dep(name = "rattle")\n',
        "BUILD.bazel": f'''load("@rattle//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "{name}",
    visibility = ["//visibility:public"],
)
''',
        "src/lib.rt": _SOURCE,
        "proofs/Lib.antt": _PROOFS,
        ".gitignore": "bazel-*\nMODULE.bazel.lock\n",
        "README.md": _readme(name, command, vscode),
    }
    if vscode:
        files[".vscode/tasks.json"] = _tasks(name)
    return files


def _write(root: Path, files: dict[str, str]) -> None:
    # Every directory and file must be new, even if another process races us.
    for parent in sorted({Path(path).parent for path in files} - {Path(".")}):
        (root / parent).mkdir()
    for path, contents in files.items():
        with (root / path).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(contents)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rattle-init", allow_abbrev=False,
        description="Create a new Bazel Rattle library in the current directory.",
    )
    parser.add_argument("name", type=_name, help="library and folder name, e.g. packet_2")
    parser.add_argument("--dry-run", action="store_true", help="preview files without writing")
    parser.add_argument("--vscode", action="store_true", help="include a $rattle build task")
    args = parser.parse_args(argv)
    root = Path(args.name)
    command = " ".join(["bazel", *_build_args(args.name, '"$RATTLE_HOME/rattle"')])
    files = _files(args.name, command, args.vscode)

    try:
        if args.dry_run:
            # A dangling symlink also occupies the destination.
            try:
                root.lstat()
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError
        else:
            root.mkdir()
    except FileExistsError:
        print(f"rattle-init: {root} already exists. Choose a new name.", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"rattle-init: {error}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(f"Would create //:{args.name}")
        for path in files:
            print(f"  {root / path}")
        return 0

    try:
        _write(root, files)
    except OSError as error:
        print(f"rattle-init: {error}. Incomplete project left in {root}/.", file=sys.stderr)
        return 2

    print(f"Created {root}/ with target //:{args.name}.")
    print("To check it on Linux with RATTLE_HOME set, run")
    print(f"  cd ./{root}\n  {command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
