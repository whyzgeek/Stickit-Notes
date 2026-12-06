"""OpenCode support: the skills stay in step with the Claude Code ones, and the plugin injects."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import LessonFactory
from stickit import cli
from stickit.store import Store

ROOT = Path(__file__).resolve().parents[1]
OPENCODE = ROOT / "opencode"
PLUGIN = OPENCODE / "plugins" / "stickit-notes.js"
SKILLS = ["harvest", "stickit"]


def _subcommands() -> set[str]:
    parser = cli.build_parser()
    for action in parser._subparsers._group_actions if parser._subparsers else []:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("the CLI has no subcommands")


def _commands(text: str) -> set[str]:
    """CLI subcommands a skill uses, e.g. {"new", "list", ...}."""
    words = set(re.findall(r"\bstickit\"? ([a-z][a-z-]+)", text))
    return words & _subcommands()


@pytest.mark.parametrize("skill", SKILLS)
def test_opencode_skill_frontmatter(skill: str) -> None:
    text = (OPENCODE / "skills" / skill / "SKILL.md").read_text()
    assert text.startswith(f"---\nname: {skill}\ndescription: ")
    for claude_only in ("CLAUDE_PLUGIN_ROOT", "$ARGUMENTS", "AskUserQuestion", "allowed-tools"):
        assert claude_only not in text, f"{claude_only} in the OpenCode {skill} skill"


@pytest.mark.parametrize("skill", SKILLS)
def test_opencode_skill_uses_same_commands(skill: str) -> None:
    claude = _commands((ROOT / "skills" / skill / "SKILL.md").read_text())
    opencode = _commands((OPENCODE / "skills" / skill / "SKILL.md").read_text())
    assert claude, "no commands found; the pattern is out of date"
    assert claude <= opencode, f"missing in the OpenCode skill: {sorted(claude - opencode)}"


NODE = shutil.which("node")

DRIVER = """
const plugin = (await import(process.argv[2])).default;
let hook = null;
const ctx = {
  location: { directory: process.argv[3] },
  session: {
    hook: async (name, fn) => {
      if (name === "context") hook = fn;
      return { dispose() {} };
    },
  },
};
const stop = await plugin.setup(ctx);
const event = { system: [] };
if (hook) hook(event);
console.log(JSON.stringify({ id: plugin.id, hooked: !!hook, system: event.system }));
stop();
process.exit(0);
"""


def _run_plugin(tmp_path: Path, env_changes: dict[str, str]) -> dict[str, object]:
    assert NODE
    driver = tmp_path / "driver.mjs"
    driver.write_text(DRIVER)
    env = {**os.environ, **env_changes}
    proc = subprocess.run(
        [NODE, str(driver), PLUGIN.as_uri(), str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    result: dict[str, object] = json.loads(proc.stdout.strip().splitlines()[-1])
    return result


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_plugin_injects_triggers(tmp_path: Path, store: Store, make_lesson: LessonFactory) -> None:
    store.save(make_lesson(id="check-the-thing", trigger="Am I about to skip the check?"))
    result = _run_plugin(tmp_path, {"STICKIT_BIN": str(ROOT / "bin" / "stickit")})
    assert result["id"] == "stickit-notes"
    assert result["hooked"] is True
    system = result["system"]
    assert isinstance(system, list) and len(system) == 1
    text = system[0]["text"]
    assert "Am I about to skip the check? → check-the-thing" in text


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_plugin_without_cli_adds_nothing(tmp_path: Path) -> None:
    result = _run_plugin(tmp_path, {"STICKIT_BIN": str(tmp_path / "no-such-stickit")})
    assert result["hooked"] is True
    assert result["system"] == []
