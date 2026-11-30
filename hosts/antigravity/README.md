# Durumari

Shared Cloud Context for engineering teams and AI agents over standard MCP.

Durumari connects Antigravity to your authorized Durumari spaces at
[app.durumari.cloud](https://app.durumari.cloud) so you can search, read, and save
project decisions, requirements, policies, and work records across sessions.

## Prerequisites

- A Durumari account at [app.durumari.cloud](https://app.durumari.cloud)
- Access to at least one Durumari space (personal or team cloud)

## Authentication

This plugin connects to the remote Streamable HTTP MCP server at
`https://mcp.durumari.cloud/mcp`.

- **No local setup or API key required**: Authentication uses OAuth 2.0 with PKCE
  (supporting CIMD and Dynamic Client Registration).
- When the MCP server connects, complete sign-in and space permission approval in your
  browser. Credentials stay managed by OAuth and are never stored in workspace files.

## Included Components

### MCP Server (`durumari`)

- **Endpoint**: `https://mcp.durumari.cloud/mcp`
- **Capabilities**:
  - Search and read current project Context, sections, outlines, and Policies
  - Discover authorized spaces and cross-project work items
  - Save explicitly approved decisions, notes, and revisions with idempotency receipts
  - Create, read, and update structured Agent work logs
  - Read project review requests and shared Skills

### Skills

- `durumari-context`: Workflow rules for verifying connection status, reading current
  Context and Policies before acting, and saving approved results safely.
- `durumari-work-logs`: Structured checkpointing and task handoff over Durumari
  work-log tools.

## Example Workflows

- *"Check my Durumari connection status and available spaces"*
- *"Find the latest project decisions in Durumari"*
- *"Save this summary as a Context note in Durumari"*

## Links & Support

- **Web App**: https://app.durumari.cloud
- **Support**: https://app.durumari.cloud/support
- **Privacy Policy**: https://app.durumari.cloud/privacy
- **Terms of Service**: https://app.durumari.cloud/terms

## License

Code and documentation in this plugin are licensed under the Apache License 2.0.
The name "Durumari" (두루마리) and the Durumari logo are trademarks of the Durumari
project and are not licensed under the Apache License.
