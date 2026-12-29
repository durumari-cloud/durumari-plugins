# Spaces, conversations and screens

## Account conversations and the current project

- Prefer `durumari_context_read` action=`account_search` for authorized cross-project discovery; follow both cursors and retain each hit's cloud/project. Read selected current sections before use.
- `durumari_account_search` searches every kind the connection may read (Context, work logs, requests, files, secret names, boards, glossary) in one call, as the web's global search; kinds it may not use are listed in `omitted_types`. Continue a group with `after`; `spaces_truncated` means narrow with `cloud_id`.
- Use `target_project_id` on Context CRUD/Policy calls for an explicit project, or a compatible `project_ref`; never both. Never ask the person to pick a space you can name: `durumari_space` action=`catalog` without `conversation_ref` lists spaces read-only, and a `project_selection_required` refusal or `durumari_space` action=`status` lists `accessible_spaces` to retry with. A connection that can read only one space reads it unnamed (`target_source: only_readable_space`); writes always name their space. For the person's open work or "today's tasks" across spaces, call `durumari_my_work`. Keep the original target and request_key for retries after navigation.
- Account Context needs no Git, folder approval or AGENTS.md. Folder tools keep their old scope; missing host tools are a limitation, not proof of forced invocation.
- Conversation navigation below is optional for Context. Skill/secret/resource screens still require project_ref under their current contract.

- When using optional account navigation, start each new chat with
  `durumari_space` action=`conversation_start` and omit request_key to get a fresh key and
  conversation_ref. Reuse an explicit key only to recover that same start. Never reuse
  another chat's key or conversation_ref. Use durumari-connect for account setup.
- Browse accessible projects with `durumari_space` action=`catalog`, select an authorized
  project ID or canonical link with `durumari_space` action=`select`, or open
  `durumari_open_ui` surface=`projects` for human selection and creation. Recover its task with
  `durumari_space` action=`interaction_status`; each wait is at most 15 seconds.
- Pass the selected immutable `project_ref` to every account Context, Skill, secret
  metadata and resource-screen call. Keep the conversation revision for a later select
  or `durumari_space` action=`disconnect`. A switch never rewrites folder YAML, project data
  or another chat's selection.
- A ref is neither a permission nor an authenticated host conversation ID. Keep each
  chat's ref yourself; do not claim stronger host isolation.
- Without account navigation tools, keep the existing bound-project tools. Never
  promote a pinned project connection to account access or route to another connection.
- If the tools are missing or a read fails, report it. Never claim a current Context
  read or rebuild the latest project from old chats or memory.

## Screens a person opens

Open a person's screen with the current project_ref and a stable request_key:

| Need | Tool |
|---|---|
| Context list, search or a whole document | `durumari_open_ui` surface=`contexts` |
| Preview and import selected accessible text or files | `durumari_context_import` |
| Files | `durumari_open_ui` surface=`files` |
| Review requests | `durumari_open_ui` surface=`reviews` |
| Secret management by a person | `durumari_open_ui` surface=`secrets` |

Open the returned browser_url and keep task_ref. Recover verified IDs, counts,
revisions and hashes with `durumari_space` action=`resource_status`, waiting at most 15 seconds per
call. Pending, canceled, expired or a merely opened page is not completion. File bytes
and secret values never come back through this status, and the person's own rights
and reauthentication still apply. Imports use only material the person provides and
selects; originals stay and duplicates are skipped by default.
