"""Check the pinned packages and direct build inputs of a generated project."""

import argparse
import json
from pathlib import Path
import sys

from rattle_catalog import _regular, parse_catalog, read_json
from rattle_init import _build_labels, _module, _name, version_flag
from rattle_vendor import require_layout, verify_vendor


def _verify_text(path: Path, expected: str):
    with _regular(path, 1024 * 1024) as f:
        raw = f.read(1024 * 1024 + 1)
    if raw.replace(b"\r\n", b"\n") != expected.encode("utf-8"):
        raise ValueError(f"{path.name} differs from rattle.lock. Review the change before building.")


def check_project(root: Path, catalog: Path | None = None) -> dict:
    """Verify offline using the project snapshot, independently of today's bundled versions."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Provide a real project directory.")
    data = read_json(root / "rattle.lock")
    if set(data) != {"schema", "project", "direct", "package"} or data["schema"] != "rattle-lock/1":
        raise ValueError("Expected a rattle-lock/1 project lock.")
    try:
        name = _name(data["project"]) if isinstance(data["project"], str) else None
    except argparse.ArgumentTypeError as exc:
        raise ValueError("Invalid project name in rattle.lock.") from exc
    if not name:
        raise ValueError("Missing project name in rattle.lock.")
    direct = data["direct"]
    if (not isinstance(direct, list) or not all(isinstance(key, str) for key in direct)
            or direct != sorted(set(direct)) or bool(direct) != (data["package"] is not None)):
        raise ValueError("Invalid direct dependency list in rattle.lock.")

    package, closure, labels, verified = None, [], (), 0
    module = _module(name, False)
    if direct:
        package = parse_catalog(data["package"])
        closure = package.closure(direct)
        if data["package"] != package.snapshot(direct):
            raise ValueError("Lock contains unselected exports or inconsistent dependency metadata.")
        if name == package.module or any(name == package.libraries[k].crate for k in closure):
            raise ValueError("The project name collides with a locked dependency.")
        labels = tuple(package.libraries[k].label for k in direct)
        if package.local:
            if not package.files or "MODULE.bazel" not in package.files:
                raise ValueError("Local packages must lock the complete vendored source inventory.")
            require_layout(package.files, (entry.label for entry in package.libraries.values()))
            verify_vendor(root, package.module, package.version, package.files)
            verified = len(package.files)
            module += "\n" + package.vendor_override()
        else:
            module += "\n" + package.override(root / "rattle.lock")

    _verify_text(root / "MODULE.bazel", module)
    _verify_text(root / "BUILD.bazel", _build_labels(name, labels))
    if catalog is not None:
        if package is None:
            raise ValueError("This project has no locked package to compare.")
        current = parse_catalog(read_json(catalog))
        contents = current.local_sources(catalog) if current.local else None
        if current.snapshot(direct, contents) != data["package"]:
            raise ValueError("The supplied catalog differs from the locked package. Review the pin.")

    return {
        "schema": "rattle-lock-check/1", "status": "ok", "project": name,
        "module": package.module if package else None, "version": package.version if package else None,
        "sha256": package.sha256 if package else None, "direct": direct, "closure": closure,
        "targets": [
            {"library": key, "label": package.libraries[key].label,
             "uses": list(package.libraries[key].uses), "direct": key in direct}
            for key in closure
        ],
        "vendored_files": verified, "catalog_compared": catalog is not None,
    }


def _tree(report):
    print(f"//:{report['project']}")
    if not report["module"]:
        print("  No selected packages.")
        return
    print(f"  {report['module']} {report['version']}")
    entries = {row["library"]: row for row in report["targets"]}
    printed = set()

    def visit(key, indent):
        node = entries[key]
        suffix = " (already shown)" if key in printed else ""
        print(f"{indent}{key}  {node['label']}{suffix}")
        if key not in printed:
            printed.add(key)
            for child in node["uses"]:
                visit(child, indent + "  ")

    for name in report["direct"]:
        visit(name, "    ")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="rattle-lock", description=__doc__, allow_abbrev=False)
    version_flag(parser)
    parser.add_argument("--project", type=Path, default=Path("."), help="path to a generated project")
    parser.add_argument("--catalog", type=Path, help="also compare the selected exports to this local catalog")
    parser.add_argument("--check", action="store_true", help="print a short verdict instead of the dependency tree")
    parser.add_argument("--json", action="store_true", help="report machine-readable dependencies and status")
    args = parser.parse_args(argv)
    try:
        report = check_project(args.project, args.catalog)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"schema": "rattle-lock-check/1", "status": "error", "error": str(exc)}))
        else:
            print(f"rattle-lock: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report))
    else:
        if not args.check:
            _tree(report)
        print(f"Lock matches //:{report['project']}. {len(report['direct'])} direct targets, "
              f"{report['vendored_files']} vendored files checked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
