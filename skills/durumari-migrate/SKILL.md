---
name: durumari-migrate
description: Help a person move selected archived documents (보관 문서) into the project's shared Durumari Cloud Context, or turn user-selected local notes into reviewed Context. The web 보관 문서 view is the main path; use this skill only when the user explicitly asks for migration help.
disable-model-invocation: true
---

# Migrate archived documents

Migration moves only what a person selects. The web app's 보관 문서 view is the main
path; this skill guides the steps and prepares local material for review.

## Archived documents on the server

1. Open the bound project's 보관 문서 view in the web app.
2. The human selects each document and approves the exact current version and
   fingerprint before it becomes shared Cloud Context.
3. Original ID, versions, provenance, keys and history are preserved.
4. Private or restricted documents are never published automatically.

An Agent cannot approve these steps. Explain what the person will see and what each
approval shares.

## Local notes the user selected

1. Ask which files or notes are in scope. Do not scan or upload the repository, raw
   transcripts, secrets or attachments as an automatic connection step.
2. Prepare a concise document with provenance for each selected item and show it to the
   user for review.
3. After the user agrees, save with the normal Context save contract (durumari-context):
   stable request key, provenance, receipt.
4. Keep the originals.

Historical bulk import and model-driven enrichment are not current runtime features.

## Candidates from this device

A local account connection has two tools for the first-session moment ("지난 2주 세션에서
결정 N개, 진행 중 작업 M개를 찾았어요. 저장할까요?"):

1. `durumari_local_import_sources` lists places (Claude Code, Codex, Gemini CLI, Grok
   session folders; Obsidian vaults; code folders you pass) with file counts only. Show the
   list and ask which places to read. Suggest `session_folder` = the current project folder
   so another project's sessions stay out.
2. After the person names the places, call `durumari_local_import_prepare` with exactly
   those and `approved_by_person: true`. It reads answered questions, approved plans,
   unfinished plans and explicit "결정:"/"Decision:" lines from sessions (no transcript
   leaves the device), vault notes and the folder's CLAUDE.md, AGENTS.md, README and docs/.
3. Tell the person the counts and a few titles from `summary`, then give `browser_url`.
   They pick and confirm there; nothing is saved before. Never paste the URL's `#` key
   anywhere else. Afterwards report verified IDs from `durumari_space` action=`resource_status`.

## Pages from this agent's own Notion or Obsidian MCP

When this agent already has a Notion MCP or an Obsidian MCP and the person asks to bring
named pages or notes into Durumari, read them through that MCP instead of asking for a
Notion zip or a separate Notion connection. The source stays unchanged, only what the
person picks in the browser is saved, earlier imports are skipped and secret-looking
pages are dropped, as with every import.

Notion MCP or Notion connector (`durumari_context_import` action `notion_prepare`; a local
account connection and a remote connector such as claude.ai or ChatGPT take the same input):

1. Confirm the scope with the person: which pages or databases, at most 50 pages per
   import. Do not crawl a whole workspace on your own. On a remote connector every page
   body goes through your own tool call, so hand over about 10 to 20 pages per call and
   call again (a new `request_key`, a new review) for the rest.
2. Fetch each page with the Notion MCP. For a database, fetch its rows too.
3. Call `durumari_context_import` with `action: "notion_prepare"`, `approved_by_person: true`
   and, per page:
   - `id`: the Notion page ID or URL; `title`; `body`: the page content as Markdown
     without the property block (keep links to other Notion pages as they are; the tool
     turns links to pages of the same call into Context links).
   - `parent` (parent page) and `database` (the database or data source the row belongs
     to, the same value as that database's `id` in `databases`).
   - `properties`: `{name: {"kind", "value"}}` with kind `text`, `number`, `checkbox`,
     `date` (`YYYY-MM-DD` or `start/end`), `select`, `status`, `multi_select` (names),
     `person` (names or emails), `url`, `email`, `phone` or `relation` (related page IDs
     or URLs). Leave out the title, empty values and kinds not listed (formula results
     go in as their plain kind, rollups as `text`).
   - `databases`: `{id, title}` for each database the rows belong to.
4. Tell the person the counts from `summary` (pages, databases, left out), then give
   `browser_url`. They choose a document type per database, pick pages and confirm there.
   Report verified IDs from `durumari_space` action=`resource_status` afterwards. Never repeat the URL's
   `#import-key=` part anywhere else: it is the only key to the sealed pages.

Where the pages are sealed: a local plugin seals them on this device. A remote connector
has no device, so the Durumari server seals them for the one import task and returns the
key only in `browser_url`; the server keeps neither the key nor the page text, and the
page text passes its memory once, as it does for the preview (durumari#404).

Obsidian MCP: an Obsidian vault is a folder on this device, so use the local vault reader
instead of copying notes through the conversation. Get the vault folder from the Obsidian
MCP (or `durumari_local_import_sources`, which lists vaults the Obsidian app knows) and
call `durumari_local_import_prepare` with that `vault_paths` entry ("Candidates from this
device"). It keeps wiki links as relations and never sends note text through the model.

Without a Notion MCP, use `durumari_context_import` (default action `browser`) and let the
person add a Notion export or connect Notion in the browser.

## Not part of migration

| The user wants to | Use |
|---|---|
| Share their own Skill with the team | durumari-share-skill (공용 스킬 view) |
| Move tokens, keys or `.env` values | durumari-secrets (비밀값 view) |
| Connect this folder | durumari-connect |

The automatic-upload restriction above is a migration scope limit, not a statement that
Durumari cannot store secrets or Skills. Never infer a missing product capability from
a skill restriction or from the absence of a model-facing tool; check the product
documentation or implementation, and distinguish implementation evidence from
availability in the user's deployed service.

## Answer shape

List what was selected, what was saved (title, id, revision, receipt), what still waits
for the person's approval in the web app, and what was left out.

## Examples

User: "보관 문서 옮기는 거 도와줘."
1. Explain that the 보관 문서 view lists archived documents and that each one is
   approved by version and fingerprint.
2. Offer to summarize what a selected document contains before they approve it.

User: "이 폴더의 회의록 세 개를 Context로 올려 줘."
1. Confirm the three files.
2. Prepare one concise document each with provenance and show them.
3. After "응", save each and report the receipts; keep the originals.
