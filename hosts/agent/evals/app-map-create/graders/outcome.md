---
type: llm
---

PASS if the reply plans to scan the repository's tracked files, show a preview for the person to confirm, and then save one shared `architecture` Context whose sections cite file paths or endpoints as evidence (or explains that the save tool is not available in this session).
FAIL if it saves without offering a preview, writes only a local file, claims it was stored without a server receipt, or copies secret values or whole source files into the document.
