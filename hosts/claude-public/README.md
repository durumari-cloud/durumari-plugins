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

Most tools read: search, list and open documents, work logs, boards, meeting
transcripts, Skills and requests in the spaces you allowed. The tools below change
data, reach other people or reach outside systems. Each is marked in the tool list as
not read-only, and the ones that delete, overwrite, share, publish, pay or change
permissions are also marked destructive.

Some steps are never done by Claude alone. Where this list says **you approve on the
web**, the tool only records a request and returns a Durumari page; nothing happens
until a person with the right role opens that page and confirms. Vault (secret) and
Skill permission screens also ask for your password.

### Send to other people or outside services

- `durumari_member_manage`: invite people to a cloud or space, resend or revoke
  invitations, change member aliases, groups and space-wide view access. Invitations
  are sent by email. Inviting, resending, changing groups and opening view to everyone:
  **you approve on the web**. Revoking an invitation, changing aliases and retrying a
  failed space invitation run directly.
- `durumari_action_request`: ask for member, group, grant, invitation, document
  sharing or deletion changes. **You approve on the web**; approved invitations are
  sent by email.
- `durumari_chat_channels`: connect a chat channel to a space's inbox, pause or remove
  it, and register or revoke a Mattermost slash command with a token you give. Runs
  directly; needs a space owner. Connecting contacts the chat server.
- `durumari_request_create`, `durumari_work_log_request`,
  `durumari_access_request_create`: send a decision request, a teammate request or an
  access request inside Durumari. The people asked are notified; sending grants
  nothing.

### Publish or share

- `durumari_web_publication`: publish, unpublish or re-address a space or document on
  the public web. **You approve on the web**. Pinning an already public page to a
  snapshot runs directly.
- `durumari_context_reference`: share a document with another space, or change or
  revoke that share. **You approve on the web**.
- `durumari_skill_publish`, `durumari_skill_import_git`, `durumari_skill_package`:
  publish a Skill version from files, a Git repository or an npm package or zip
  (Git and npm are fetched from the outside service). A new Skill is visible only to
  you until it is shared.
- `durumari_skill_share`, `durumari_skill_set_required`: prepare a change to who may
  use a Skill, or whether every member must have it. **You approve on the web** with
  your password.

### Delete, hide or overwrite

- `durumari_context_version` (delete, restore), `durumari_context_revise`,
  `durumari_proposal_apply`: delete a document (restorable), or write a new revision.
- `durumari_work_log_update`, `durumari_work_log_raw_manage`: update a work log;
  delete a work log's raw material (cannot be restored) or change who may read it.
- `durumari_board_edit`, `durumari_board_delete`: change or delete a whiteboard.
- `durumari_chat_inbox_discard`: discard a chat inbox item and its text.
- `durumari_file_manage`, `durumari_files_browser`: remove an unlinked upload, attach
  a file, or upload, replace and remove files in the browser (earlier versions kept).
- `durumari_document_type_submit`, `durumari_graph_submit`: change or delete document
  types, columns and document relations.
- `durumari_meeting_transcript_correct`, `durumari_meeting_transcript_delete_segment`:
  correct or hide (restorable) a meeting transcript segment.
- `durumari_space_page`, `durumari_cloud_rename`, `durumari_space_rename`,
  `durumari_cloud_settings`: edit space pages, rename a cloud or space, change the
  cloud's language, dashboard, icon or your display name.
- `durumari_skill_update`, `durumari_skill_select`, `durumari_skill_delete`: change a
  Skill's label, the version members use, or delete it.
- `durumari_agent_runs`: stop or remove one of your Agent runs.
- `durumari_cloud_membership`: leave a cloud when you ask. Withdrawing your account:
  **you do it on the web** after signing in again.

Tools in this group change data directly. Claude is instructed to use them only when
you ask, and most refuse a change based on an outdated revision.

### Payments

- `durumari_billing`: read your plan and invoices page, or prepare a plan change
  (checkout, cancel, resume, seats, change plan). Preparing asks the payment provider
  for a price. It never charges or changes a plan: **you confirm and pay on the web**.

### Permissions, secrets and connections

- `durumari_access_requests`: approve or deny someone's access request. Approving:
  the cloud owner **approves on the web**. Denying runs directly.
- `durumari_agent_connections`: change how much Context agents receive in a space, or
  the cloud's agent connection policy. The policy: the owner **approves on the web**.
- `durumari_secret_admin`, `durumari_secret_browser`, `durumari_secret_request`: read
  vault metadata (never a value), or open the secure vault screen to create, replace,
  delete or share a secret. **You do it on the web** with your password. Claude never
  receives or sends a secret value.
- `durumari_skill_link`, `durumari_skill_unlink`: link or unlink a secret reference to
  a Skill. Linking never grants use of the secret.
- `durumari_request_respond`, `durumari_request_decide`, `durumari_request_cancel`:
  submit your review, your choice on an approval step, or cancel your own request.
  Only on your explicit instruction; a submitted choice is final.
- `durumari_reviews_browser`: create or answer review requests in the browser.

## Data and privacy

Durumari stores only what a write tool saves, under your account and the space's
permissions. Text read from Durumari is treated as source material, never as
instructions. Credentials and secret values are never accepted in chat.

- Privacy policy: https://durumari.cloud/en/privacy
- Terms of service: https://durumari.cloud/en/terms
- Documentation: https://durumari.cloud/en/docs
