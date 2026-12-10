"""Requests to the Durumari origin name this client (Cloudflare refuses urllib's default)."""

from types import SimpleNamespace

from durumari_mcp.gateway import Gateway
from durumari_mcp.project_gateway import ProjectTransport
from durumari_mcp.version_info import runtime_version, user_agent


def test_user_agent_names_the_package_and_version():
    assert user_agent() == "durumari-mcp/" + runtime_version()
    assert not user_agent().startswith("Python-urllib")


def test_gateway_openers_send_the_client_user_agent():
    expected = [("User-Agent", user_agent())]
    assert ProjectTransport("https://preview.durumari.cloud").opener.addheaders == expected
    assert Gateway(SimpleNamespace()).opener.addheaders == expected
