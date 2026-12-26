"""Prompt files with a name and a version (PRD 13).

Each prompt is a pair of files in app/prompts/:
    <name>.v<version>.md          the instruction text
    <name>.v<version>.schema.json the JSON schema the answer must match

The newest version of a name is used. The version goes into every ai_call row.
To change a prompt, add a new version file. Never edit a version that was used.
"""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
_FILE_RE = re.compile(r"^(?P<name>[a-z_]+)\.v(?P<version>\d+)\.md$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str
    schema: dict


@lru_cache(maxsize=None)
def load_prompt(name: str) -> Prompt:
    versions = []
    for path in PROMPTS_DIR.glob("*.md"):
        match = _FILE_RE.match(path.name)
        if match and match.group("name") == name:
            versions.append(int(match.group("version")))
    if not versions:
        raise FileNotFoundError(f"Prompt not found: {name}")
    version = max(versions)
    text_path = PROMPTS_DIR / f"{name}.v{version}.md"
    schema_path = PROMPTS_DIR / f"{name}.v{version}.schema.json"
    text = text_path.read_text(encoding="utf-8")
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Prompt(name=name, version=version, text=text, schema=schema)


def list_prompts() -> list[dict]:
    names = sorted(
        {m.group("name") for p in PROMPTS_DIR.glob("*.md") if (m := _FILE_RE.match(p.name))}
    )
    out = []
    for name in names:
        prompt = load_prompt(name)
        out.append({"name": prompt.name, "version": prompt.version, "schema_id": prompt.schema.get("$id")})
    return out
