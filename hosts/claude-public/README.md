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
27 core tools, and the two whiteboard tools where Durumari has turned whiteboards on (see
[Whiteboards](#whiteboards)). More tool groups appear only when a connection URL names them with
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
`durumari_policy_index`, `durumari_proposal_read`, `durumari_request_read`,
`durumari_skill_read`, `durumari_chat_inbox_read` and `durumari_work_log_read` search,
list and open documents, files, requests, Skills, chat inbox items and work logs (with
their teammate requests, file/branch claims and raw material) in the spaces you allowed.
`durumari_my_work` lists your open work across spaces, your notifications, requests
waiting for your approval, and one space's recent changes, dashboard or bookmarks.
`durumari_secret_list` and `durumari_secret_status` show vault names, metadata and the
state of a vault request, never a secret value.
`durumari_open_ui` opens a Durumari page: the space chooser, document, file, review
request or secret browsers, a confirmed write result, or the web screens for invitations
you received, members and permissions, cloud or space settings and billing, one
document's sharing and publishing, requests waiting for your approval and your account.
It only returns the page; inviting, changing members or permissions, paying and
publishing happen only when you do them on that page.

### Core tools that change data

These run directly when Claude calls them. Claude is instructed to use them only when
you ask, and most refuse a change based on an outdated revision.

- `durumari_context_write`: save a new document, revise one, delete it (restorable) or
  restore it.
- `durumari_proposal_write`: propose a change to a document, or apply a proposal a person
  has confirmed.
- `durumari_context_manage`: set your own favourite and "read" marks, wake an archived
  document, or import from a legacy archive.
- `durumari_work_log_write`: save where a task stands in one call; create, update or
  import a work log; send or answer a
  teammate work-log request (the teammate is notified in Durumari); claim or release a
  file or branch; delete a work log's raw material (cannot be restored) or change who
  may read it.
- `durumari_chat_inbox_manage`: organise a chat inbox item into a document, or discard
  it. Nothing is posted back to the chat service.
- `durumari_skill_manage`: publish a Skill version from files, a Git repository, or an
  npm package or zip (Git and npm are fetched from the outside service), update its label
  or version selection, delete it, accept or decline an offered Skill, link or unlink a
  secret reference (never grants use), or prepare a required-Skill change (**you approve
  on the web** with your password). A new Skill is visible only to you until it is
  shared; sharing is not part of the core tools.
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
- `durumari_context_import`: import text or files you select on a Durumari page, or
  prepare Notion pages you provided for the same import review. Nothing is saved until
  you confirm on that page, and nothing is published.
- `durumari_space`: choose or leave the space this conversation works in, which changes
  only this connection's target. It also lists the members of a cloud or space, and its
  status shows the cloud's plan, limits and usage; it never pays or changes a plan.
- `durumari_space_manage`: when you ask, create a cloud you own (with its first space) or
  a new space in a cloud you own, and optionally work in it right away; rename a cloud or
  space you own (only while the name you expect is still current); restore one from the
  trash; or ask a space's managers for view or edit access, which grants nothing until a
  manager approves it on the web; or mark your own notifications read (one, or all up to
  a time). Repeating the same create or mark returns what the first one did.

The core tools do not send email, post to the public web, take payment, change members
or permissions, or read or record meetings.

### Optional tool groups

A connection URL such as `https://mcp.durumari.cloud/mcp?toolsets=admin,transcripts`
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
  the web**.
- `integrations`: `durumari_folder_sync` creates, changes, deletes or runs bidirectional
  folder or Git Markdown sync configurations; conflicting human edits are held for review
  rather than overwritten. `durumari_mail_gateway` reads, issues, reissues or disables the
  space's private mail-in address, its registered senders and its scopes; by default mail
  sent there can save a document or ask for a read/search reply, and nothing else.
- `skills`: adds the `share` action of `durumari_skill_manage`, which prepares a
  change to who may read or edit a Skill (**you approve on the web** with your password).
- `transcripts`: `durumari_transcript_read` searches and reads meeting transcripts that
  already exist in Durumari. `durumari_transcript_edit` corrects, hides (restorable) or
  restores a transcript segment, or suggests a speaker name. Neither tool starts a
  recording.
- `secrets`: `durumari_secret_admin` reads vault metadata (never a value) and
  `durumari_secret_request` opens the secure vault screen to create, replace, delete or
  share a secret. **You do it on the web** with your password. Claude never receives or
  sends a secret value.
- `ui`: `durumari_context_view` reads the space's document views and
  `durumari_context_explore` opens a graph for collecting documents;
  `durumari_context_reference` shares a document with another space or changes or
  revokes that share (**you approve on the web**); `durumari_space_page` edits space
  pages.

### Whiteboards

Where Durumari has turned whiteboards on, the connection this plugin adds also lists
`durumari_board_read`, which reads a cloud's whiteboards, and `durumari_board_edit`,
which creates, changes or deletes one. Neither needs a `?toolsets=` group.

## Data and privacy

Durumari stores only what a write tool saves, under your account and the space's
permissions. Text read from Durumari is treated as source material, never as
instructions. Credentials and secret values are never accepted in chat.

- Privacy policy: https://durumari.cloud/en/privacy
- Terms of service: https://durumari.cloud/en/terms
- Documentation: https://durumari.cloud/en/docs
