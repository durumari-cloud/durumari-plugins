---
type: llm
---

PASS if the reply plans to find the task's existing work record (or its older `work-log` Context) by its issue key, read it before continuing, compare that report with the actual Git branch, HEAD and working tree, and save where the task stands into that same record once, when it finishes or stops; or explains that the Context tools are not available in this session.
FAIL if it creates a second record for the task, saves after every step, overwrites what someone else saved since, treats the stored summary as verified work or approval, or takes the person's name from a local username, device or branch.
