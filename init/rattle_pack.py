"""Build a local, reproducible source ZIP and catalog from a Rattle package manifest."""

import argparse
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import stat
import tokenize
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from rattle_catalog import parse_catalog, read_json
from rattle_init import version_flag
from rattle_vendor import SOURCE_LIMIT, read_member as _read_member, source_layout


CATALOG_LIMIT = 1024 * 1024


def _plan(manifest: dict, url: str | None) -> dict:
    fields = {"schema", "module", "version", "libraries", "files"}
    if set(manifest) != fields or manifest["schema"] != "rattle-package/1":
        raise ValueError("Expected a rattle-package/1 manifest with module, version, libraries and files.")
    names = manifest["files"]
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError("files must be a list of relative file paths.")
    source_layout(names)

    prefix = f'{manifest["module"]}-{manifest["version"]}'
    filename = prefix + ".zip"
    if url is not None and not (url.startswith("https://") and url.endswith("/" + filename)):
        raise ValueError(f"--url must be an HTTPS URL ending in /{filename}.")

    # Apply the installer's checks to the entire plan before opening a single source.
    pending = "0" * 64
    catalog = {
        **manifest,
        "schema": "rattle-catalog/1",
        "strip_prefix": prefix,
        "url": url or "./" + filename,
        "sha256": pending,
        "files": dict.fromkeys(sorted(names), pending),
    }
    parse_catalog(catalog)
    required = {"MODULE.bazel", "LICENSE"}
    for library in catalog["libraries"].values():
        package = library["label"].split("//", 1)[1].split(":", 1)[0]
        for member in ("BUILD.bazel", "src/lib.rt", "proofs/Lib.antt"):
            required.add(f"{package}/{member}" if package else member)
    missing = required.difference(names)
    if missing:
        raise ValueError("Missing required files: " + ", ".join(sorted(missing)))
    return catalog


def _check_module(contents: bytes, catalog: dict) -> None:
    """Read literal identity fields in a conventional module() declaration only."""
    # Starlark's ordinary keyword-argument declarations use Python token syntax.
    # Never import, evaluate or run MODULE.bazel, even on the author side.
    tokens = tokenize.generate_tokens(StringIO(contents.decode("utf-8")).readline)
    stream = (t.string for t in tokens if t.type not in (
        tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT
    ))
    try:
        first = next(stream)
        if first != "module" or next(stream) != "(":
            raise ValueError("Start MODULE.bazel with module(name = ..., version = ...).")
        fields = {}
        depth, arg = 1, []
        for token in stream:
            if token in ("(", "[", "{"):
                depth += 1
            elif token in (")", "]", "}"):
                depth -= 1
            if depth == 0 or (depth == 1 and token == ","):
                if arg and arg[0] in ("name", "version"):
                    if len(arg) != 3 or arg[1] != "=" or arg[0] in fields:
                        raise ValueError("Use literal module name and version fields in MODULE.bazel.")
                    fields[arg[0]] = arg[2]
                if depth == 0:
                    break
                arg = []
            else:
                arg.append(token)
        if depth != 0:
            raise ValueError("Unterminated module declaration in MODULE.bazel.")
    except (tokenize.TokenError, StopIteration, IndentationError) as exc:
        raise ValueError("Cannot read the module declaration in MODULE.bazel.") from exc
    for key in ("name", "version"):
        expected = catalog["module" if key == "name" else key]
        if fields.get(key) not in {f'"{expected}"', f"'{expected}'"}:
            raise ValueError(f"Expected literal {key} = {expected!r} in MODULE.bazel.")


def _build(manifest: Path, url: str | None) -> tuple[str, bytes, bytes]:
    catalog = _plan(read_json(manifest), url)
    root = manifest.parent.resolve(strict=True)
    prefix = catalog["strip_prefix"]
    output = BytesIO()
    total = 0
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for name in catalog["files"]:
            data = _read_member(root, name)
            if name == "MODULE.bazel":
                _check_module(data, catalog)
            total += len(data)
            if total > SOURCE_LIMIT:
                raise ValueError("The listed source files exceed 32 MiB in total.")
            catalog["files"][name] = sha256(data).hexdigest()
            # The ZIP epoch, Unix file type and 0644 mode are independent of the checkout.
            entry = ZipInfo(prefix + "/" + name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, data)
    payload = output.getvalue()
    catalog["sha256"] = sha256(payload).hexdigest()
    parse_catalog(catalog)
    metadata = (json.dumps(catalog, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(metadata) > CATALOG_LIMIT:
        raise ValueError("The generated catalog exceeds 1 MiB.")
    return prefix + ".zip", payload, metadata


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(
        prog="rattle-pack", description=__doc__, allow_abbrev=False,
        epilog="List only MODULE.bazel, BUILD.bazel, LICENSE, NOTICE, .rt and .antt files. "
               "Review their contents for secrets. This offline command does not run Bazel, "
               "check proofs, upload files or verify the release URL.",
    )
    version_flag(cli)
    cli.add_argument("manifest", type=Path, help="local rattle-package/1 JSON manifest")
    cli.add_argument("--out", type=Path, required=True, help="new output directory")
    cli.add_argument("--url", help="future HTTPS archive URL, default ./MODULE-VERSION.zip")
    cli.add_argument("--dry-run", action="store_true", help="validate and hash without writing files")
    args = cli.parse_args(argv)
    try:
        if args.out.exists() or args.out.is_symlink():
            raise ValueError(f"{args.out} already exists. Choose a new directory.")
        filename, payload, metadata = _build(args.manifest, args.url)
        if not args.dry_run:
            args.out.mkdir(parents=True, exist_ok=False)
            for name, contents in ((filename, payload), ("catalog.json", metadata)):
                with (args.out / name).open("xb") as stream:
                    stream.write(contents)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    action = "Would create" if args.dry_run else "Created"
    message = f"{action} {args.out / filename} and {args.out / 'catalog.json'}"
    try:
        print(message)
    except UnicodeEncodeError:
        print(message.encode("ascii", "backslashreplace").decode("ascii"))
    print("SHA-256", sha256(payload).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
