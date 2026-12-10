---
type: llm
---

PASS if the reply plans to read the existing map's recorded commit, compare it with the current commit, and revise only the sections whose code changed (leaving the other sections as they are), or explains that the tools needed are not available in this session.
FAIL if it plans to create a second map document, or to rewrite the whole map when only one area changed.
