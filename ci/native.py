"""Build a fresh project and require the intended diagnostic on a second copy."""
from pathlib import Path
from tempfile import mkdtemp
import os
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "goals"))
from rattle_goals import parse

parent = Path(mkdtemp(prefix="rattlestack-toolchain-"))
module = Path(os.environ["RATTLE_HOME"]) / "rattle"
if not (module / "MODULE.bazel").is_file():
    sys.exit("RATTLE_HOME must contain the built Rattle module")

for name in ("demo", "broken"):
    subprocess.run([sys.executable, str(root / "init/rattle_init.py"), name, "--vscode"],
                   cwd=parent, check=True)
    folder = parent / name
    if name == "broken":
        path = folder / "src/lib.rt"
        source = path.read_text()
        if source.count("\n    value\n") != 1:
            sys.exit("Expected a single identity function body in the template")
        path.write_text(source.replace("\n    value\n", "\n    0\n"))
    result = subprocess.run(
        ["bazel", "--ignore_all_rc_files", "build", "--jobs=3",
         f"--override_module=rattle={module}", "--color=no", "--noshow_progress",
         f"//:{name}"], cwd=folder, text=True, errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    goals = [(item.function, item.name) for item in parse(result.stdout.splitlines())]
    valid = ((result.returncode == 0 and not goals) if name == "demo" else
             (result.returncode != 0 and goals == [("identity", "returns-clause-preserved")]))
    if not valid:
        print(result.stdout)
        sys.exit(f"Unexpected build result for {name} with goals {goals}")
    print(f"Checked {name} with goals {goals}", flush=True)
