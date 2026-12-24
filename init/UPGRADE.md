# Change a package version without losing your work

Use `upgrade` for a newer version and `rollback` to return to an older one. Each operation targets one exact module release in a generated project. Both preview changes by default. They preserve all direct selections and other module pins.

## Try it with two published versions

From a new directory with the CLI installed, use the registry to start with Core 0.1.0. These commands read catalog data and do not run Bazel.

```sh
rattle-stack new receiver --with core-binary@0.1.0
cd receiver
rattle-stack upgrade core-binary@0.2.0
```

Review the target, old and new versions, dependency graph, archive checksum and proposed edits. The last line supplies the `--apply --expect-plan` flags to append to the command. Use the actual digest printed on your machine. This binds the change to the reviewed current and proposed locks, the operation and whether archive bytes were checked.

```sh
rattle-stack upgrade core-binary@0.2.0 --apply --expect-plan YOUR_REVIEWED_DIGEST
rattle-stack why bytes
rattle-stack lock --check
rattle-stack rollback core-binary@0.1.0
```

Review the rollback and repeat with its own plan digest and `--apply`. To start over with different versions, retain the older catalogs and source ZIPs. A withdrawn version cannot be selected through the registry. Compare the [public declarations](PREVIEW.md) separately if you are relying on a requirement or a guarantee.

## Local packages

```sh
rattle-stack upgrade --catalog ../release-2/catalog.json --json
rattle-stack rollback --catalog ../release-1/catalog.json --dry-run
```

The rollback example assumes you have applied the newer version. An adjacent ZIP is verified and staged in a versioned vendor directory before the lock changes. The old tree stays available. Returning to an existing tree requires its file inventory and digests to match. Editing a prior copy prevents its automatic reuse.

For an HTTPS catalog supplied with `--catalog`, pass a locally downloaded ZIP with `--archive PATH` for verification. For a registry selector, pass `--archive` if you want the CLI to check the ZIP before writing the pin. Without that flag the client checks the published metadata and Bazel checks the bytes when it fetches them. For a trusted local mirror use `rattle-stack --index mirror/index.json upgrade core-binary@0.2.0`. That mirror captures only the withdrawals known when it was built.

## What changes

- The CLI edits the generated `MODULE.bazel`, `BUILD.bazel` and `rattle.lock` as needed. It leaves your application source, proofs and unrelated files alone. Local archives retain the vendor rule in `.gitattributes`.
- It refuses missing direct targets, changed pins at the same version, a switch between vendored and HTTPS packages, and changes to the generated configuration. For GitHub release URLs it compares the owner and repository. Other HTTPS catalogs are restricted to the same host. Independently verify the author of a catalog you supply.
- `--expect-sha256` checks only the archive. Prefer `--expect-plan` for a reviewed change since a catalog can change targets while keeping the archive identical. An unguarded `--apply` uses the then-current catalog.
- If interrupted, inspect the files and repeat the original command with the same version, source and flags. A pending edit prevents a build or different edit from accidentally accepting a partial transition. The tool never silently changes the version as part of `add`.
- Review the package's build rules before running the compiler. After a change, run `rattle-stack check` in a trusted environment so Bazel can update `MODULE.bazel.lock`. Inspect that file, then run `rattle-stack check --locked`. Commit the two locks with the generated project and the selected vendor sources.

A version edit reports exit 0 for a plan, completed change or no-op, and 2 for a refused change. Use `--json` for versions, digests, planned file changes and the full diff. A successful edit alone cannot tell you that your program still works.
