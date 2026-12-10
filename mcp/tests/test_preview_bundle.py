"""A bundle installs only against the service origin it was packaged for."""

import json
from argparse import Namespace

import pytest
from test_release_manifest import BUNDLE, archive, core_files, serve, with_manifest

from durumari_mcp import releases

LIVE, PREVIEW = "https://durumari.kr", "https://preview.durumari.kr"


def bundle_for(origin: str, version: str = "0.4.6") -> bytes:
    files = core_files(version)
    item = json.loads(files[BUNDLE])
    item["service"] = {"schema_version": 1, "gateway_origin": origin}
    files[BUNDLE] = json.dumps(item).encode()
    return archive(with_manifest(files))


@pytest.mark.parametrize(
    "server,packaged,accepted",
    [
        (PREVIEW, PREVIEW, True),
        (LIVE, LIVE, True),
        (PREVIEW, LIVE, False),
        (LIVE, PREVIEW, False),
    ],
)
def test_installer_never_crosses_environments(monkeypatch, tmp_path, server, packaged, accepted):
    serve(releases, monkeypatch, tmp_path, bundle_for(packaged), "0.4.6")
    args = Namespace(server=server, client="codex", check=False)
    if accepted:
        assert releases.execute_release(args)["installed"] == "0.4.6"
        state = json.loads((tmp_path / "releases/installation.json").read_text())
        assert state["version"] == "0.4.6"
        # Later updates without --server keep using the installed environment.
        assert releases.execute_release(Namespace(server=None, check=False))["installed"]
    else:
        with pytest.raises(releases.ReleaseError, match="release_service_origin_mismatch"):
            releases.execute_release(args)


@pytest.mark.parametrize(
    "former,canonical",
    [(LIVE, "https://app.durumari.cloud"), (PREVIEW, "https://preview.durumari.cloud")],
)
def test_an_installation_from_the_former_host_updates_to_the_canonical_bundle(
    monkeypatch, tmp_path, former, canonical
):
    """#346: bundles name durumari.cloud now; an installation made from durumari.kr updates to
    them and keeps its stored origin (its profiles and OS credentials stay where they are)."""
    serve(releases, monkeypatch, tmp_path, bundle_for(former), "0.4.6")
    assert releases.execute_release(Namespace(server=former, client="codex", check=False))
    serve(releases, monkeypatch, tmp_path, bundle_for(canonical, "0.4.7"), "0.4.7")
    assert releases.execute_release(Namespace(server=None, check=False))["installed"] == "0.4.7"
    state = json.loads((tmp_path / "releases/installation.json").read_text(encoding="utf-8"))
    assert (state["origin"], state["version"]) == (former, "0.4.7")
    # The other environment's canonical bundle is still refused.
    other = "https://app.durumari.cloud" if former == PREVIEW else "https://preview.durumari.cloud"
    serve(releases, monkeypatch, tmp_path, bundle_for(other, "0.4.8"), "0.4.8")
    with pytest.raises(releases.ReleaseError, match="release_service_origin_mismatch"):
        releases.execute_release(Namespace(server=None, check=False))


@pytest.mark.parametrize(
    "origin,mcp",
    [
        ("https://app.durumari.cloud", "https://mcp.durumari.cloud/mcp"),
        ("https://durumari.kr", "https://mcp.durumari.cloud/mcp"),
        ("https://preview.durumari.cloud", "https://mcp-preview.durumari.cloud/mcp"),
        ("https://preview.durumari.kr", "https://mcp-preview.durumari.cloud/mcp"),
        ("https://durumari.example", "https://durumari.example/mcp"),
    ],
)
def test_packaged_remote_mcp_names_the_services_chat_mcp_host(origin, mcp):
    """#346: the remote MCP url is the host the server's OAuth metadata names as resource."""
    files = core_files("0.4.6")
    files["plugins/durumari-agent/mcp-claude.json"] = json.dumps(
        {"mcpServers": {"durumari": {"type": "http", "url": "https://mcp.durumari.cloud/mcp"}}}
    ).encode()
    packaged = releases.service_catalog(files, origin)
    config = json.loads(packaged["plugins/durumari-agent/mcp-claude.json"])
    assert config["mcpServers"]["durumari"]["url"] == mcp
    assert json.loads(packaged[BUNDLE])["service"]["gateway_origin"] == origin
