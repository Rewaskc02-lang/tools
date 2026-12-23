"""Verify the wheel metadata and independent command entry points."""
from importlib.metadata import distribution
from pathlib import Path
import subprocess
import tomllib

root = Path(__file__).resolve().parents[1]
for tool in ("contracts", "goals", "init"):
    folder = root / tool
    meta = tomllib.loads((folder / "pyproject.toml").read_text())["project"]
    pkg = distribution("rattle-" + tool)
    assert pkg.version == meta["version"]
    assert pkg.metadata["License-Expression"] == "Apache-2.0"
    assert set(pkg.metadata.get_all("License-File")) == {"LICENSE", "NOTICE"}
    if tool == "init":
        assert pkg.metadata.get_all("Provides-Extra") == ["preview"]
        assert [r.replace(" ", "").replace("'", '"') for r in (pkg.requires or [])] == [
            'rattle-contracts==0.3.0;extra=="preview"']
    else:
        assert not pkg.requires
    for name in ("LICENSE", "NOTICE"):
        assert pkg.read_text(f"licenses/{name}") == (folder / name).read_text()
    assert (folder / "LICENSE").read_bytes() == (root / "LICENSE").read_bytes()
    commands = {e.name: e for e in pkg.entry_points if e.group == "console_scripts"}
    expected = {"rattle-" + tool}
    if tool == "init":
        expected.update(("rattle-add", "rattle-check", "rattle-pack", "rattle-lock", "rattle-stack"))
        for helper in ("rattle_catalog.py", "rattle_vendor.py", "rattle_publish.py", "rattle_inspect.py",
                       "rattle_doctor.py", "rattle_preview.py", "rattle_machine.py",
                       "rattle_explore.py", "rattle_agent.py", "rattle_upgrade.py", "rattle_setup.py"):
            assert pkg.locate_file(helper).read_bytes() == (folder / helper).read_bytes()
    assert commands.keys() == expected
    for name, command in commands.items():
        assert callable(command.load()) and command.value == meta["scripts"][name]
        if tool == "init":
            assert subprocess.check_output([name, "--version"], text=True).strip() == f"{name} {pkg.version}"
        filename = command.module + ".py"
        assert pkg.locate_file(filename).read_bytes() == (folder / filename).read_bytes()
        print(name, pkg.version, "verified")
