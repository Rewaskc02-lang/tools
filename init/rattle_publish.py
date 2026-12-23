"""Prepare a release archive and a reviewable registry proposal entirely offline."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from rattle_catalog import _check_zip, parse_catalog, read_json
from rattle_init import _write
from rattle_pack import _build
from rattle_vendor import _directory


GUIDE = "https://github.com/rattle-stack/registry/blob/main/CONTRIBUTING.md"
REPOSITORY = re.compile(r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/"
                        r"([A-Za-z0-9][A-Za-z0-9_.-]{0,99})")
PREFIX = re.compile(r"[a-z](?:[a-z0-9-]{0,30}[a-z0-9])?")
TAG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, f"Use {option_string} once.")
        setattr(namespace, self.dest, values)


def register(sub):
    cli = sub.add_parser("prepare", allow_abbrev=False, description=__doc__,
                         help="prepare an offline release ZIP and registry proposal")
    cli.add_argument("manifest", type=Path, metavar="MANIFEST", help="local rattle-package/1 manifest")
    cli.add_argument("--source", required=True, action=_Once, metavar="URL",
                     help="original repository, https://github.com/OWNER/REPO")
    cli.add_argument("--author", required=True, action=_Once, metavar="NAME", help="original author or team")
    cli.add_argument("--license", required=True, action=_Once, metavar="SPDX", help="license identifier")
    cli.add_argument("--prefix", required=True, action=_Once, metavar="NAMESPACE",
                     help="short package prefix, for example sample for sample-wire")
    cli.add_argument("--details", type=Path, action=_Once, metavar="FILE",
                     help="optional local listing details and evidence")
    cli.add_argument("--out", type=Path, action=_Once, metavar="NEW_DIR",
                     help="fresh output directory, required when writing")
    cli.add_argument("--dry-run", action="store_true", help="show the inventory and checksums without writing")
    cli.add_argument("--json", action="store_true", help="print the proposed catalog and listing as JSON")
    return cli


def _text(value, key, limit, *, multiline=False):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(not c.isprintable() and not (multiline and c == "\n") for c in value)):
        raise ValueError(f"Expected printable {key} text of 1 to {limit} characters.")


def _link(value, key):
    _text(value, key, 1024)
    url = urlsplit(value)
    path = unquote(url.path)
    if (not value.startswith("https://") or not value.isascii() or url.netloc != url.hostname
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", url.netloc)
            or ".." in url.netloc or " " in value or "\\" in value or "\\" in path
            or ".." in path.split("/") or not path.isprintable()):
        raise ValueError(f"Expected a plain HTTPS link for {key} without credentials or a port.")


def _identity(args) -> dict:
    source = REPOSITORY.fullmatch(args.source)
    if not source or args.source.endswith((".git", ".")):
        raise ValueError("Use the original --source https://github.com/OWNER/REPO without a suffix.")
    _text(args.author, "author", 100)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]{0,99}", args.license):
        raise ValueError("Provide a single SPDX identifier such as Apache-2.0 or MIT with --license.")
    if not PREFIX.fullmatch(args.prefix):
        raise ValueError("Use a lowercase --prefix of 1 to 32 characters starting with a letter, "
                         "with digits and internal hyphens allowed.")
    return {"author": args.author, "author_url": "https://github.com/" + source[1],
            "source": args.source, "short": args.prefix, "license": args.license}


def _fields(data, allowed, context):
    if not isinstance(data, dict):
        raise ValueError(f"Expected an object for {context}.")
    unknown = set(data) - set(allowed)
    if unknown:
        raise ValueError(f"Unknown {context} field {min(unknown)!r}.")


def _details(identity, overrides, spec):
    _fields(overrides, {*identity, "kind", "libraries", "evidence"}, "details")
    for key, expected in identity.items():
        if key in overrides and overrides[key] != expected:
            raise ValueError(f"Details disagree with the supplied {key}. Check the original attribution.")
    kind = overrides.get("kind", "library")
    if kind not in ("library", "example"):
        raise ValueError("Package kind must be library or example.")
    evidence = overrides.get("evidence", {
        "label": "Author submission", "url": identity["source"],
        "scope": "Prepared locally from a file list. Packaging checks metadata and digests only. "
                 "No build or independent verification is claimed.",
    })
    if not isinstance(evidence, dict) or set(evidence) != {"label", "url", "scope"}:
        raise ValueError("Include a label, url and scope together for evidence.")
    _text(evidence["label"], "evidence label", 60)
    _text(evidence["scope"], "evidence scope", 480)
    _link(evidence["url"], "evidence")
    supplied = overrides.get("libraries", {})
    _fields(supplied, spec.libraries, "libraries")
    libraries = {}
    for key, lib in spec.libraries.items():
        custom = supplied.get(key, {})
        _fields(custom, {"summary", "docs", "usage", "tags"}, key)
        info = {
            "summary": f"Use {lib.crate} from {spec.module} in a Rattle project.",
            "docs": identity["source"], "tags": ["rattle"],
            "usage": lib.example or f"// See the author's documentation for {lib.crate}.",
            **custom,
        }
        _text(info["summary"], f"{key} summary", 260)
        _text(info["usage"], f"{key} usage", 1200, multiline=True)
        _link(info["docs"], f"{key} docs")
        tags = info["tags"]
        if (not isinstance(tags, list) or not 1 <= len(tags) <= 12
                or any(not isinstance(tag, str) or not TAG.fullmatch(tag) for tag in tags)):
            raise ValueError(f"Use 1 to 12 lowercase tags of up to 32 characters for {key}.")
        libraries[key] = info
    return {**identity, "kind": kind, "evidence": evidence, "libraries": libraries}


def _registry_module(spec, contents):
    """Match the registry's initial, intentionally small module format without evaluating it."""
    if any(name.endswith("/MODULE.bazel") for name in contents):
        raise ValueError("The registry cannot include nested MODULE.bazel files.")
    raw = contents["MODULE.bazel"]
    declaration = (r'\s*module\(\s*name\s*=\s*"' + re.escape(spec.module) + r'"\s*,\s*version\s*=\s*"'
                   + re.escape(spec.version) + r'"\s*,?\s*\)\s*bazel_dep\(\s*name\s*=\s*"rattle"\s*,?\s*\)\s*')
    if len(raw) >= 16384 or not re.fullmatch(declaration, raw.decode("utf-8")):
        raise ValueError('Registry proposals require MODULE.bazel under 16 KiB with only '
                         'module(name = "...", version = "...") and bazel_dep(name = "rattle").')
    return raw


def _encode(data):
    raw = (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if len(raw) > 1024 * 1024:
        raise ValueError("Proposed registry JSON exceeds 1 MiB.")
    return raw


def _plan(args):
    identity = _identity(args)
    overrides = read_json(args.details) if args.details else {}
    with _directory(args.manifest.parent):
        filename, payload, metadata = _build(args.manifest, None)
    # Derive the release URL from the actual package. Use only the archive
    # bytes for the proposal so an intervening source edit cannot change it.
    catalog = json.loads(metadata)
    catalog["url"] = f"{args.source}/releases/download/v{catalog['version']}/{filename}"
    spec = parse_catalog(catalog)
    if filename != f"{spec.module}-{spec.version}.zip":
        raise ValueError("The archive name must include the exact module name and version.")
    if sha256(payload).hexdigest() != spec.sha256:
        raise ValueError("Packed archive differs from the proposed catalog.")
    members = _check_zip(BytesIO(payload), spec.strip_prefix, spec.files)
    module = _registry_module(spec, members)
    details = _details(identity, overrides, spec)
    folder = f"packages/{spec.module}/{spec.version}"
    files = {
        filename: payload,
        f"{folder}/catalog.json": _encode(catalog),
        f"{folder}/details.json": _encode(details),
        f"{folder}/MODULE.bazel": module,
    }
    sums = {name: sha256(raw).hexdigest() for name, raw in files.items()}
    files["SHA256SUMS"] = "".join(f"{digest}  {name}\n" for name, digest in sums.items()).encode()
    report = {
        "schema": "rattle-stack-prepare/1", "status": "dry_run" if args.dry_run else "prepared",
        "module": spec.module, "version": spec.version, "archive": filename, "url": spec.url,
        "sha256": spec.sha256, "catalog_sha256": sums[f"{folder}/catalog.json"],
        "packages": [args.prefix + "-" + name.replace("_", "-") for name in spec.libraries],
        "proposal": folder, "files": list(files), "members": {k: len(v) for k, v in members.items()},
        "catalog": catalog, "details": details, "submission_guide": GUIDE,
    }
    return report, files


def _destination(manifest: Path, out: Path) -> Path:
    if not out.name or out.name in (".", ".."):
        raise ValueError("Choose a new output directory with --out.")
    with _directory(out.parent):
        dest = out.parent.resolve(strict=True) / out.name
    if os.path.lexists(dest):
        raise ValueError(f"{out} already exists. Choose a new output directory.")
    source = manifest.parent.resolve(strict=True)
    if dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError("Choose --out outside the package source tree, for example ../release.")
    return dest


def _show(line):
    try:
        print(line)
    except UnicodeEncodeError:
        print(line.encode("ascii", "backslashreplace").decode("ascii"))


def run(args):
    if args.out is None and not args.dry_run:
        raise ValueError("Use --dry-run to preview or --out NEW_DIR to prepare a release.")
    dest = _destination(args.manifest, args.out) if args.out is not None else None
    report, files = _plan(args)
    if not args.dry_run:
        with TemporaryDirectory(dir=dest.parent, prefix=".rattle-prepare-") as tmp:
            stage = Path(tmp) / "prepared"
            stage.mkdir()
            _write(stage, files)
            if _destination(args.manifest, args.out) != dest:
                raise ValueError("The output parent changed during preparation.")
            stage.rename(dest)
    if args.json:
        print(json.dumps(report))
        return 0
    action = "Would prepare" if args.dry_run else "Prepared"
    print(f"{action} {report['module']} {report['version']} for {', '.join(report['packages'])}")
    details = report["details"]
    _show(f"Original author  {details['author']} ({details['author_url']})")
    print(f"License  {details['license']}")
    _show(f"Evidence  {details['evidence']['label']} ({details['evidence']['url']})")
    _show(f"Scope  {details['evidence']['scope']}")
    print(f"Release asset  {report['url']}")
    print(f"Archive SHA-256  {report['sha256']}")
    print(f"Catalog SHA-256  {report['catalog_sha256']}")
    print(f"Archive contents ({len(report['members'])} files)")
    for name, length in report["members"].items():
        print(f"  {length:>8} bytes  {name}")
    print("Proposed files" if args.dry_run else "Prepared files")
    for name in report["files"]:
        path = str(args.out / name) if args.out else name
        _show(f"  {path}")
    print("Review the author, license, examples and evidence in details.json.")
    print("No builds, uploads or submissions were made.")
    print(f"Submission guide  {GUIDE}")
    return 0
