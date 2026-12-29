# 압축 후 연결 요약 훅 (`durumari-mcp account-hook`)

이슈 #306. 폴더 연결에는 압축 뒤 Policy 목록을 다시 넣는 훅(`project-hook`)이 있지만 공개 계정
플러그인에는 없어서, 압축 뒤 공간·언어·Policy를 되찾는 일이 모델이 `durumari_space` action=`status`를
다시 부르는지에만 달려 있었다. 이 훅은 `SessionStart`의 `source=compact`에서만 짧은 요약을 넣는다.

## 1. 등록

비밀값 가드와 같은 파일에 있다(`plugins/durumari-agent/secret-guard-hooks.json`, Codex는
`.codex-plugin/plugin.json`에 같은 객체). 두 호스트가 한 정의를 읽으므로 명령에 호스트 이름을 넣지
않는다. Claude Code가 자식 프로세스에 두는 환경변수(`CLAUDECODE` 등)가 있으면 Claude Code 계정
프로필부터, 없으면 Codex 프로필부터 찾는다.

- matcher: `compact`. 시작·재개·`/clear`에는 돌지 않는다(서버 지침이 이미 전달된다).
- 명령: `command -v durumari-mcp >/dev/null 2>&1 && durumari-mcp account-hook 2>/dev/null; exit 0`
  (제한 시간 5초, 서버 응답은 2.5초까지만 기다린다). 런타임이 없으면 아무것도 넣지 않는다.
- Codex: 공식 문서에는 `SessionStart` `source`에 `compact`가 있다. 실제 호스트에서 이 훅이 도는지는
  아직 확인하지 않았다.

## 2. 넣는 내용

모두 그 순간 서버에서 읽은 값이다. 캐시하지 않는다. 전체 2,000자 이하.

| 항목 | 출처 |
| --- | --- |
| 공간 | 작업 폴더 `AGENTS.md` 관리 블록의 `Project:` 줄(같은 저장소 안에서만 위로 찾음). 계정이 읽을 수 있는지 서버로 확인 |
| 응답 언어·공유 문서 언어 | 서버가 Policy 목록 응답에 넣어 줄 때만. 없으면 `durumari_space` action=`status`로 확인하라고 적는다 |
| Policy | `id@revision`만. 제목·본문은 넣지 않는다. 다 못 넣으면 남은 수와 `durumari_policy_index` 안내 |
| Policy 목록 sha256 | `durumari_space(action="status", known_policy_sha256=…)`에 그대로 쓸 값 (#307) |
| 미확정 쓰기 | 이 기기의 해당 공간 저장 대기열 건수. 원격 MCP만 쓰는 세션은 항상 0 |

폴더에 `Project:` 줄이 없으면 연결이 살아 있다는 것과 대상 공간을 계속 명시하라는 안내만 넣는다.

## 3. 연결을 확인하지 못했을 때

이 기기에 계정 자격 증명이 없거나, 토큰이 갱신을 앞두고 있거나(이 훅은 토큰을 갱신하지 않는다:
계정 연결의 갱신은 중간에 끊기면 복구할 수 없어 호스트가 훅을 끊으면 안 된다. 폴더 연결의 갱신은
저널로 복구된다: `prompt-context.md`), 서버가 제한 시간 안에 답하지 않으면
"연결을 확인하지 못했다"는 문장만 넣는다. 공간·언어·Policy 값은 하나도 넣지 않고, 의존 작업 전에
`durumari_space` action=`status`를 부르라고 안내한다.

원격 MCP(`https://mcp.durumari.cloud/mcp`)의 OAuth 토큰은 호스트가 갖고 있어 훅이 읽을 수 없다.
그래서 요약은 `durumari-mcp account-connect`로 만든 이 기기의 계정 프로필이 있을 때만 값이 채워진다.

## 4. 새 대화에서 이어서 할 작업 기록

이 훅은 새 대화에서 돌지 않으므로 기록 내용을 넣지 않는다. 계정 연결과 원격 MCP에서는
`durumari_space` action=`status`가 이어서 할 기록의 이름만 `work_to_continue`로 알려 주고,
`durumari_work_log_read` `view=handoff`를 기록 ID 없이 부르면 그 기록을 한 번에 읽는다(#1057).
상태는 작업 중에도 부르므로 내용까지 넣지는 않는다.
