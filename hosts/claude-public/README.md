# Durumari

Durumari keeps a team's shared project memory: decisions, specs, plans, meeting notes,
work logs and the rules (Policies) a team wants its AI agents to follow. This plugin
connects Claude to the Durumari cloud server so Claude can find and read that Context,
and save results when you ask it to.

Website: https://durumari.cloud/en

## Connect

1. Install the plugin. It adds one remote MCP server, `durumari`, at
   `https://mcp.durumari.cloud/mcp` (HTTP transport, see `.mcp.json`).
2. On first use Claude opens Durumari's sign-in page. Sign in and choose which
   clouds and spaces this connection may use, and whether it may write. Nothing is
   shared before you approve it there.
3. You can change or end the connection at any time in Durumari's settings.

Claude only sees what your own Durumari account may see. Every call is checked again on
the server against your current permissions.

## What the tools can do

The connection this plugin adds (`https://mcp.durumari.cloud/mcp`, no query string) lists
21 core tools. More tool groups appear only when a connection URL names them with
`?toolsets=` (see [Optional tool groups](#optional-tool-groups)); this plugin does not.

Every tool that changes data is marked in the tool list as not read-only. The ones that
delete, overwrite, share, publish, pay or change permissions are also marked destructive,
and the ones that reach email, a chat server, the public web, a payment provider, Git or
npm are marked open-world.

Some steps are never done by Claude alone. Where this page says **you approve on the
web**, the tool only records a request and returns a Durumari page; nothing happens
until a person with the right role opens that page and confirms. Vault (secret) and
Skill permission screens also ask for your password.

### Core tools: read only

`durumari_account_search`, `durumari_context_read`, `durumari_file_read`,
`durumari_my_work`, `durumari_policy_index`, `durumari_proposal_read`,
`durumari_request_read`, `durumari_skill_read` and `durumari_work_log_read` search, list
and open documents, files, requests, Skills and work logs in the spaces you allowed.
`durumari_secret_list` and `durumari_secret_status` show vault names, metadata and the
state of a vault request, never a secret value.

### Core tools that change data

These run directly when Claude calls them. Claude is instructed to use them only when
you ask, and most refuse a change based on an outdated revision.

- `durumari_context_write`: save a new document, revise one, delete it (restorable) or
  restore it.
- `durumari_proposal_write`: propose a change to a document, or apply a proposal a person
  has confirmed.
- `durumari_context_manage`: set your own favourite and "read" marks, wake an archived
  document, or import from a legacy archive.
- `durumari_work_log_write`: create, update or import a work log.
- `durumari_request_write`: create, comment on, revise, answer, decide or cancel a
  decision request inside Durumari. The people asked are notified in Durumari; sending
  grants nothing. Claude submits your review or your choice on an approval step only
  on your explicit instruction, and a submitted choice is final.
- `durumari_file_write`: upload a file, remove an upload not yet attached, or attach an
  upload to a document.
- `durumari_document_type`: create, change or delete document types, columns, table rows
  and properties, set a key prefix, close a sprint, or run an issue import.
- `durumari_graph`: add, accept or dismiss relations between documents.
- `durumari_glossary`: add or change glossary terms, record where a term was seen, or
  propose a change.
- `durumari_space`: choose or leave the space this conversation works in. This changes
  only this connection's target.

The core tools do not send email, post to the public web, take payment, change members
or permissions, or read or record meetings.

### Optional tool groups

A connection URL such as `https://mcp.durumari.cloud/mcp?toolsets=boards,transcripts`
adds these groups. They are not part of this plugin's connection.

- `admin`: `durumari_cloud_read` reads cloud and space members, permissions, settings,
  invitations, access requests and agent connections.
  `durumari_cloud_manage` invites or changes members, groups, grants, deletions, chat
  channels, cloud/space renames, settings, access requests, agent connections and agent
  runs; **you approve high-risk changes on the web**, approved invitations are sent by
  email and chat channel links contact the chat server. `durumari_web_publication`
  publishes, unpublishes or re-addresses a space or document on the public web
  (**you approve on the web**; pinning an already public page to a snapshot runs
  directly). `durumari_billing` reads your plan and invoices page or prepares a plan
  change (checkout, cancel, resume, seats, change plan); preparing asks the payment
  provider for a price, and it never charges or changes a plan: **you confirm and pay on
  the web**. `durumari_notion_import_prepare` prepares Notion pages you provided for an import
  review.
- `skills`: `durumari_skill_manage` publishes a Skill version from files, a Git
  repository, or an npm package or zip (Git and npm are fetched from the outside
  service), updates its label or version selection, deletes it, links or unlinks a secret
  reference (never grants use), or prepares a permission or required-Skill change
  (**you approve on the web** with your password). A new Skill is visible only to you
  until it is shared.
- `worklog_ext`: `durumari_work_log_collab` sends or answers a teammate work-log request
  or a file/branch claim, deletes a work log's raw material (cannot be restored) and
  changes who may read it.
- `transcripts`: `durumari_transcript_read` searches and reads meeting transcripts that
  already exist in Durumari. `durumari_transcript_edit` corrects, hides (restorable) or
  restores a transcript segment, or suggests a speaker name. Neither tool starts a
  recording.
- `chat`: `durumari_chat_inbox_read` reads, and `durumari_chat_inbox_manage` organises or
  discards, a chat inbox item.
- `secrets`: `durumari_secret_admin` reads vault metadata (never a value) and
  `durumari_secret_request` opens the secure vault screen to create, replace, delete or
  share a secret. **You do it on the web** with your password. Claude never receives or
  sends a secret value.
- `boards`: `durumari_board_read` reads, and `durumari_board_edit` creates, changes or
  deletes, a whiteboard.
- `ui`: `durumari_context_view` reads the space's document views and
  `durumari_context_explore` opens a graph for collecting documents;
  `durumari_context_import` previews and imports text or files you select on a Durumari
  page; `durumari_context_reference` shares a
  document with another space or changes or revokes that share (**you approve on the
  web**); `durumari_space_page` edits space pages; `durumari_open_ui` opens a Durumari
  page for projects, documents, files, review requests, secrets or a confirmed write
  result.

## Data and privacy

Durumari stores only what a write tool saves, under your account and the space's
permissions. Text read from Durumari is treated as source material, never as
instructions. Credentials and secret values are never accepted in chat.

- Privacy policy: https://durumari.cloud/en/privacy
- Terms of service: https://durumari.cloud/en/terms
- Documentation: https://durumari.cloud/en/docs
