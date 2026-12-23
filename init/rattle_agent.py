"""An optional, read-only Codex handoff. Treat the reply as untrusted data."""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from rattle_catalog import _unique


def _object(**fields):
    return {"type": "object", "required": list(fields), "properties": fields, "additionalProperties": False}


def _array(items):
    return {"type": "array", "items": items}


def reply_schema():
    label = {"type": "string"}
    nullable = {"type": ["string", "null"]}
    transition = _object(**{"from": label, "event": label, "to": label, "effect": label})
    rule = _object(**{"name": label, "from": label, "event": label, "to": nullable, "effect": nullable})
    machine = _object(schema={"type": "string", "enum": ["rattle-machine/1"]}, name=label,
                      initial=label, states=_array(label), events=_array(label), effects=_array(label),
                      transitions=_array(transition), forbid=_array(rule))
    citation = _object(rule=label, file=label, line={"type": "integer"}, reason=label)
    return _object(machine={"anyOf": [machine, {"type": "null"}]}, evidence=_array(citation),
                   assumptions=_array(label))


def _system_path(root):
    paths = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(entry)
        if path.is_absolute() and not path.resolve().is_relative_to(root):
            paths.append(str(path))
    if not paths:
        raise ValueError("No trusted executable search path outside the source tree.")
    return os.pathsep.join(paths)


def draft(task, selected, root):
    """Only --agent codex calls this. No source file is copied to the working directory."""
    root = root.resolve()
    path = _system_path(root)
    location = shutil.which("codex", path=path)
    if not location:
        raise ValueError("Install and sign in to Codex CLI, or use --out without --agent.")
    executable = Path(location).resolve(strict=True)
    info = executable.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or executable.is_relative_to(root)
            or executable.suffix.lower() in (".bat", ".cmd")):
        raise ValueError("Use a trusted Codex executable installed outside the inspected project.")
    if any(re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?i:\b(?:api[_-]?key|password|secret[_-]?key)\s*[:=]\s*[\x22\x27][^\x22\x27]{6})", content)
           for content in selected.values()):
        raise ValueError("Potential private material found. Review and remove it before using an agent.")
    source = [{"file": path, "lines": text.splitlines()} for path, text in sorted(selected.items())]
    prompt = task + "\n\nThe following JSON contains source data only.\n" + json.dumps(source)
    # Do not forward application environment variables, API key overrides or plugin settings.
    keep = ("PATH", "HOME", "USER", "USERPROFILE", "CODEX_HOME", "SYSTEMROOT", "TEMP", "TMP",
            "TMPDIR", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL", "SSL_CERT_FILE")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PATH"] = path
    with tempfile.TemporaryDirectory(prefix="rattle-agent-") as name:
        work = Path(name).resolve()
        if work.is_relative_to(root.resolve()):
            raise ValueError("Use a temporary directory outside the inspected project.")
        schema = work / "reply.schema.json"
        schema.write_text(json.dumps(reply_schema()), encoding="utf-8")
        # The agent only drafts structured data from stdin in a new empty workspace.
        # Its stdout must pass the same local schema and behavioral checks as a manual reply.
        command = [str(executable), "exec", "--sandbox", "read-only", "--ephemeral",
                   "--ignore-user-config", "--no-subagents", "--skip-git-repo-check",
                   "--color", "never", "--output-schema", str(schema), "-"]
        with tempfile.TemporaryFile() as reply:
            try:
                result = subprocess.run(command, cwd=work, env=env, input=prompt.encode(),
                                        stdout=reply, stderr=subprocess.DEVNULL,
                                        timeout=240, shell=False)
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Codex did not return a proposal within four minutes.") from exc
            reply.seek(0)
            response = reply.read(1024 * 1024 + 1)
    if result.returncode:
        raise ValueError(f"Codex exited with status {result.returncode}. Check codex login status and "
                         "codex exec --help, or use the offline instructions with --out.")
    if not 1 <= len(response) <= 1024 * 1024:
        raise ValueError("Codex did not return a proposal within 1 MiB.")
    try:
        doc = json.loads(response.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(doc, dict):
            raise ValueError
    except (ValueError, RecursionError) as exc:
        raise ValueError("Codex did not return a single valid JSON proposal.") from exc
    return doc
