"""Standalone Antigravity Marketplace plugin validation and skill sync checks."""

import json
import re
import xml.etree.ElementTree as ET

from agent_layout import ANTIGRAVITY, PLUGIN, SKILLS

EXPECTED_SKILLS = {"durumari-context", "durumari-work-logs"}


def test_antigravity_manifest_matches_official_schema():
    manifest = json.loads((ANTIGRAVITY / "plugin.json").read_text(encoding="utf-8"))
    portable = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["$schema"] == "https://antigravity.google/schemas/v1/plugin.json"
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", manifest["name"])
    assert manifest["name"] == "durumari"
    assert manifest["version"] == portable["version"]
    assert manifest["displayName"] == "Durumari"
    assert 1 <= len(manifest["description"]) <= 200
    assert manifest["logo"] == "assets/logo.svg"
    assert (ANTIGRAVITY / manifest["logo"]).is_file()
    prompts = manifest["suggestedPrompts"]
    assert isinstance(prompts, list) and 1 <= len(prompts) <= 3
    assert all(isinstance(p, str) and p.strip() for p in prompts)
    author = manifest["author"]
    assert isinstance(author, dict) and author["name"] == "Durumari"
    assert author["url"].startswith("https://")
    assert manifest["homepage"].startswith("https://")
    assert manifest["repository"].startswith("https://")
    assert manifest["license"] == "Apache-2.0"
    assert all(isinstance(k, str) and k == k.lower() for k in manifest["keywords"])


def test_antigravity_mcp_config_uses_remote_streamable_http():
    config = json.loads((ANTIGRAVITY / "mcp_config.json").read_text(encoding="utf-8"))
    assert set(config) == {"mcpServers"}
    assert config["mcpServers"] == {
        "durumari": {"serverUrl": "https://mcp.durumari.cloud/mcp"}
    }


def test_antigravity_logo_is_square_transparent_svg():
    logo_path = ANTIGRAVITY / "assets/logo.svg"
    text = logo_path.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    assert root.tag.endswith("svg")
    assert root.attrib["width"] == "512"
    assert root.attrib["height"] == "512"
    assert root.attrib["viewBox"] == "0 0 512 512"
    assert 'fill="#ffffff"' not in text.lower()


def test_antigravity_readme_and_skills_are_complete_and_in_sync():
    readme = (ANTIGRAVITY / "README.md").read_text(encoding="utf-8")
    assert "https://mcp.durumari.cloud/mcp" in readme
    assert "https://app.durumari.cloud/privacy" in readme
    assert "https://app.durumari.cloud/terms" in readme

    found = {path.parent.name for path in (ANTIGRAVITY / "skills").glob("*/SKILL.md")}
    assert found == EXPECTED_SKILLS
    for name in EXPECTED_SKILLS:
        text = (ANTIGRAVITY / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        front = text.split("---", 2)[1]
        assert re.search(rf"^name: {name}$", front, re.MULTILINE)
        assert re.search(r"^description: \S", front, re.MULTILINE)
        assert "durumari_plugin.py" not in text
        assert "durumari-mcp " not in text

    source, copy = SKILLS / "durumari-work-logs", ANTIGRAVITY / "skills/durumari-work-logs"
    names = {path.relative_to(source) for path in source.rglob("*.md")}
    assert names == {path.relative_to(copy) for path in copy.rglob("*.md")}
    for name in names:
        assert (copy / name).read_text(encoding="utf-8") == (source / name).read_text(
            encoding="utf-8"
        ), name
