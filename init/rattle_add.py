"""Add Core targets to a generated project or inspect an external catalog offline."""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from rattle_catalog import parse_catalog, read_json
from rattle_init import (CORE_VERSION, CORE_SHA256, CORE_URL, LIBRARIES, _build, _lock_text, _module, _name, catalog,
                         core_override, label, version_flag)


def _read(path: Path) -> str:
    meta = path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > 65536:
        raise ValueError(f"Expected a small, regular, unlinked {path.name}.")
    return path.read_bytes().decode("utf-8")


def _lf(text: str) -> str:
    """Accept a checkout using either LF or CRLF, never a mix within one file."""
    if "\r" in text:
        rest = text.replace("\r\n", "")
        if "\n" in rest or "\r" in rest:
            raise ValueError("Mixed or unsupported line endings in generated Bazel files.")
        return text.replace("\r\n", "\n")
    return text


def _writable(path: Path) -> int:
    meta = path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise ValueError(f"Expected a regular file with a single link at {path.name}.")
    if not meta.st_mode & 0o222 or not os.access(path, os.W_OK):
        raise ValueError(f"{path.name} is read-only.")
    return stat.S_IMODE(meta.st_mode)


def inspect(root: Path) -> tuple[str, tuple[str, ...], dict[str, str]]:
    """Only recognize the exact generator layouts. Never evaluate Starlark."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Provide a real project root.")
    files = {k: _read(root / k) for k in ("MODULE.bazel", "BUILD.bazel")}
    module, build = _lf(files["MODULE.bazel"]), _lf(files["BUILD.bazel"])
    header = re.match(r'module\(name = "([a-z][a-z0-9_]*)"\)\n', module)
    if not header:
        raise ValueError("Cannot recognize the generated MODULE.bazel.")
    name = _name(header[1])
    if module not in (_module(name, False), _module(name, True)):
        raise ValueError("MODULE.bazel was customized or pins a different release.")
    selected = tuple(k for k in sorted(LIBRARIES) if f'"{label(k)}"' in build)
    if build != _build(name, selected):
        raise ValueError("BUILD.bazel differs from the generated template.")
    if selected and module != _module(name, True):
        raise ValueError("The selected targets are missing the Core archive pin.")
    return name, selected, files


def _core_lock(path, name, selected, requested):
    """Accept only the exact Core snapshot, including an interrupted final write."""
    try:
        previous = _read(path)
    except FileNotFoundError:
        return None  # Projects generated before 0.3 had no rattle.lock.
    if _lf(previous) == _lock_text(name, selected):
        return previous
    # If the build files were written before an interruption, adding the exact
    # same selection again safely completes the final lock write.
    try:
        old = json.loads(previous)
        direct = old.get("direct") if isinstance(old, dict) else None
        if (requested and isinstance(direct, list) and all(k in LIBRARIES for k in direct)
                and set(direct) | set(requested) == set(selected)
                and _lf(previous) == _lock_text(name, tuple(sorted(set(direct))))):
            return previous
    except (ValueError, TypeError, RecursionError):
        pass
    raise ValueError("rattle.lock was customized or no longer matches the project.")


def _update(path: Path, before: str | None, after: str) -> None:
    """Stage a full file in the same directory. Preserve permissions and recheck for edits."""
    mode = _writable(path) if before is not None else None
    initial = before is None and os.name == "posix"
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".rattle-add-", delete=initial) as f:
        f.write(after.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
        if initial:
            # A first lock must be complete when visible and cannot overwrite a racing writer.
            os.link(f.name, path)
            return
        if mode is not None:
            os.chmod(f.name, mode & 0o777)
    if before is None:
        # Windows rename refuses an existing destination.
        os.rename(f.name, path)
        return
    if _read(path) != before or _writable(path) != mode:
        raise ValueError(f"Concurrent edit to {path.name}. Unapplied file retained at {f.name}.")
    os.replace(f.name, path)


def _metadata(libs: tuple[str, ...]) -> dict:
    return {
        "schema": "rattle-add/1",
        "module": "rattlestack_core",
        "version": CORE_VERSION,
        "sha256": CORE_SHA256,
        "url": CORE_URL,
        "targets": [
            {"library": key, "label": label(key), "imports": LIBRARIES[key].imports,
             "uses": list(LIBRARIES[key].uses)}
            for key in libs
        ],
    }


def _show(libs: tuple[str, ...]) -> None:
    print("# MODULE.bazel in the application root")
    print(core_override())
    print("# Add these labels to your library's deps")
    for lib in libs:
        print(f'    "{label(lib)}",')
    print("\n// Example imports for src/lib.rt")
    for lib in libs:
        print(LIBRARIES[lib].imports)


def _show_external(path: Path, names: tuple[str, ...], as_json: bool) -> None:
    """Handle external data before any access to the current project."""
    spec = parse_catalog(read_json(path))
    report = {
        "schema": "rattle-add/1",
        "module": spec.module,
        "version": spec.version,
        "sha256": spec.sha256,
        "url": spec.url,
        "strip_prefix": spec.strip_prefix,
    }
    if not names:
        if as_json:
            report["targets"] = [
                {"library": key, "label": lib.label, "crate": lib.crate,
                 "imports": lib.example, "uses": list(lib.uses)}
                for key, lib in spec.libraries.items()
            ]
            print(json.dumps(report))
        else:
            print(spec.listing())
        return

    plan = spec.select(path, names)
    if as_json:
        report.update(module_bazel=plan.module_bazel, deps=plan.deps, imports=plan.imports,
                      qualified=list(plan.qualified), sha256_checked=spec.url.startswith("./"),
                      direct=list(names), closure=plan.closure)
        print(json.dumps(report))
    else:
        print("# MODULE.bazel in the application root")
        print(plan.module_bazel)
        print("# Add these labels to your library's deps")
        for target in plan.deps:
            print(f'    "{target}",')
        if plan.imports:
            print("\n// Example imports for src/lib.rt")
            print("\n".join(plan.imports))
        for name in plan.qualified:
            print(f"// Use {name} directly to avoid a name collision.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="rattle-add", description=__doc__, allow_abbrev=False)
    version_flag(parser)
    parser.add_argument("libraries", nargs="*", metavar="LIBRARY")
    parser.add_argument("--project", type=Path, help="root of a generated project for Core operations")
    parser.add_argument("--catalog", type=Path, action="append", metavar="FILE",
                        help="read a local catalog with --list or --print only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="list the selected catalog, defaulting to bundled Core")
    mode.add_argument("--print", action="store_true", dest="show", help="print snippets for a custom project")
    mode.add_argument("--dry-run", action="store_true", help="show the exact proposed diff")
    mode.add_argument("--check", action="store_true", help="check the pin and list direct dependencies")
    parser.add_argument("--json", action="store_true", help="structured output for --list, --check or --catalog with --print")
    args = parser.parse_args(argv)
    wanted = tuple(sorted(set(args.libraries)))
    if args.catalog:
        try:
            if len(args.catalog) != 1 or args.project is not None or not (args.list or args.show):
                raise ValueError("Use one --catalog PATH with --list or --print. Project edits are disabled.")
            if args.list and wanted:
                raise ValueError("Omit library names with --list.")
            if args.show and not wanted:
                raise ValueError("Provide at least one library name with --print.")
            _show_external(args.catalog[0], wanted, args.json)
            return 0
        except (OSError, ValueError) as error:
            if args.json:
                print(json.dumps({"error": str(error)}))
            else:
                print(f"rattle-add: {error}", file=sys.stderr)
            return 2
    if args.json and not (args.list or args.check):
        parser.error("--json requires --list, --check or --catalog with --print")
    if args.project is None:
        args.project = Path(".")
    unknown = sorted(set(wanted) - set(LIBRARIES))
    if unknown:
        parser.error(f"unknown libraries {', '.join(unknown)}. Use --list for available targets.")
    if args.list or args.check:
        if wanted:
            parser.error("omit library names when using --list or --check")
    elif not wanted:
        parser.error("provide a library or use --list")
    if args.list:
        print(json.dumps(_metadata(tuple(LIBRARIES))) if args.json else catalog())
        return 0
    if args.show:
        _show(wanted)
        return 0
    try:
        name, selected, before = inspect(args.project)
        before["rattle.lock"] = _core_lock(args.project / "rattle.lock", name, selected, wanted)
        if args.check:
            pinned = _lf(before["MODULE.bazel"]) == _module(name, True)
            if args.json:
                print(json.dumps({"target": f"//:{name}", "configured": bool(selected),
                                  "pin": _metadata(selected) if pinned else None}))
                return 0
            print(f"Target //:{name}")
            if pinned:
                print(f"Core pin matches {CORE_VERSION}")
            for lib in selected:
                print(label(lib))
            if not selected:
                print("No Core targets selected.")
            print("Static configuration only. Use rattle-check for a build.")
            return 0
        total = tuple(sorted(set(selected) | set(wanted)))
        after = {"MODULE.bazel": _module(name, True), "BUILD.bazel": _build(name, total),
                 "rattle.lock": _lock_text(name, total)}
        for key, original in before.items():
            if original and "\r\n" in original:
                after[key] = after[key].replace("\n", "\r\n")
        if before == after:
            print("All requested Core targets are already configured.")
            return 0
        if not args.dry_run:
            for key in after:
                if before[key] is not None and before[key] != after[key]:
                    _writable(args.project / key)
        # Pin before selecting new deps. Commit the lock only after the build files.
        for key in ("MODULE.bazel", "BUILD.bazel", "rattle.lock"):
            if before[key] == after[key]:
                continue
            if args.dry_run:
                print("".join(difflib.unified_diff(
                    _lf(before[key] or "").splitlines(True), _lf(after[key]).splitlines(True),
                    fromfile="a/" + key if before[key] is not None else "/dev/null", tofile="b/" + key)), end="")
            else:
                _update(args.project / key, before[key], after[key])
                print(f"Updated {key}")
        if not args.dry_run:
            print("Example imports for your source:")
            for lib in wanted:
                print(LIBRARIES[lib].imports)
            print("Run rattle-check to fetch the pinned source and check your target.")
        return 0
    except (OSError, ValueError, argparse.ArgumentTypeError) as error:
        if args.json:
            print(json.dumps({"error": str(error)}))
            return 2
        print(f"rattle-add: {error}", file=sys.stderr)
        print("Use --print LIBRARY for manual setup.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
