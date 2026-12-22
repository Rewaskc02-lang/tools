# Rattle Init

Create a [Rattle](https://github.com/anthropics/rattle) library, choose
[Core libraries](https://github.com/rattle-stack/core/tree/v0.1.0) and check
a Bazel target. One Python package installs three commands.

| Command | What it does |
| --- | --- |
| `rattle-init` | Creates a new project with a working example, contracts and the automatic AnTT tactic |
| `rattle-add` | Adds selected Core targets to a generated project or prints snippets for a custom one |
| `rattle-check` | Runs a real Bazel build and reports the result, with optional JSON diagnostics |

## Create a library

Use Python 3.11+ in a virtual environment. The commands below run without
a compiler and need no network access after installation.

```sh
python3 -m pip install "rattle-init==0.2.0"
rattle-init --list
rattle-init packets --with binary --vscode
cd packets
rattle-add --check
rattle-check --dry-run
```

Open `src/lib.rt`. The generated `packet_length` reads a big-endian word
from a byte slice. Its postconditions specify the result for a complete
header and require that a short read preserve the cursor. A zero word is
valid when the success flag is true.

For a project without Core dependencies, run `rattle-init demo`. It creates
a total `identity` function with one named postcondition. Use `--dry-run`
to preview the file list before creating a folder.

## Select libraries

Repeat `--with` at creation time to include multiple examples. For instance,
`rattle-init geometry --with linear --with math` creates two examples.

| Library | What the example does | Also builds |
| --- | --- | --- |
| [binary](https://github.com/rattle-stack/core/tree/v0.1.0/binary) | Read a packet length from a byte slice | bytes |
| [bytes](https://github.com/rattle-stack/core/tree/v0.1.0/bytes) | Combine two bytes into a port number | — |
| [linear](https://github.com/rattle-stack/core/tree/v0.1.0/linear) | Normalize a 2D direction with a zero fallback | math |
| [math](https://github.com/rattle-stack/core/tree/v0.1.0/math) | Calculate the reciprocal square root of a squared length | — |
| [spans](https://github.com/rattle-stack/core/tree/v0.1.0/spans) | Reserve a four-byte header if it fits | — |

From inside `packets/`, preview and add another target.

```sh
rattle-add spans --dry-run
rattle-add spans
rattle-add --check --json
```

`rattle-add` writes only the root `MODULE.bazel` and `BUILD.bazel` when
changes are needed. It prints imports for you to add to your source.
Repeated selections are harmless. The original source, proofs and README
are left alone. From outside the project, use `rattle-add --project packets spans`.

The first selected target pins the
[Core 0.1.0 source ZIP](https://github.com/rattle-stack/core/releases/tag/v0.1.0)
and its SHA-256 digest in the root module. Bazel downloads the archive
on first use and builds the targets you selected plus their dependencies.
Commit the generated module files and Bazel lock file with your project.
`--check` inspects the local configuration only. `--list --json` reports the
bundled catalog, including versions, labels, dependencies and the checksum.
Use `--version` with any of the three commands to check the installed CLI
version. A project that fails `rattle-add --check --json` yields an
`error` field and exit status 2.

### Existing or customized projects

```sh
rattle-add --print binary spans
```

Copy the module pin once into your root module, add the labels to your
library’s `deps` and use the imports you need. Automatic updates require
the generator’s exact build files and a compatible pin. They refuse
customized layouts, different pins and linked files. Inspect the diff
if a write was interrupted, then repeat the command to finish it.

## Check the example on Linux

Use a **trusted** project. Bazel can execute build rules, fetch dependencies
and write outputs. The compiler is a separate installation. Use x86-64
Linux with AVX2, GCC, Bazel 9.3.1, at least 16 GiB of RAM and a built
toolchain, such as the one in the
[Core development container](https://github.com/rattle-stack/core/tree/v0.1.0/.devcontainer).
The proof template follows
[Rattle revision 3237c1496](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).

Set `RATTLE_HOME` to the absolute directory containing `rattle/MODULE.bazel`
and the executable `rattle/build/rattle`. Run from the project root.

```sh
rattle-check
```

For a custom build, use an explicit label such as
`rattle-check --target //bytes:stack_bytes` in a Core checkout.
The generated README includes the equivalent Bazel command.

### Inspect a proof failure

In a fresh `rattle-init demo` project, change the body of `identity` from
`value` to `0` while keeping its contract. From `demo/` run the following.

```sh
python3 -m pip install rattle-goals rattle-contracts
rattle-contracts list --whole-file --public src/lib.rt
rattle-check --json
```

Expect a failed build and the named goal `returns-clause-preserved`.
Restore `value` and check again. A toolchain error cannot demonstrate
a failed proof. The optional [Rattle Goals](https://pypi.org/project/rattle-goals/)
reader adds diagnostic summaries. [Rattle Contracts](https://pypi.org/project/rattle-contracts/)
lists declarations without invoking the compiler.

JSON goes to stdout and Bazel output to stderr. Use the process exit
status for CI. An empty diagnostic list alone cannot establish success.
See the [command and JSON reference](https://github.com/rattle-stack/tools/blob/main/init/CHECK.md).

## Generated files and safety

The directory, Bazel module and library share one name. Pick lowercase
ASCII letters, digits and underscores, beginning with a letter and ending
with a letter or digit. Paths, reserved words and names that collide
with Core targets are rejected.

| File | Purpose |
| --- | --- |
| `MODULE.bazel` | Declare Rattle and any Core archive pin |
| `BUILD.bazel` | Expose a public library and its direct dependencies |
| `src/lib.rt` | Define the examples and their contracts |
| `proofs/Lib.antt` | Select the automatic AnTT tactic |
| `README.md` | Explain how to check the example |
| `.gitignore` | Ignore Bazel output links |
| `.vscode/tasks.json` | Optional VS Code build task |

Creation and previews refuse existing files, directories and symlinks.
Exit status 0 means generation or preview succeeded. Invalid arguments and
filesystem errors return 2. Partial projects stay in place for inspection.

## Add a VS Code build task

Use `--vscode` at creation time and install the
[Rattle and AnTT extension](https://github.com/rattle-stack/tools/tree/main/vscode).
Open the project in VS Code with `RATTLE_HOME` in its environment.
Run **Tasks: Run Build Task** to invoke Bazel. The `$rattle` matcher
shows locations in **Problems**. The terminal has the build verdict.

## Development and license

From a [Tools checkout](https://github.com/rattle-stack/tools), run
`python3 -m pip install ./init` and `python3 -m unittest discover -s init -v`.
The generator also runs as `python3 init/rattle_init.py demo` with only
the standard library.

[Apache License 2.0](https://github.com/rattle-stack/tools/blob/main/init/LICENSE).
See [NOTICE](https://github.com/rattle-stack/tools/blob/main/init/NOTICE)
for the source of the proof declaration and build layout. Each generated
README credits the guide.
