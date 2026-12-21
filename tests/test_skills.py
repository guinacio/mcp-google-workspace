"""Agent Skills served by the server (MCP Skills extension, SEP-2640)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import anyio
import pytest
from fastmcp import Client
from fastmcp.skills.client import SkillsClientExtension

import mcp_google_workspace.server as server_module
from mcp_google_workspace.skills_provider import SKILLS_DIR

SKILL_NAMES = {"workspace-setup", "email", "scheduling", "drive-files", "edit-documents"}
SKILL_FILES = sorted(path for path in SKILLS_DIR.rglob("*") if path.is_file())
CATALOG = Path(__file__).parent / "contracts" / "catalog_all_optional.json"


def _ids(path: Path) -> str:
    return path.relative_to(SKILLS_DIR).as_posix()


def _catalog_tools() -> dict[str, set[str]]:
    """Every published tool of the complete tier, with its parameter names."""
    tools = json.loads(CATALOG.read_text(encoding="utf-8"))["tools"]
    return {
        tool["name"]: set((tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties", {}))
        for tool in tools
    }


def test_client_lists_the_skills_and_reads_files_that_match_their_digests() -> None:
    async def scenario() -> None:
        async with Client(server_module.workspace_mcp, extensions=[SkillsClientExtension()]) as client:
            capabilities = client.server_capabilities
            assert capabilities is not None
            assert "io.modelcontextprotocol/skills" in (capabilities.extensions or {})
            skills = await client.list_skills()
            assert {skill.frontmatter.name for skill in skills} == SKILL_NAMES
            served = 0
            for skill in skills:
                for entry in skill.resources:
                    content = (await client.read_resource(entry.uri))[0]
                    data = content.text.encode("utf-8")
                    assert entry.size == len(data)
                    assert entry.digest == "sha256:" + hashlib.sha256(data).hexdigest()
                    served += 1
            assert served == len(SKILL_FILES)

    anyio.run(scenario)


def test_client_without_the_extension_reads_a_skill_as_a_resource() -> None:
    async def scenario() -> str:
        async with Client(server_module.workspace_mcp) as client:
            listed = {str(resource.uri) for resource in await client.list_resources()}
            assert "skill://email/SKILL.md" in listed
            return (await client.read_resource("skill://email/SKILL.md"))[0].text

    assert anyio.run(scenario).startswith("---\nname: email\n")


@pytest.mark.parametrize("path", SKILL_FILES, ids=_ids)
def test_skills_name_only_published_tools(path: Path) -> None:
    """A renamed or removed tool must not survive in a skill."""
    tools = _catalog_tools()
    prefixes = {name.split("_")[0] for name in tools} - {"get", "search", "resolve", "prepare", "commit"}
    unscoped = {name for name in tools if name.split("_")[0] not in prefixes}
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", path.read_text(encoding="utf-8")))
    parameters = set().union(*tools.values())
    unknown = {
        name
        for name in named - set(tools) - parameters
        if name.split("_")[0] in prefixes or name in unscoped
    }
    assert unknown == set()


@pytest.mark.parametrize("path", SKILL_FILES, ids=_ids)
def test_skill_links_and_json_examples_are_valid(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    skill_root = SKILLS_DIR / path.relative_to(SKILLS_DIR).parts[0]
    for reference in re.findall(r"`(references/[^`]+)`", text):
        assert (skill_root / reference).is_file(), reference
    for block in re.findall(r"```json\n(.*?)```", text, flags=re.DOTALL):
        requests = json.loads(block)
        assert isinstance(requests, list) and all(len(request) == 1 for request in requests)


def test_every_supporting_file_is_referenced_by_its_skill() -> None:
    for path in SKILL_FILES:
        relative = path.relative_to(SKILLS_DIR)
        if relative.name != "SKILL.md":
            skill = (SKILLS_DIR / relative.parts[0] / "SKILL.md").read_text(encoding="utf-8")
            assert "/".join(relative.parts[1:]) in skill
