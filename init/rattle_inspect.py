"""Explain a local dependency graph and compare its pins to an index without making edits."""

from collections import deque
import json
from pathlib import Path

from rattle_lock import check_project, read_project


def register(sub):
    audit_parser = sub.add_parser("audit", allow_abbrev=False,
                                  help="check locked releases for changed or withdrawn registry entries")
    why_parser = sub.add_parser("why", allow_abbrev=False, help="show why a library is present, offline")
    why_parser.add_argument("library", metavar="[MODULE:]LIBRARY")
    for parser in (audit_parser, why_parser):
        parser.add_argument("--project", type=Path, action="append", metavar="DIR")
        parser.add_argument("--json", action="store_true")


def checked_project(path):
    check_project(path)
    return read_project(path)


def why(project, selector):
    """One shortest dependency path from each direct dependency that reaches selector."""
    module, sep, name = selector.rpartition(":")
    if sep and not module:
        raise ValueError("Provide MODULE:LIBRARY or the bare library name.")
    choices = [p for p in project.packages if (not sep or p.spec.module == module) and name in p.spec.libraries]
    if not choices:
        raise ValueError(f"{selector!r} is not in the project's locked graph.")
    if len(choices) > 1:
        options = ", ".join(f"{p.spec.module}:{name}" for p in choices)
        raise ValueError(f"Choose a qualified name: {options}")
    package, = choices
    spec = package.spec
    paths = []
    for direct in sorted(package.direct):
        to_visit = deque([[direct]])
        seen = {direct}
        while to_visit:
            path = to_visit.popleft()
            if path[-1] == name:
                paths.append(path)
                break
            for key in spec.libraries[path[-1]].uses:
                if key not in seen:
                    seen.add(key)
                    to_visit.append([*path, key])
    return {"schema": "rattle-why/1", "project": project.name, "library": name,
            "module": spec.module, "version": spec.version, "direct": name in package.direct, "paths": paths}


def audit(project, modules, get_catalog):
    """Read only catalog data. Local archives and non-indexed projects remain explicit."""
    rows = []
    for item in project.packages:
        spec = item.spec
        name, version = spec.module, spec.version
        row = dict(module=name, version=version, sha256=spec.sha256, status="unlisted")
        if spec.local:
            row["status"] = "vendored"
        elif name in modules:
            record = modules[name]
            versions = record["versions"]
            yanked = record["yanked"]
            if not isinstance(versions, dict) or not isinstance(yanked, dict):
                raise ValueError("Invalid registry history.")
            keys = {v for v in versions if v not in yanked
                    and set(item.direct) <= set(versions[v]["exports"])}
            if keys:
                row["latest"] = max(keys, key=lambda v: tuple(map(int, v.split("."))))
            if version in yanked:
                reason = yanked[version]
                if not isinstance(reason, str) or not reason.isprintable() or len(reason) > 500:
                    raise ValueError("Invalid withdrawal reason.")
                row.update(status="withdrawn", reason=reason)
            elif version in versions:
                remote = get_catalog(name, version)
                if (set(item.direct) <= remote.libraries.keys()
                        and remote.snapshot(item.direct) == spec.snapshot(item.direct)):
                    row["status"] = "matched"
                else:
                    row["status"] = "changed"
        rows.append(row)
    failures = any(row["status"] in ("changed", "withdrawn") for row in rows)
    return {"schema": "rattle-stack-audit/1", "project": project.name, "packages": rows,
            "status": "attention" if failures else "ok"}


def display(report, as_json):
    if as_json:
        print(json.dumps(report))
    elif "paths" in report:
        print(f"{report['module']}@{report['version']} · " + ("direct" if report["direct"] else "indirect"))
        for path in report["paths"]:
            print("  " + " -> ".join(path))
    elif not report["packages"]:
        print("No dependencies in this project.")
    else:
        for row in report["packages"]:
            note = f" · {row['reason']}" if row.get("reason") else ""
            if row.get("latest") and row["latest"] != row["version"]:
                note += f" · latest {row['latest']}"
            print(f"{row['module']}@{row['version']}  {row['status']}{note}")
        print("Compared metadata only. Review unlisted pins separately. No packages were changed.")
    return 1 if report.get("status") == "attention" else 0
