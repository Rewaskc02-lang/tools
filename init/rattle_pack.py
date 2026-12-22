"""Build a local, reproducible source ZIP and catalog from a Rattle package manifest."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import stat
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from rattle_catalog import parse_catalog, read_json, safe_member
from rattle_init import version_flag


MEMBER_LIMIT = 4 * 1024 * 1024
SOURCE_LIMIT = 32 * 1024 * 1024
CATALOG_LIMIT = 1024 * 1024


def _plan(manifest: dict, url: str | None) -> dict:
    fields = {"schema", "module", "version", "libraries", "files"}
    if set(manifest) != fields or manifest["schema"] != "rattle-package/1":
        raise ValueError("Expected a rattle-package/1 manifest with module, version, libraries and files.")
    names = manifest["files"]
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError("files must be a list of relative file paths.")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate file paths are not allowed.")
    for name in names:
        path = PurePosixPath(safe_member(name))
        if (path.name not in {"MODULE.bazel", "BUILD.bazel", "LICENSE", "NOTICE"}
                and path.suffix not in {".rt", ".antt"}):
            raise ValueError(f"Unsupported source file {name!r}. See rattle-pack --help.")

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


def _read_member(root: Path, name: str) -> bytes:
    # Open each directory relative to its verified parent. A symlink swap
    # between a path check and the open must not redirect a POSIX read.
    with ExitStack() as handles:
        parent = None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        target = root / name
        if os.name == "posix":
            parts = name.split("/")
            for part in (root, *parts[:-1]):
                parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                handles.callback(os.close, parent)
            target = parts[-1]
            flags |= os.O_NOFOLLOW | os.O_NONBLOCK
        elif target.resolve(strict=True) != target:
            raise ValueError(f"Linked input {name!r} is not allowed.")
        before = os.stat(target, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError(f"Expected an unlinked regular file at {name!r}.")
        if before.st_size > MEMBER_LIMIT:
            raise ValueError(f"Source {name!r} exceeds 4 MiB.")
        with os.fdopen(os.open(target, flags, dir_fd=parent), "rb") as source:
            if not os.path.samestat(before, os.fstat(source.fileno())):
                raise ValueError(f"Source changed while opening {name!r}.")
            data = source.read(MEMBER_LIMIT + 1)
        if len(data) > MEMBER_LIMIT:
            raise ValueError(f"Source {name!r} exceeds 4 MiB.")
        return data


def _build(manifest: Path, url: str | None) -> tuple[str, bytes, bytes]:
    catalog = _plan(read_json(manifest), url)
    root = manifest.parent.resolve(strict=True)
    prefix = catalog["strip_prefix"]
    output = BytesIO()
    total = 0
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        for name in catalog["files"]:
            data = _read_member(root, name)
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
    print("Would create" if args.dry_run else "Created", args.out / filename, "and", args.out / "catalog.json")
    print("SHA-256", sha256(payload).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
