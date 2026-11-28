"""Edit single values in config.yaml without disturbing its comments or layout.

PyYAML would drop every comment on a round-trip, so this edits the one line instead, then
re-parses the file and restores the original if anything went wrong.
"""

import json
import re
from pathlib import Path

import yaml

from .config import ROOT


def _render(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)  # double-quoted: valid YAML, safe for "ornith:35b"


def set_value(section: str, key: str, value, path: Path | None = None) -> None:
    """Set `section.key` (a top-level section, 2-space-indented key) to `value`."""
    path = path or ROOT / "config.yaml"
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    rendered = _render(value)

    sec = next((i for i, line in enumerate(lines) if re.match(rf"^{re.escape(section)}:\s*(#.*)?$", line)), None)
    if sec is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines += ["\n", f"{section}:\n", f"  {key}: {rendered}\n"]
    else:
        end = next((i for i in range(sec + 1, len(lines)) if re.match(r"^[^\s#]", lines[i])), len(lines))
        key_re = re.compile(rf"^  {re.escape(key)}:(\s*)(.*?)(\s+#.*)?$")
        for i in range(sec + 1, end):
            m = key_re.match(lines[i].rstrip("\n"))
            if m:
                lines[i] = f"  {key}:{m.group(1) or ' '}{rendered}{m.group(3) or ''}\n"
                break
        else:
            insert_at = end
            while insert_at > sec + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines.insert(insert_at, f"  {key}: {rendered}\n")

    path.write_text("".join(lines), encoding="utf-8")
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if parsed.get(section, {}).get(key) != value:
            raise ValueError(f"{section}.{key} reads back as {parsed.get(section, {}).get(key)!r}")
    except Exception:
        path.write_text(original, encoding="utf-8")  # never leave a broken config behind
        raise
