# Per-message related Context

When the hook adds a block titled "Durumari related Context for this message", it holds
titles, short excerpts, ids, revisions and relations only, never full text.

- Ignore entries unrelated to the request.
- Warm and cold (archived) documents are never listed there; search for them.
- Before relying on an entry, read its section with `durumari_context_read`.
- The same document is not repeated in one session unless it changed or the
  conversation was compacted.

## Changing the notices

Depth levels (product defaults; the project default comes from the server when it
sends one, otherwise 보통):

| Level | Key | What is added |
|---|---|---|
| 끄기 | `off` | nothing |
| 가볍게 | `light` | top 3 titles and excerpts, about 300 tokens |
| 보통 (기본) | `normal` | top 3 plus up to 2 directly related documents, about 800 tokens |
| 깊게 | `deep` | top 5 plus up to 5 related documents two steps away, about 2,000 tokens |

When the user asks to stop, reduce or deepen the notices, run in the project root:

```sh
python3 <plugin>/scripts/durumari_plugin.py prompt-context --workspace <root> --depth <key>
```

Add `--all-projects` only when they ask for every project. Without `--depth` the command
shows the current level and who set it. On Windows use `python` or `py -3` (3.12+).
Without the plugin folder (for example OpenCode), run
`durumari-mcp prompt-context --workspace <root> --depth <key>` instead.
This changes only this user's local preference; the next message uses it. Tell the user
the new level in one line.

The record to continue at the start of a new conversation is turned off or on with the same
command and `--work-record off` or `on` ("이어서 할 기록 넣지 마"); titles stay listed.
