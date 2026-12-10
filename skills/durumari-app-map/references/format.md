# App map format

## Sections

Use `#` headings only, in this order. Each heading starts one section, and a later run
replaces sections one at a time, so keep every section self-contained and do not put
sub-headings inside it. The four middle groups follow the `architecture` kind of the
Context standard (structure and responsibilities, data flow, integration boundaries,
failure and recovery). Write the headings in the space's shared-document language; the
Korean headings below are the default for Korean spaces.

| # | Heading | Holds |
|---|---|---|
| 1 | `# 스캔 기준` | Repository, commit, date, how it was scanned, what was left out, and the evidence roots of every other section |
| 2 | `# 구조와 책임` | One table: component, responsibility in one line, root paths |
| 3 | `# 구성 요소: <name>` (one per component) | What it does, where it starts, what it calls, evidence |
| 4 | `# 데이터 흐름` | The main paths a request or a piece of data takes, as numbered steps |
| 5 | `# 연동 경계` | External systems, protocols, and which component owns each boundary |
| 6 | `# 실패와 복구` | What the code does when a part fails, and how state is restored |
| 7 | `# 확인하지 못한 것` | Statements left out, areas not scanned, open questions |

Leave a section out only when the repository has nothing for it (a library has no
deployment); say so in the scan basis instead of writing an empty section.

## Scan basis

The first section is what the next run reads. Keep it exact:

```markdown
# 스캔 기준
- 저장소: <owner>/<repository>
- 커밋: <full commit hash> (<branch>)
- 스캔한 날: <YYYY-MM-DD>
- 방법: 추적 파일 직접 읽기 | <tool name and version> 결과를 파일과 대조
- 제외: <folders or kinds of files left out, and why>
- 근거 뿌리:
  - 구성 요소: API — `backend/src/app/`, `backend/openapi.json`
  - 구성 요소: 웹 — `web/src/`
  - 데이터 흐름 — `backend/src/app/core/`, `web/src/api.ts`
  - 연동 경계 — `backend/src/app/integrations/`, `infra/`
  - 실패와 복구 — `backend/src/app/core/`, `infra/backup/`
```

An evidence root is a folder or file prefix. A changed path belongs to every section
whose root it starts with. Keep roots as narrow as the section's statements: a root of
`backend/` makes every backend change look like a change to that section.

## Evidence

End every section after the scan basis with an evidence list:

```markdown
근거:
- `backend/src/app/core/app.py:159` — `create_app`이 라우터를 등록한다
- `backend/openapi.json` — `/api/v2/projects` 아래 경로
- `GET /api/v2/search` — `backend/src/app/search/router.py`
```

- A path is relative to the repository root, with a line number when the statement is
  about one place. An endpoint is written as method and path, followed by the file
  that defines it.
- Cite what a reader can open: a file, a route, a table name, a workflow file. Not
  "the codebase", not a tool's graph, not memory of an earlier session.
- Three to eight entries per section. One statement without evidence goes to
  `확인하지 못한 것` or is removed.
- Counts (files, routes, migrations) and version numbers are true only at the scanned
  commit, and each one makes its section change on a later run. Write them only where
  they help ("about 780 paths in `openapi.json`") and name the source.
- Never cite a value from a secret or environment file. Cite the key name and the
  file that reads it.

## Component section

```markdown
# 구성 요소: API
FastAPI 앱 하나가 웹·앱·Agent의 요청을 모두 받는다. `create_app`이 영역별 라우터를
등록하고, 인증과 공간 권한 검사는 공통 의존성에서 한다.
- 시작점: `python -m app.core.cli serve`
- 호출하는 곳: PostgreSQL, 키 서비스, 메일 발송
- 호출받는 곳: 웹, 데스크톱·모바일 앱, MCP 클라이언트

근거:
- `backend/src/app/core/app.py:159` — `create_app`
- `backend/src/app/core/dependencies.py` — 인증·권한 의존성
- `backend/openapi.json` — 공개 경로 목록
```

Keep it to what the code is and does now. Reasons belong in the linked decision or
spec, not in the map.

## Size

- Whole map: aim for 4,000 to 12,000 characters. A reader should finish it in a few
  minutes.
- One section: about 1,500 characters at most.
- More than 12 components means the grouping is too fine for a map.

## Links

Relations are stored on the document, not written into the body:

| Relation | Use when |
|---|---|
| `implements` | The component carries out that decision or spec |
| `references` | The document describes the same area (an ERD, a deployment guide) |

Pin the `revision` you read when the link depends on that text. When the linked
document is later replaced, the map's link shows as stale: check it on the next run of
a section that changed.
