# Publish and use a Rattle package

A package author shares two files. The **catalog** tells the client which
targets exist and how to verify the **source archive**. One version can
contain several independently selectable libraries.

[Example manifest](examples/sample_data/rattle-package.json) · [Add a second module](#add-a-second-module) · [Use the published example](README.md#try-an-external-package) · [Check a locked build](CHECK.md#check-locked-dependencies)

## Package a local library

In a Python 3.11+ virtual environment, run `python3 -m pip install ./init`
from the Tools checkout. Try the public fixture with a fresh output directory.

```sh
rattle-pack init/examples/sample_data/rattle-package.json --list
rattle-pack init/examples/sample_data/rattle-package.json --dry-run --json
rattle-pack init/examples/sample_data/rattle-package.json --out sample-release
rattle-add --catalog sample-release/catalog.json --list
rattle-add --catalog sample-release/catalog.json --print wire --json
rattle-init sender --catalog sample-release/catalog.json --with wire --vscode
rattle-lock --project sender --catalog sample-release/catalog.json
```

The package declares two libraries.

| Selection | Bazel label | Public example |
| --- | --- | --- |
| `wire` | `@sample_data//codec/wire:packet_reader` | [Read a 24-bit big-endian integer](examples/sample_data/codec/wire/src/lib.rt) |
| `text` | `@sample_data//codec/text:text_reader` | [Decode a decimal digit](examples/sample_data/codec/text/src/lib.rt) |

The complete ZIP has nine files. In this example the client selects `wire`,
so the build graph excludes `text`. The client contains all nine verified
files in `vendor/sample_data-1.0.0/` to preserve the source package, license
and attribution. Only its direct labels go into `BUILD.bazel`. Commit the
vendor directory and generated `.gitattributes` to keep the bytes intact.

Opening or listing a catalog reads metadata only. `--print` validates any
adjacent ZIP and prints a snippet for a custom project. It leaves the project
alone. `rattle-init` creates a new project with the identity starter and
lists suggested imports in its README. It cannot infer function arguments or
contracts from a name. Use the [tested client](README.md#try-an-external-package)
to try the actual packet API.

## Write your own manifest

Save a UTF-8 `rattle-package.json` beside your module's `MODULE.bazel`.
Start that Bazel file with a literal declaration such as
`module(name = "sample_data", version = "1.0.0")`. Comments and whitespace
are allowed. Include `bazel_dep(name = "rattle")` and expose each selected
library with public visibility.

```json
{
  "schema": "rattle-package/1",
  "module": "sample_data",
  "version": "1.0.0",
  "libraries": {
    "wire": {
      "label": "@sample_data//codec/wire:packet_reader",
      "crate": "packet_reader",
      "symbol": "read_u24_be",
      "uses": []
    },
    "text": {
      "label": "@sample_data//codec/text:text_reader",
      "crate": "text_reader",
      "symbol": "read_digit",
      "uses": []
    }
  },
  "files": [
    "LICENSE",
    "NOTICE",
    "MODULE.bazel",
    "codec/wire/BUILD.bazel",
    "codec/wire/src/lib.rt",
    "codec/wire/proofs/Lib.antt",
    "codec/text/BUILD.bazel",
    "codec/text/src/lib.rt",
    "codec/text/proofs/Lib.antt"
  ]
}
```

The fields above are required except for each optional `symbol`. List the
files you intend to redistribute. The packer never expands a glob, follows
a link, calls Git or executes package scripts.

- **Module and version.** Use a [Bazel module name](https://bazel.build/rules/lib/globals/module#module)
  up to 64 characters and a numeric `X.Y.Z` version, without leading zeros.
  Each version component may have up to nine digits. The root module name
  and version must agree with the manifest.
- **Libraries.** Give each export a distinct selection key and a distinct
  Rattle crate. Use lower-case ASCII letters, digits and underscores, beginning
  with a letter and ending in a letter or digit, at most 64 characters.
  The same conventions apply to the optional example symbol. Avoid language
  keywords, toolchain module names and collisions between a key and a different
  crate.
- **Labels.** Use `@MODULE//package/path:CRATE` or `@MODULE//:CRATE` for a
  library in the root. The target must equal the crate. Each label must
  belong to this module.
- **Dependencies.** `uses` lists the keys of direct dependencies inside the
  same catalog. The compiler still reads dependencies from the author's
  Bazel rules. Keep these declarations consistent. Missing names, duplicate
  keys, repeated edges and cycles fail validation. The checker examines all
  exports even when you select a single target.
- **Files.** Include `MODULE.bazel`, `LICENSE`, any applicable `NOTICE`, and
  each target’s `BUILD.bazel`, `src/lib.rt`, `proofs/Lib.antt` and additional
  source or specification files. The packer allows those four named metadata
  files and files ending in `.rt` or `.antt`. Review the contents for secrets
  and confirm you can redistribute them.

Run `rattle-pack MANIFEST --list` to see the sorted file list, or
`rattle-pack MANIFEST --dry-run --json` to see the exact catalog. Both run
offline without writing. `--out NEW_DIRECTORY` writes a deterministic
uncompressed ZIP and `catalog.json`. ZIP order, timestamps and mode bits
are fixed. A change to a source byte changes the digest.

## Publish a version

1. Build and check your libraries, including an independent client of each
   export. Review the package preview and confirm the recorded dependencies
   match the real graph. Packaging alone proves no contracts.
2. Choose a versioned HTTPS location for the ZIP. For the example, replace
   the illustrative host below with your release location.

   ```sh
   rattle-pack init/examples/sample_data/rattle-package.json \
     --out public-release \
     --url https://packages.example.org/releases/v1.0.0/sample_data-1.0.0.zip
   ```

3. Upload both files together. The URL must end in the generated archive
   name. `rattle-pack` never uploads files or contacts the URL. A local and
   hosted build of the same manifest produce identical ZIPs. Only the
   location in the catalog differs.
4. Share the catalog URL and its SHA-256 through a channel your users trust.
   Keep the release available. Publish a new version for changed contents.
   Our [example release](https://github.com/rattle-stack/tools/releases/tag/rattle-init-v0.3.0)
   illustrates this layout.

An archive pin detects a change relative to the catalog. Someone who can
replace both can change both hashes. Inspect the package's sources, build
rules and provenance before running a build. Rattle is a research preview.

## Add a second module

Suppose a packet client already uses the 16-bit Core reader. Add a
24-bit reader from the local release you [packed above](#package-a-local-library).
These steps use only the generated project and the reviewed catalog and ZIP.

```sh
rattle-init receiver --with binary
rattle-add --project receiver --catalog sample-release/catalog.json --dry-run wire
rattle-add --project receiver --catalog sample-release/catalog.json --apply wire
rattle-lock --project receiver --catalog sample-release/catalog.json
```

Review the preview before applying. It shows the exact Bazel and lock
diffs, any new Git attributes and the paths of all verified vendor files.
The edit leaves the Core HTTPS pin, your source, proofs, README and
`MODULE.bazel.lock` untouched. The root target now has two direct labels.

| Direct selection | Label | Additional target |
| --- | --- | --- |
| `rattlestack_core:binary` | `@rattlestack_core//binary:stack_binary` | `@rattlestack_core//bytes:stack_bytes` |
| `sample_data:wire` | `@sample_data//codec/wire:packet_reader` | None |

The vendored source tree includes both Sample Data exports, along with
their license and notices. Only `wire` is selected. To use both readers,
add this import at the top of `receiver/src/lib.rt`.

```rust
use packet_reader::read_u24_be;
```

Keep the generated `packet_length` function and append this second function.

```rust
#[total]
pub fn frame_size(high: u8, middle: u8, low: u8) -> u32
    ensures size { result ≡ high * 65536 + middle * 256 + low + 3 }
{
    read_u24_be(high, middle, low) + 3
}
```

On a [trusted Linux toolchain](README.md#check-the-example-on-linux),
run `rattle-check` from `receiver/` to build both readers. Review and commit
both lockfiles, the generated build files, source, proofs, `.gitattributes`
and `vendor/`. In a fresh checkout run `rattle-lock --check`, then
`rattle-check --locked`. The checkout needs neither the original catalog
nor the local ZIP. Bazel may still fetch Core and toolchain dependencies.

### Selection and recovery

- Supply one catalog per edit. Repeat a command to add more exports from
  that exact release. An unchanged selection writes nothing. Adding several
  names in one command selects only those labels and records their declared
  dependencies. Each catalog's `uses` names belong to that module.
- A second module can reuse a selection key. Qualify it as `MODULE:LIBRARY`
  when the name also appears in another locked module. For example, use
  `sample_data:wire`. Two reachable crates with the same name cannot be
  linked together. The tool prints qualified suggestions for colliding
  example symbols.
- To add bundled Core to a generated catalog project, omit `--catalog` and
  preview with `rattle-add --project sender --dry-run binary`. Apply with
  `rattle-add --project sender --apply binary`. The original shorthand
  `rattle-add binary` remains available for Core-only projects.
- Adding never upgrades a pin. A version, digest, source or previously locked
  export mismatch stops the edit. Review the two releases separately. A
  customized build can use [manual snippets](#use-a-catalog-in-an-existing-project).
- The first vendored package adds `vendor/** -text` to a new
  `.gitattributes`. If that file already exists, review it and put this
  rule last yourself. The edit leaves existing attributes and sibling
  vendor trees intact.
- Apply stages new sources, writes a temporary `.rattle-add.pending`
  receipt and commits the package lock last. A failed write rolls back
  changes while the affected paths still have the expected contents.
  If a process stops abruptly, inspect the files and repeat the same edit
  with the same catalog and selections. The receipt prevents a build or
  a different edit from accepting a partial change. Keep temporary
  `.rattle-add-*` directories out of version control.

## Use a catalog in an existing project

```sh
rattle-add --catalog sample-release/catalog.json --print wire text
```

Apply the printed root override once in `MODULE.bazel` and put the
direct labels in the desired target's `deps`. Copy only the imports you
want. Two symbols with the same name are shown as qualified references.
For a local ZIP this manual snippet uses the validated file's absolute URI.
Use an HTTPS pin when sharing the snippet, or generate a new project for
the portable vendor layout.

Both `--catalog FILE --list` and `--catalog FILE --print` remain read-only.
They inspect only the selected catalog. To edit a generated project with
an external catalog, explicitly provide `--project DIR` and either
`--dry-run` or `--apply`. The local commands never contact a registry
or choose a new version.

## Catalog format

The generated `rattle-catalog/1` JSON object has the same `module`,
`version` and `libraries` as the manifest. It also has the following fields.
The consumer can read the published `rattlestack-core/1` catalog as well.

| Field | Meaning |
| --- | --- |
| `url` | HTTPS path containing the version, or `./NAME.zip` in the catalog directory |
| `sha256` | Full archive digest, 64 lower-case hexadecimal digits |
| `strip_prefix` | Relative root directory inside the archive |
| `files` | Optional complete map of relative file paths to SHA-256. The packer always writes it. |

The reader accepts HTTPS paths ending in `.zip`, `.tar.gz`, `.tar.xz` or
`.tar.bz2` without credentials, ports, query strings, fragments or escapes.
Only adjacent ZIPs support local use. Paths use slash-separated components
of ASCII letters, digits, underscores, dots, plus signs or hyphens. Each
component starts with a letter, digit or underscore and cannot end in a
dot. Absolute paths, traversal, case aliases and device names are rejected.

The reader accepts at most 1 MiB of JSON, 128 exports, 1,024 files and
240 characters per relative path. Local source ZIPs can be up to 64 MiB
on disk, with at most 4 MiB per source and 32 MiB of source in total.
Entries must be unencrypted regular files using stored or deflated data.
An adjacent ZIP is checked against the archive digest, layout and listed
member digests. For HTTPS, Bazel verifies the archive digest when it
fetches the file. Local inspection does not contact the server.

## Inspect or enforce a lock

```sh
cd sender
rattle-lock
rattle-lock --check --json
rattle-lock --check --catalog ../sample-release/catalog.json
rattle-check --dry-run
```

`rattle.lock` is a portable JSON snapshot of the project name, sorted
direct selections and a catalog of the reachable exports, including the
exact version, source, hash, labels and dependency edges. For a local
package it also records the entire vendored file inventory. A project
without selected packages has an empty direct list and a null package.
Keep the file in version control along with the generated build files.

Projects with zero or one package keep the original `rattle-lock/1` format.
Adding the second package migrates to `rattle-lock/2`. Its `packages` array
contains the existing catalog snapshot and each additional snapshot in
module-name order. The sorted `direct` entries use `MODULE:LIBRARY`.
The previous package object keeps its bytes, including the pinned archive
digest. Either order of adding the same two releases yields the same lock.

`rattle-lock` checks for missing, extra and changed vendored inputs and
compares the declared labels and pins with the generated Bazel files.
It does not hash your application code. Pass `--catalog` to compare the
selected package with a newly supplied catalog. Repeat `--catalog FILE` for
different modules to compare them in one command. A disagreement returns
status 2 and preserves your current pin. A fresh build of a trusted
project produces Bazel's separate `MODULE.bazel.lock`. Commit that file
and use `rattle-check --locked` in CI. [Bazel's lockfile documentation](https://bazel.build/external/lockfile)
explains its resolution guarantees.

### Upgrade a Core project created with Init 0.2

For a generated project with Core targets, repeat one existing selection,
for example `rattle-add binary --dry-run` then `rattle-add binary` for a
binary client. If the targets already match, only the missing lock is
created. Verify it with `rattle-lock --check`. If an older `.gitignore`
excludes `MODULE.bazel.lock`, update that rule before committing the
Bazel lock. Re-run a failed add with the same arguments after resolving a
write problem. The tool refuses changes to a manually customized lock.

### Machine-readable output

For scripted workflows, `rattle-add --catalog FILE --print wire --json`
returns one `module_bazel` string, `deps` for direct labels, the full
declared `closure`, `imports`, `qualified` references and `sha256_checked`.

Explicit edits accept `--json` with `--dry-run` or `--apply`. The
`rattle-add-edit/1` result reports `dry_run`, `applied`, `unchanged` or
`error`. Successful results include `requested`, the resulting module's
`direct` and `closure`, its pin and `deps`, suggested `imports` and
`qualified` names, a `diff` for managed text files and all `changed_files`.

`rattle-lock --json` includes direct and transitive selections, the
number of verified local files and whether a supplied catalog was
compared. Multiple modules use `rattle-lock-check/2` with qualified
`direct` and `closure` names and one report per module in `packages`.
Single-module results retain `rattle-lock-check/1`. A matching lock does
not establish a successful proof or verify the compiler binary.
