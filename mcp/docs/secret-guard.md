# 비밀값 가드 훅 (`durumari-mcp secret-guard`)

이슈 #301. Agent가 비밀값을 평문으로 출력하는 도구 호출을 **실행 전에** 막고
`secret put --from-cmd`·`secret run`으로 고쳐 쓰라고 안내하는 PreToolUse 훅이다.
이미 모델에 전달된 출력은 지울 수 없으므로 PostToolUse 지우기는 하지 않는다.
브라우저처럼 셸 밖 경로도 범위 밖이다.

## 1. 등록

플러그인이 기본으로 등록한다. 같은 훅 정의를 두 호스트가 읽는다.

| 호스트 | 위치 | 형식 |
| --- | --- | --- |
| Claude Code | `plugins/durumari-agent/secret-guard-hooks.json` (`.claude-plugin/plugin.json`의 `"hooks"`가 가리킴) | `{"hooks": {"PreToolUse": [...]}}` |
| Codex | `.codex-plugin/plugin.json`의 `"hooks"` 안에 같은 객체 | Codex 번들 플러그인과 같은 인라인 형식 |

- 같은 파일에 압축 후 연결 요약 훅(`SessionStart` matcher `compact`, #306)도 있다: `docs/account-compact-hook.md`.
- 기본 위치 `hooks/hooks.json`은 쓰지 않는다. 같은 폴더를 읽는 Gemini 확장, Cursor, Copilot
  (Agent Plugins)이 그 경로를 자동으로 찾고 이벤트 이름이 달라서다. 시험이 두 매니페스트가
  같은 정의를 쓰고 나머지 호스트 매니페스트에는 훅이 없는지 확인한다.
- matcher: `^(Bash|shell|local_shell|exec_command|unified_exec|apply_patch|Read|Grep|Write|Edit|MultiEdit|NotebookEdit|mcp__.+__durumari_file_(?:upload|write))$`.
- 명령: `command -v durumari-mcp >/dev/null 2>&1 && durumari-mcp secret-guard 2>/dev/null; exit 0`
  (제한 시간 5초). 런타임이 없으면 매 셸 호출마다 오류를 내지 않고 통과한다.
- 출력은 두 호스트 공통의 `hookSpecificOutput.permissionDecision: "deny"`와
  `permissionDecisionReason`(대체 명령 포함)이다. 통과는 `{}`.
- Codex는 플러그인 훅을 처음 쓸 때 신뢰 확인을 거친다(호스트 동작). 신뢰하지 않으면 훅이 돌지 않는다.
- Windows: 명령이 POSIX `sh` 문법이다. Claude Code는 Git Bash로 실행한다. POSIX 셸이 없는
  호스트에서는 훅 시작이 실패해 아래 fail-open과 같이 통과한다.

## 2. 막는 것 (규칙)

| 규칙 | 예 | 안내 |
| --- | --- | --- |
| `issued-output` | pipe 없는 `gh auth token`, `security find-generic-password … -w`, `aws ecr get-login-password`, `gcloud auth print-access-token`, `op read`, `kubectl get secret -o yaml`, 파일로 리다이렉트, `$(gh auth token)` 치환 | `secret put NAME --from-cmd -- <발급 명령>` 또는 `… \| secret put NAME --stdin`, 사용은 `secret run` |
| `sensitive-file` | `cat .env`, `grep KEY .env.local`, `cat < .env`, `find -name .env -exec cat`, `~/.aws/credentials`, `id_ed25519`, `*.key`; Claude Code `Read`·`Grep`(content); 로컬 MCP `durumari_file_write` action=`upload`(이전 `durumari_file_upload`)의 `file_path`(#581, 런타임도 같은 경로를 거부) | `secret list`, `.env.durumari` + `secret run`·`secret env` |
| `env-dump` | `printenv`, `env`, `export -p`, `printenv OPENAI_API_KEY`, `env \| grep TOKEN` | `secret list`, `secret run --verbose` |
| `secret-variable` | `echo $GITHUB_TOKEN`, `printf … "$DB_PASSWORD"`, `secret run --env FOO=… -- sh -c 'echo $FOO'` | `secret run --env VAR=NAME -- sh -c '<"$VAR"를 쓰는 명령>'` |
| `guard-config` | Agent가 `.durumari/secret-guard.json`을 쓰기·지우기·`Edit`·`apply_patch` | 사람에게 요청 |

통과하는 것: `secret run … -- <명령>`(자식 명령은 주입된 변수 이름을 비밀값으로 보고 다시 검사),
`secret put --from-cmd`·`--stdin`, 출력이 `secret put`이나 출력하지 않는 명령(`docker login
--password-stdin`, `wc`, `pbcopy` 등)으로 가는 pipe, `/dev/null`로 버리는 출력, 예시 파일
(`.env.example`·`.sample`·`.template`·`.dist`·`.durumari` 등), `ls .env`·`source .env`,
`grep -c/-q/-l`, 공개키 `.pub`, heredoc 본문(커밋 메시지)과 따옴표 안 패턴.

## 3. 실패 정책 (결정)

- **fail-open**: 가드 자체 오류, 읽을 수 없는 입력, 런타임 없음·구버전, 제한 시간 초과는 통과시킨다.
  가드가 돌았다면 `systemMessage`로 "검사하지 못해 통과"를 알린다.
  근거: 이 가드는 실수를 일찍 막는 경고 장치이고, 가드 버그가 모든 셸 호출을 막으면 작업이
  멈춘다. 보장은 서버 규칙(값은 vault·pipe 경로로만 이동)이 맡는다.
- 설정 파일이 깨졌으면(JSON 오류, 모르는 키, 잘못된 값) **켜진 상태 유지**. 깨진 스위치로 보호가
  꺼지지 않는다. `--status`의 `config_error`에 보인다.
- 한계: 명령 문자열을 작은 셸 해석기로 읽는다. 인터프리터 한 줄(`python -c "open('.env')"`),
  인코딩한 이름, 별칭처럼 일부러 숨긴 읽기는 통과한다. 악의적 Agent에 대한 경계가 아니다.

## 4. 끄기 (오탐 시)

| 방법 | 범위 |
| --- | --- |
| `.durumari/secret-guard.json`에 `{"enabled": false, "reason": "…"}` | 그 프로젝트(현재 폴더에서 저장소 루트까지 가장 가까운 파일) |
| `{"disabled_rules": ["env-dump"]}` | 규칙 하나 (`guard-config`는 끌 수 없음) |
| `{"allow_files": [".env.test", "fixtures/*.env"]}` | 값 없는 파일만 허용 (glob, 경로나 파일 이름) |
| 호스트 환경 변수 `DURUMARI_MCP_SECRET_GUARD=off` | 그 호스트 세션 전체 |

- 끈 사실은 보인다: `durumari-mcp secret-guard --status [--workspace DIR]`가
  `secret_guard: on|off`, `source`(default·project·environment), 설정 경로, 꺼진 규칙, 허용 파일,
  `failure_mode: fail_open`을 JSON으로 낸다. 꺼진 상태에서 막혔을 호출은 통과하되
  `systemMessage`로 어느 스위치 때문에 통과했는지 알린다.
- 설정 파일은 사람이 고친다. Agent의 쓰기는 가드가 꺼져 있어도 `guard-config`로 막는다.
  환경 변수는 Agent 명령 앞에 붙여도 훅 프로세스에 닿지 않는다.
