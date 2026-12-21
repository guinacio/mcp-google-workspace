"""Agent Skills served by this server (MCP Skills extension, SEP-2640).

Each folder in ``skills/`` is one skill: a ``SKILL.md`` with ``name`` and
``description`` frontmatter, plus the files it refers to. Clients with the
extension (``io.modelcontextprotocol/skills``) find them through ``skills/list``
and load one when a task calls for it; every other client can read the same
files as ``skill://`` resources.

A skill holds what no single tool description can: the order of calls, choices
between tools, and formats Google expects. It must not repeat parameter
documentation, and it must work without being loaded, because many clients
cannot. ``tests/test_skills.py`` checks every tool a skill names against the
published catalog.
"""

from __future__ import annotations

from pathlib import Path

from fastmcp.skills.provider import SkillsDirectoryProvider

SKILLS_DIR = Path(__file__).resolve().parent / "skills"


def build_skills_provider() -> SkillsDirectoryProvider:
    """Serve ``skills/``; an invalid skill folder fails here, at startup."""
    return SkillsDirectoryProvider(SKILLS_DIR)
