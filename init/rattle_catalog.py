"""Read a local Rattle library catalog as data, without evaluating build files."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from rattle_init import _RESERVED


_SCHEMA = "rattle-catalog/1"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[a-z](?:[a-z0-9_]*[a-z0-9])?")
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")
_COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", re.I)
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


@contextmanager
def _regular(path: Path, limit: int):
    """Open the explicit input only. Check type and size before reading."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
        raise ValueError(f"Expected an unlinked regular file up to {limit} bytes at {path}.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_size > limit:
            raise ValueError(f"Input changed while reading {path}.")
        yield stream


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key {key!r}.")
        obj[key] = value
    return obj


def read_json(path: Path) -> dict:
    limit = 1024 * 1024
    with _regular(path, limit) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Manifest or catalog exceeds 1 MiB.")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError as exc:
        raise ValueError("JSON nesting is too deep.") from exc
    if not isinstance(doc, dict):
        raise ValueError("Expected a JSON object.")
    return doc


def safe_member(name: str) -> str:
    """Use a conservative shared subset of POSIX, Windows and Bazel paths."""
    if (not isinstance(name, str) or not 1 <= len(name) <= 240
            or any(not _COMPONENT.fullmatch(part) or part.endswith(".") or _DEVICE.fullmatch(part)
                   for part in name.split("/"))):
        raise ValueError(f"Expected a safe relative path, got {name!r}.")
    return name


def _fields(obj, required, optional, context):
    if not isinstance(obj, dict):
        raise ValueError(f"{context} must be an object.")
    missing = required - obj.keys()
    if missing:
        raise ValueError(f"{context} needs {', '.join(sorted(missing))}.")
    unknown = obj.keys() - required - optional
    if unknown:
        raise ValueError(f"Unexpected field in {context}: {sorted(unknown)[0]!r}.")


def _name(value, kind):
    if not isinstance(value, str) or len(value) > 64 or not _NAME.fullmatch(value):
        raise ValueError(f"Invalid {kind} name {value!r}.")
    return value


def _sha(value, field):
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ValueError(f"{field} must be a 64-digit lowercase SHA-256 digest.")


def _source(url, version):
    """Local archives are adjacent only. Remote URLs are never dereferenced here."""
    if not isinstance(url, str) or not url.isascii() or not url.isprintable() or len(url) > 2048:
        raise ValueError("Invalid source URL.")
    if url.startswith("./"):
        name = safe_member(url[2:])
        if "/" in name or not name.endswith(".zip"):
            raise ValueError("Local URL must be ./NAME.zip next to the catalog.")
        path = name
    else:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (not url.startswith("https://") or len(host) > 253
                or any(not _HOST.fullmatch(piece) for piece in host.split("."))
                or parts.netloc.lower() != host or parts.query or parts.fragment
                or "?" in url or "#" in url):
            raise ValueError("Use an HTTPS archive URL without credentials, port, query or fragment.")
        path = safe_member(parts.path[1:])
        if not path.endswith((".zip", ".tar.gz", ".tar.xz", ".tar.bz2")):
            raise ValueError("Expected a supported source archive URL.")
    if not re.search(rf"(?:^|[-/_\.])v?{re.escape(version)}(?=$|[-/_\.])", path):
        raise ValueError("The URL path must include the declared version.")


@dataclass(frozen=True)
class Export:
    label: str
    crate: str
    uses: tuple[str, ...]
    symbol: str | None

    @property
    def example(self) -> str:
        return f"use {self.crate}::{self.symbol};" if self.symbol else ""


@dataclass(frozen=True)
class Selection:
    module_bazel: str
    deps: tuple[str, ...]
    imports: tuple[str, ...]
    closure: tuple[str, ...]


@dataclass(frozen=True)
class Catalog:
    module: str
    version: str
    url: str
    sha256: str
    strip_prefix: str
    libraries: dict[str, Export]

    def closure(self, names):
        seen, pending = set(), list(names)
        while pending:
            name = pending.pop()
            if name not in self.libraries:
                raise ValueError(f"Unknown library {name!r} in {self.module}. Use --list.")
            if name not in seen:
                seen.add(name)
                pending.extend(self.libraries[name].uses)
        return sorted(seen)

    def listing(self) -> str:
        lines = [f"{self.module} {self.version}"]
        for key, lib in self.libraries.items():
            extra = f" (uses {', '.join(lib.uses)})" if lib.uses else ""
            lines.append(f"  {key:<12} {lib.label}{extra}")
        return "\n".join(lines)

    def select(self, path: Path, names) -> Selection:
        names = sorted(set(names))
        closure = tuple(self.closure(names))
        direct = [self.libraries[name] for name in names]
        symbols = [lib.symbol for lib in direct if lib.symbol]
        if len(symbols) != len(set(symbols)):
            raise ValueError("Ambiguous imports. Inspect the targets individually and qualify the calls.")
        return Selection(self.override(path), tuple(lib.label for lib in direct),
                         tuple(lib.example for lib in direct if lib.example), closure)

    def override(self, path: Path) -> str:
        url = self.url
        if url.startswith("./"):
            archive = path.parent / url[2:]
            with _regular(archive, 64 * 1024 * 1024) as stream:
                actual = file_digest(stream, "sha256").hexdigest()
            if actual != self.sha256:
                raise ValueError("The adjacent ZIP does not match the catalog SHA-256.")
            url = archive.resolve(strict=True).as_uri()
        return f'''bazel_dep(name = "{self.module}", version = "{self.version}")
archive_override(
    module_name = "{self.module}",
    urls = ["{url}"],
    sha256 = "{self.sha256}",
    strip_prefix = "{self.strip_prefix}",
)
'''


def _exports(raw, module):
    if not isinstance(raw, dict) or not 1 <= len(raw) <= 128:
        raise ValueError("libraries must map 1 to 128 names to exports.")
    libraries = {}
    crates = set()
    for key, item in sorted(raw.items()):
        _name(key, "library")
        _fields(item, {"label", "crate", "uses"}, {"symbol"}, key)
        crate = _name(item["crate"], "crate")
        if (crate in crates or (crate in raw and crate != key)
                or crate in {"all", "core", "std", "self", "crate", "super", "rattle"}):
            raise ValueError(f"Ambiguous or reserved crate name {crate!r}.")
        crates.add(crate)
        label = item["label"]
        if not isinstance(label, str) or not label.startswith(f"@{module}//"):
            raise ValueError(f"Label for {key} must belong to @{module}.")
        package, _, target = label[len(module) + 3:].partition(":")
        if target != crate:
            raise ValueError(f"Label for {key} must name the crate {crate!r}.")
        if package:
            safe_member(package)
        uses = item["uses"]
        if not isinstance(uses, list) or any(not isinstance(k, str) or k not in raw for k in uses):
            raise ValueError(f"Invalid or unknown dependency in {key}.uses.")
        if len(set(uses)) != len(uses):
            raise ValueError(f"Duplicate dependency in {key}.uses.")
        symbol = item.get("symbol")
        if "symbol" in item and _name(symbol, "symbol") in _RESERVED:
            raise ValueError(f"Reserved symbol in {key}.")
        libraries[key] = Export(label, crate, tuple(sorted(uses)), symbol)

    # Validate *all* exports, including components not selected for printing.
    complete = set()

    def visit(key, path):
        if key in path:
            raise ValueError("Dependency cycle: " + " -> ".join((*path, key)))
        if key not in complete:
            for child in libraries[key].uses:
                visit(child, (*path, key))
            complete.add(key)

    for key in libraries:
        visit(key, ())
    return libraries


def parse_catalog(data: dict) -> Catalog:
    _fields(data, {"schema", "module", "version", "url", "sha256", "strip_prefix", "libraries"},
            {"files"}, "Catalog")
    module = _name(data["module"], "module")
    core = data["schema"] == "rattlestack-core/1" and module == "rattlestack_core"
    if data["schema"] != _SCHEMA and not core:
        raise ValueError(f"Unsupported catalog schema. Expected {_SCHEMA}.")
    if not core and module in _RESERVED:
        raise ValueError(f"Reserved module name {module!r}.")
    version = data["version"]
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("Use a numeric X.Y.Z version without leading zeros.")
    _source(data["url"], version)
    _sha(data["sha256"], "sha256")
    prefix = safe_member(data["strip_prefix"])
    libraries = _exports(data["libraries"], module)
    files = data.get("files", {})
    if not isinstance(files, dict) or len(files) > 1024:
        raise ValueError("files must map at most 1024 paths to SHA-256 digests.")
    seen = set()
    for name, sha in files.items():
        folded = safe_member(name).lower()
        if folded in seen:
            raise ValueError(f"Duplicate portable file path {name!r}.")
        seen.add(folded)
        _sha(sha, name)
    return Catalog(module, version, data["url"], data["sha256"], prefix, libraries)
