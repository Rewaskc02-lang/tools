# Prepare a RattleStack submission

`rattle-stack prepare` packages an explicit source list, checks the ZIP
against its catalog and prepares a directory for registry review. It works
offline. It never builds the library, uploads a release, opens a pull
request or asks for credentials.

[Write a package manifest](PACKAGES.md#write-your-own-manifest) ·
[Registry submission guide](https://github.com/rattle-stack/registry/blob/main/CONTRIBUTING.md)

## Try it with Sample Data

Use Python 3.11 or newer and install this Tools checkout with
`python3 -m pip install ./init` in a virtual environment. From the Tools
root, inspect the two-library [example](examples/sample_data).

```sh
rattle-stack prepare init/examples/sample_data/rattle-package.json \
  --source https://github.com/rattle-stack/tools \
  --author RattleStack --license Apache-2.0 --prefix sample --dry-run
```

The preview lists the nine included files, their sizes, the planned asset
URL and SHA-256 digests. Use `--dry-run --json` to inspect every source
digest and the complete proposed listing. To try writing the bundle,
replace `--dry-run` with `--out sample-release` and choose a fresh path.

```text
sample-release/
  sample_data-1.0.0.zip
  SHA256SUMS
  packages/sample_data/1.0.0/
    MODULE.bazel
    catalog.json
    details.json
```

Inspect the result without building or downloading anything.

```sh
(cd sample-release && shasum -a 256 -c SHA256SUMS)
rattle-add --catalog sample-release/packages/sample_data/1.0.0/catalog.json --list
rattle-add --catalog sample-release/packages/sample_data/1.0.0/catalog.json --print wire
```

This walkthrough is a local rehearsal. The existing sample was published
under a [Tools release tag](https://github.com/rattle-stack/tools/releases/tag/rattle-init-v0.3.0).
The rehearsal proposes the conventional `v1.0.0` tag. Leave the existing
release and registry entry unchanged.

## Prepare your own library

1. Start with a [rattle-package/1 manifest](PACKAGES.md#write-your-own-manifest).
   Include your `LICENSE`, applicable `NOTICE`, library sources, proofs,
   specifications and Bazel files. Only listed files enter the ZIP.
   Review the inventory for omissions and secrets.
2. Confirm that the repository owner, author and license reflect the
   original project. Choose a short lowercase package prefix. With
   `--prefix sample`, the `wire` export is listed as `sample-wire`.
   The registry checks prefix availability during review.
3. Review the preview. Use `--details FILE` to supply descriptions,
   usage and evidence. Write into a new folder outside the source
   tree whose parent already exists. For example, use `--out ../release`
   from the module directory.
4. Test the library and a fresh consumer of the packed sources on your
   trusted toolchain. Document the exact target, toolchain and checks.
   To test the same archive locally before hosting, use
   [rattle-pack](PACKAGES.md#package-a-local-library) on the same manifest
   in a second directory and compare both ZIP digests.
5. When ready, use your own repository's release process to host the
   unchanged ZIP at the exact URL shown in the preview. Share the
   checksum through a trusted channel. Follow the
   [registry guide](https://github.com/rattle-stack/registry/blob/main/CONTRIBUTING.md)
   to propose only the three files under `packages/MODULE/VERSION/`.
   Keep the archive and `SHA256SUMS` outside that tree.

The prepared release URL takes the form
`https://github.com/OWNER/REPO/releases/download/vVERSION/MODULE-VERSION.zip`.
The version comes from your manifest and must agree with `MODULE.bazel`.
The archive is byte-identical to the ZIP produced by `rattle-pack`.
The proposal's module file comes directly from those archived bytes.
Publish a new version when you change the source.

### Supported modules

The initial registry accepts source packages whose only external
dependency is Rattle. A literal root `MODULE.bazel` under 16 KiB must
contain just the following declarations with your own module and version.

```starlark
module(name = "sample_data", version = "1.0.0")

bazel_dep(name = "rattle")
```

Use double quotes and put the name before the version. Additional
directives, comments and nested module files fail the registry check.
Libraries within a package may depend on each other through the
manifest's `uses` field. The [catalog limits](PACKAGES.md#catalog-format)
apply to each package.

## Supply listing details

Save a UTF-8 JSON object and pass it with `--details FILE`. You can also
copy the proposed `details.json` to a separate file, edit it and prepare
a fresh output directory. This example replaces one listing while keeping
defaults for the other.

```json
{
  "kind": "example",
  "libraries": {
    "wire": {
      "summary": "Decode a big-endian 24-bit packet length from three bytes.",
      "docs": "https://github.com/rattle-stack/tools/tree/main/init/examples/sample_data",
      "tags": ["network", "packets"],
      "usage": "use packet_reader::read_u24_be;\nlet length = read_u24_be(0, 1, 2);"
    }
  }
}
```

- **Identity** comes from the command line. The author profile is
  `https://github.com/OWNER` from `--source`. A supplied `author`,
  `author_url`, `source`, `license` or `short` must match. Use one SPDX
  identifier such as `MIT` or `Apache-2.0`. Preparation checks syntax.
  Confirm the actual license, attribution and right to redistribute.
- **Kind** can be `library` or `example`. Each listed library can override
  its summary, HTTPS documentation link, usage example and one to twelve
  tags. Use lowercase letters, digits and hyphens for tags. The default
  example uses the import from the manifest when it has a symbol.
  Replace generic examples with a call you have tested.
- **Evidence** defaults to `Author submission`, links to the repository
  and explicitly limits the claim to local packaging. To link to your
  own results, provide all three fields in an `evidence` object with a
  short `label`, a public HTTPS `url` and a precise `scope`. State what
  passed and which checks remain. Preparation cannot verify authorship,
  remote availability, proof results or registry acceptance.

## Automation

`--json` prints one `rattle-stack-prepare/1` result with status `dry_run`
or `prepared`, package IDs, the planned release URL, archive and catalog
checksums, relative output paths, member sizes, the complete `catalog`
and proposed `details`. Only `--out NEW_DIR` without `--dry-run` writes
files. An invalid proposal or filesystem failure exits with status 2.
No registry lookup occurs during preparation.
