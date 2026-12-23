"""Build a new project from the installed command and run the generated example."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import mkdtemp

import rattle_init
from native import run, verify, locked_build


def exercise(root, name, *libraries):
    options = [arg for key in libraries for arg in ("--with", key)]
    report = json.loads(run(root, "rattle-stack", "setup", name, *options, "--json"))
    project = root / name
    targets = list(libraries) or ["binary"]
    if report["direct"] != sorted(targets) or report["example_libraries"] != sorted(targets):
        raise RuntimeError("The setup example is missing a requested public target")
    run(project, "rattle-stack", "lock", "--check")
    verify(project)
    locked_build(project)
    module = str(Path(os.environ["RATTLE_HOME"]).resolve() / "rattle")
    subprocess.run(["bazel", "--ignore_all_rc_files", "run", "--jobs=3",
                    "--override_module=rattle="+module, report["example_target"]],
                   cwd=project, check=True)
    print(f"Verified and ran {name} with {', '.join(targets)}.", flush=True)


if __name__ == "__main__":
    home = Path(mkdtemp(prefix="rattlestack-setup-"))
    exercise(home, "packets")
    exercise(home, "all_starters", *sorted(rattle_init.LIBRARIES))
