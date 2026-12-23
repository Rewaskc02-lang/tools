# Start a Rattle project in one command

With RattleStack installed, choose a new folder name and run this from
its parent directory on macOS or Linux.

```sh
rattle-stack setup packets
```

The default project reads a two-byte packet length. Its example checks
that `12 34` in hexadecimal decodes to 4660 and consumes two bytes.
With only `12` available, it checks that the read fails without moving
the cursor.

Setup uses the Core version and checksum bundled with your installed
client. It creates a directory, writes the project, and stops. It makes
no network requests, installs nothing, runs no compiler and never
uploads your code. A Python 3.11+ virtual environment with the Tools
checkout installed via `python3 -m pip install ./init` is sufficient.

## Preview and choose libraries

```sh
rattle-stack setup telemetry --with binary --with spans --dry-run --json
rattle-stack setup telemetry --with binary --with spans --no-workflow
```

- `--dry-run` lists the files without creating anything. Both preview
  and creation reject an existing name, including a dangling link.
- Each `--with` selects a bundled Core library. The first selection
  replaces the default. Repeat the option to combine libraries. The
  client accepts `binary`, `core-binary` or an explicit selector at the
  bundled version. For other releases see the [registry guide](REGISTRY.md).
- `--no-workflow` omits the GitHub workflow. The local editor tasks and
  development container remain available.
- `--json` includes the direct selections, full dependency list, executable
  cases, Core pin, planned files and exact commands. Successful previews
  and writes return status zero. A setup error returns 2. An interrupted
  write leaves the partial folder for inspection and never retries into it.

Use a single lowercase name such as `packets` or `reader_2`. Start with a
letter and end with a letter or digit. Use only ASCII letters, digits and
underscores. For existing projects see [adding dependencies](README.md).

## Check the default project offline

```sh
cd packets
rattle-stack doctor --project .
rattle-stack lock --check
rattle-stack why bytes
rattle-stack check --dry-run
```

Expect `binary -> bytes`. The preview prints a Bazel command for
`//:packets`. No native proof has run at this point.

| File | What to look for |
| --- | --- |
| `src/lib.rt` and `proofs/Lib.antt` | A caller, its contracts and the default proof tactic |
| `MODULE.bazel`, `BUILD.bazel` and `rattle.lock` | The versioned Core archive, checksum and selected targets |
| `example/src/main.rt` | A separate program that calls the new library. Numbered returns identify failed cases. |
| `.vscode/tasks.json` | Offline lock and preview tasks plus explicit Linux build and run tasks |
| `.devcontainer/devcontainer.json` | A digest-pinned community toolchain image |
| `.github/workflows/rattle.yml` | A manual check for a repository you control, unless disabled |

In VS Code, open the generated folder with `rattle-stack` on PATH.
**Run Build Task** previews the build. **Run Task** lists all four tasks.
The [editor extension](../vscode/README.md) supplies the `$rattle` problem
matcher for native compiler messages.

## Run the library and example on Linux

Review the source and build rules first. Rattle is a
[research preview](https://github.com/anthropics/rattle#security-considerations).
Use trusted code on an x86-64 Linux host with AVX2, GCC, Bazel 9.3.1 and
at least 16 GiB of memory. The initial image pull and build may download
dependencies.

On a suitable host, open `packets` with **Dev Containers: Reopen in
Container**. The image sets `RATTLE_HOME=/opt/rattle`. With an existing
toolchain, instead set `RATTLE_HOME` to the absolute parent of
`rattle/MODULE.bazel` and `rattle/build/rattle`. Run from `packets`.

```sh
bazel --ignore_all_rc_files build --jobs=3 --override_module="rattle=$RATTLE_HOME/rattle" //:packets
bazel --ignore_all_rc_files run --jobs=3 --override_module="rattle=$RATTLE_HOME/rattle" //example:run_example
```

A successful build checks the declared contracts. A successful example
exits with zero. Both commands use Bazel directly, so the container
does not need the Python CLI. The generated README gives the exact targets
for your project. Commit `rattle.lock` and, after the first trusted build,
`MODULE.bazel.lock`. See [locked checks](CHECK.md#check-locked-dependencies).

## Run the manual workflow from a Mac

A container cannot add missing CPU features. If you lack a suitable
Linux machine and want GitHub to build the project, review the generated
workflow and put the project at the root of a repository you control.
The workflow must be on its default branch. With Actions enabled, open
**Actions → Check Rattle → Run workflow**, choose a trusted revision and
[run it manually](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
GitHub Actions usage can count against your account’s allowance.

The workflow requests read-only repository contents, disables saved
checkout credentials and the toolchain cache, then builds and runs the
example. It has no push or pull request trigger and no artifact upload
step. The [checkout action](https://github.com/actions/checkout/blob/d23441a48e516b6c34aea4fa41551a30e30af803/action.yml)
and [community installer](https://github.com/rattle-tools/setup-rattle/blob/04c1b83591a5d5435658aaa8b92043b7b97a53cb/action.yml)
are pinned by commit. The installer also checks the toolchain archive’s
SHA-256. The job uses the project’s Bazel archive pin. Run the separate
local `rattle-stack lock --check` to compare it with `rattle.lock`.
