"""Verify the wheel metadata and independent command entry points."""
from importlib.metadata import distribution
from pathlib import Path
import tomllib

root = Path(__file__).resolve().parents[1]
for tool in ("contracts", "goals", "init"):
    folder = root / tool
    meta = tomllib.loads((folder / "pyproject.toml").read_text())["project"]
    pkg = distribution("rattle-" + tool)
    assert pkg.version == meta["version"]
    assert pkg.metadata["License-Expression"] == "Apache-2.0"
    assert set(pkg.metadata.get_all("License-File")) == {"LICENSE", "NOTICE"}
    assert not pkg.requires
    for name in ("LICENSE", "NOTICE"):
        assert pkg.read_text(f"licenses/{name}") == (folder / name).read_text()
    assert (folder / "LICENSE").read_bytes() == (root / "LICENSE").read_bytes()
    command, = [e for e in pkg.entry_points if e.group == "console_scripts"]
    assert command.name == "rattle-" + tool and callable(command.load())
    filename = "rattle_" + tool + ".py"
    assert pkg.locate_file(filename).read_bytes() == (folder / filename).read_bytes()
    print(command.name, pkg.version, "verified")
