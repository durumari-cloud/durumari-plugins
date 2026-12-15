# Durumari for Claude

Connect Claude to your Durumari workspace to find decisions, specs, documents,
files, work logs, and team policies you can already access. For example, ask Claude
to find a project decision and its source, then save a handoff note in the same
space when you ask it to.

Website: https://durumari.cloud/en

## Connect

- **Claude:** Add the remote MCP connector at `https://mcp.durumari.cloud/mcp`.
- **Claude Code:** This plugin bundle configures the same remote HTTP server
  (`.mcp.json`) and includes the Durumari Context skill.
- Sign in to Durumari and authorize the spaces and access you want to use. You can
  end the connection in Durumari settings. Selecting a space within a conversation
  does not grant access. Durumari checks your current permissions on each call.

## What Claude can read

Claude can search and read authorized documents and their history, archives,
document types, files, glossary entries, relationships, work logs, requests,
proposals, skills and policies. Vault lookups are limited to permitted metadata and
operation status, not secret values.

## Actions that change something

| Tool | What changes |
| --- | --- |
| `durumari_context_save` | Saves a document in a Durumari space. |
| `durumari_context_revise` | Edits document content, properties, lifecycle status or links, and can create a revision. |
| `durumari_context_mark` | Sets or removes your bookmark or marks a revision checked. These personal marks can be updated with read access. |
| `durumari_context_unarchive` | Brings a stored document back to active storage or imports an approved legacy document. |
| `durumari_context_version` | Reads revision history, moves a document to recoverable trash, or restores a prior version. Making a restored version current needs an explicit decision. |
| `durumari_file_upload` | Sends a user-authorized file to Durumari Files or attaches it to a document. The remote connector receives the file contents you provide, not local file paths. |
| `durumari_document_type_submit` | Creates, edits, enables or removes document types and columns; changes row properties and key prefixes. Can close a sprint and move unfinished work, or upload and import a user-provided Jira export file into Durumari after preview and approval. It does not send updates to Jira. |
| `durumari_glossary_submit` | Records small glossary observations or terms, edits drafts, or proposes changes for human review. Evidence you supply can be saved with the entry; it does not capture meetings or fetch your chat history. |
| `durumari_graph_submit` | Adds, changes or removes a relationship between records; can accept or dismiss suggested links. |
| `durumari_proposal_create` | Creates an internal decision card for proposed edits. This can notify the people asked to review or approve; it does not apply the edits. |
| `durumari_proposal_apply` | Applies a proposal that a human already approved, subject to current permissions. |
| `durumari_request_create` | Sends a decision request inside Durumari. People on the approval line and cc can receive notifications. It does not grant access. |
| `durumari_request_note` | Adds a review note visible to participants in the request. It is not a decision. |
| `durumari_request_decide`, `durumari_request_respond` | Records your choice on the assigned step on your explicit instruction. Web-only steps must be completed in Durumari. |
| `durumari_work_log_create`, `durumari_work_log_update` | Creates or updates a shared work record, including progress, state, and handoff information. |
| `durumari_conversation_start`, `durumari_project_select`, `durumari_project_disconnect` | Starts a conversation's workspace selection, changes the selected space, or clears that selection. It does not change anyone's permissions or remove space data. |

## What this connector does not do

This Claude connector does not record meetings, access a microphone or camera,
monitor participants, or offer meeting-transcript tools. It does not expose payment
actions, public publishing, direct email or chat sending, or tools that directly
change memberships or access permissions. Decision workflows can notify people
inside Durumari. File uploads and approved imports send the data you choose to
Durumari. This scope applies to the remote Claude connector above, not to other
Durumari products or integrations.

## Data and privacy

Never include credentials or secret values in a document, work log, or file that you
ask Claude to save. The workspace access you authorize determines which records can
be read and changed.

- Privacy policy: https://durumari.cloud/en/privacy
- Terms of service: https://durumari.cloud/en/terms
- Documentation: https://durumari.cloud/en/docs
