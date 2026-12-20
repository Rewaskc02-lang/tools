# Rattle Init

Start a Bazel [Rattle](https://github.com/anthropics/rattle) library with a total
function, a named postcondition and the default AnTT proof tactic. Generation
runs offline with Python 3.11+ and the standard library.

## Create a library

Run these commands from the Tools checkout. The first previews the files.
The second creates a new directory named `demo` in the current directory.

```sh
python3 init/rattle_init.py demo --dry-run
python3 init/rattle_init.py demo
```

To install the command in an active virtual environment, run
`python3 -m pip install ./init` from the checkout. Then use `rattle-init packet_2`
from the directory where you want to create `packet_2/`.

The directory, Bazel module and library share one name. Pick a lowercase ASCII
letter followed by lowercase letters, digits or underscores. End with a letter
or digit. Paths, names such as `rattle` that conflict with the build, common
Rattle and AnTT keywords, and device names such as `con` are rejected.

| File | Purpose |
| --- | --- |
| `MODULE.bazel` | Declare the project's dependency on Rattle |
| `BUILD.bazel` | Expose the public library target `//:demo` |
| `src/lib.rt` | Define `identity` and its `preserved` postcondition |
| `proofs/Lib.antt` | Select the automatic proof tactic |
| `README.md` | Explain how to check and modify the example |
| `.gitignore` | Ignore Bazel output links and the local module lock file |

Both creation and `--dry-run` refuse existing files, directories and symlinks,
including empty directories and dangling links. Exit status 0 means the preview
or generation succeeded. Invalid arguments and filesystem errors return 2.
If a write fails after creation starts, the partial project stays in place for
inspection. A preview cannot reserve a name or guarantee write permission.

## Check the example on Linux

The generator doesn't invoke Bazel or install the compiler. For verification,
use x86-64 Linux with AVX2, GCC, Bazel 9.3.1 and at least 16 GiB of memory.
Use a built Rattle toolchain, such as the one in the
[Core development container](https://github.com/rattle-stack/core/tree/main/.devcontainer).
The proof template follows [Rattle revision 3237c1496](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56).

Set `RATTLE_HOME` to the absolute directory containing `rattle/MODULE.bazel`
and `rattle/build/rattle`. With the example above, run the full build from
the generated project root. Bazel may download dependencies on first use.

```sh
cd demo
bazel --ignore_all_rc_files build --jobs=3 \
  --override_module=rattle="$RATTLE_HOME/rattle" \
  --color=no --noshow_progress //:demo
```

The build checks that `identity(value: u16)` returns `value` for every admissible
input. To exercise a failure, change the body from `value` to `0`, leaving the
postcondition intact. Run the same command and look for a nonzero exit status
and `goal returns-clause-preserved` in the diagnostics. A toolchain error alone
doesn't demonstrate a failed proof. Restore `value` and rebuild successfully.

## Add a VS Code build task

```sh
rattle-init wire --vscode
```

This adds `.vscode/tasks.json` to the new project. Install the
[Rattle and AnTT extension](https://github.com/rattle-stack/tools/tree/main/vscode)
for its `$rattle` matcher. Open `wire/` in VS Code with `RATTLE_HOME` set in the
editor's environment. Run **Tasks: Run Build Task** to check `//:wire`.
The task runs Bazel as a process. It doesn't run when you open the project.
Use **Problems** for source locations and the terminal for the build verdict.

## Development

Run `python3 -m unittest discover -s init -v` from the Tools checkout.
The tests exercise file creation, collisions, invalid names, reproducibility
and build task arguments without a compiler. Use the Linux check above to
test the proofs.

## License

[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for the source of the
proof declaration and build layout. Each generated README credits the guide.
