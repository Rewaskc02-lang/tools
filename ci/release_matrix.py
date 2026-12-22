"""A package-specific release tag selects exactly that package and version."""

import json
from pathlib import Path
import sys
import tomllib


PACKAGES = {"contracts": "pypi", "goals": "pypi-goals", "init": "pypi-init"}


def select(tag):
    root = Path(__file__).resolve().parents[1]
    builds = []
    for project, environment in PACKAGES.items():
        meta = tomllib.loads((root / project / "pyproject.toml").read_text())["project"]
        if meta["name"] != f"rattle-{project}":
            raise ValueError(f"Review the publishing configuration for {project}")
        # Historic calendar releases and manual builds cover all three projects.
        if tag.startswith("rattle-") and tag != f"{meta['name']}-v{meta['version']}":
            continue
        builds.append({"package": f"rattle_{project}", "environment": environment})
    if not builds:
        raise ValueError("Tag does not match a Python project and version in this checkout")
    return builds


if __name__ == "__main__":
    print(json.dumps(select(sys.argv[1])))
