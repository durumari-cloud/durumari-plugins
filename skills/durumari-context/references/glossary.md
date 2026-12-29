# Glossary items and reported observations

Use `durumari_glossary` (read actions `terms`/`term`/`candidates`; submit actions `create`/`update`/`observe`/`propose`) for terminology the user defines or corrects, when available. A save receipt warning `glossary_term_check` asks you to check the document you just wrote and may name expressions it seems to define: judge them, skip ordinary words, and `propose` terms the team actually uses with kind=create, visibility=project, a term with its definition, and evidence source_kind=document with that context_id/context_revision. Never adopt them yourself.
Search every expression language before creating. Old `kind=glossary` documents stay readable; never silently rewrite
them. Conversion needs item proposals pinned to the original context_id/context_revision and user review.

The user's Agent analyzes and translates; Durumari has no LLM or background chat mining. At authorized checkpoints,
`observe` reports selected, redacted short excerpts in batches of at most 100 events: opaque stable
session_ref/external_key, language, occurrences 1-100. Retry identical events/keys; never resubmit cumulative totals.
Default visibility is private; project sharing needs authorization. Never submit credentials, PII or raw chats.

Three observations across two conversations queue an undefined private candidate; repetition never defines, merges,
approves or deletes a term. `propose` enriches it with reason, evidence, scopes and target base_revision. Separate
expansion, transliteration, alias, spoken form and misrecognition. Pronunciation is reported unless supported by audio.
Keep raw transcripts; similar sounds never establish global replacement rules.

Direct `create`/`update` maintains unadopted drafts; adopted terms, deletion, translations and speech variants need
proposals. People accept/defer/reject in the Web. Applicability never grants source access. Keep the immutable
project_ref and request_key after a lost reply; read view=operation for the original receipt even after switching
projects. Unknown is not stored. No new local chat outbox is used; retain stable request identity.
