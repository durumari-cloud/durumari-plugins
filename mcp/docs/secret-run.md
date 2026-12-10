# 비밀값 로컬 사용 계약 (`secret run` · `secret env` · 캐시)

구현 순서 2단계. 1단계는 `secret put`과 값 없는 MCP 목록·상태다.

## 1. 명령

| 명령 | 동작 | 출력 |
| --- | --- | --- |
| `secret run [--env VAR[=NAME]]… [--template P] [--offline] [--verbose] [--no-open] [--wait[=분]] -- <cmd>` | 비밀값을 자식 환경 변수로만 주입, 셸 없음, stdin은 자식에 연결하고 stdout·stderr는 주입된 비밀값(원문·base64·URL·JSON 인코딩 변형)을 실시간 마스킹(`[REDACTED]`) | 없음(`--verbose`는 이름만 stderr), 종료 코드 = 자식 코드(신호 종료는 128+신호) |
| `secret env [--template P] [--output P] [--force] [--offline] [--json] [--no-open] [--wait[=분]]` | `.env.durumari` → `.env` (`recovery`·`runtime` 등급 또는 정책상 금지된 비밀값은 차단) | 이름·개수·gitignore 결과 |
| `secret cache status\|clear [--json]` | 이 연결의 캐시 | 이름·버전·대상 수·남은 시간 |

- 템플릿 참조: `[export ]KEY=durumari://NAME`, 값 전체가 참조(따옴표 허용, 뒤 `# 주석` 허용). 일부에 섞이면 `invalid_template_line`(줄 번호). 다른 줄은 그대로 복사, `run`은 일반 `KEY=value`도 주입(확장 없음).
- 이름 선택: 내 소유 같은 이름 우선, 아니면 공유받은 것이 정확히 하나여야 함(`secret_name_ambiguous`).
- 막는 변수 이름: `PATH`, `PATHEXT`, `COMSPEC`, `SYSTEMROOT`, `LD_*`, `DYLD_*`, 플러그인 전용 `DURUMARI_MCP_*`와 그 이전 이름(`DURUMARI_UV_EXECUTABLE`, `DURUMARI_EXECUTION_POLICY`, `DURUMARI_SESSION_ID`, `DURUMARI_CONTEXT_DEPTH`, `DURUMARI_CLIENT`, `DURUMARI_INSTALLER`, `DURUMARI_PLUGIN_INSTALLER_DELEGATED`, `DURUMARI_SERVER`)(`invalid_env_name`). 백엔드 설정(`DURUMARI_PADDLE_PRICES` 등 그 밖의 `DURUMARI_*`)은 주입할 수 있다. 이전 이름은 호환 기간 동안만 막고 읽는다.
- `.env` 쓰기: git 저장소 안이면 `git check-ignore`로 무시되는 파일만, 추적 중이면 `env_tracked_by_git`, 저장소인데 git이 없으면 `gitignore_check_unavailable`, 저장소 밖이면 경고 후 허용. 심볼릭 링크·비정규 파일 거부. 같은 폴더 임시 파일(O_EXCL, 0600, Windows 소유자 ACL) → fsync → 원자적 교체. 기존 파일은 터미널 확인 또는 `--force`, 아니면 `env_exists_confirm_required`.
- 값 인용: 안전 문자만이면 그대로, 작은따옴표 없고 한 줄이면 `'…'`(확장 없음), 아니면 `"…"`에 `\\ \" \n \r` 이스케이프. 이 `"…"` 값에 `$`나 백틱이 있으면 셸·Ruby dotenv가 큰따옴표 안에서도 명령 치환·변수 확장을 하므로 `.env`에 쓰지 않고 `env_value_unsafe`(이름만, 값 없음, 파일 안 씀)로 거부한다(#568). 그런 값은 `secret run --template .env.durumari -- <명령>`으로 쓴다.
- `.env`를 셸로 source(`source .env`, `set -a; . ./.env`)하거나 명령 치환을 하는 로더로 읽지 말고 `secret run`을 쓴다. 이 수정 전에 만든 `.env`는 바뀌지 않으므로 `secret env`를 다시 실행한다.

## 2. 서버 전달 (기기 서명·봉인 재사용)

승인된 기기 = 브라우저 승인한 저장소 연결(1단계와 같음). 연결마다 기기 키 한 쌍(Ed25519 서명, X25519 봉인)을 OS 저장소 `DURUMARI.AgentSecretDevice.v1`에 둔다.

| 경로 | 내용 |
| --- | --- |
| `POST /api/v2/agent/secret-devices` | `{platform, signing_key, encryption_key}` 등록. 같은 키는 멱등, 다른 키는 `device_key_changed`(연결 재승인 필요) |
| `POST /api/v2/agent/secret-devices/{id}/challenges` | 60초 1회 challenge(10분 30개 제한) |
| `POST /api/v2/agent/secret-devices/{id}/deliveries` | `{challenge_id, signature, request:{secrets:[{secret_id,revision,policy_revision}] ≤50, target:{kind,fingerprint,label}}}` |
| `GET /api/v2/agent/secret-devices/targets/{target_id}` | 이 연결의 대상 상태 `{target_id, state}`(`pending`·`approved`·`denied`·`expired`). 값 없음, 요청 횟수 불변, 남의 대상·규칙 행은 `target_not_found`(#468). CLI 기기는 `GET /api/v2/agent/cli-devices/targets/{target_id}?project_id=` |

- 서명 대상: `challenge.message + "\n" + canonical(request)`(키 정렬·공백 없는 JSON). 다른 요청에 대한 서명, 재사용, 다른 연결의 기기는 `device_access_denied`. 서명이 검증된 challenge는 이후 거부돼도 소비된다.
- 검사(프로젝트 잠금 한 트랜잭션): 연결 종류 = Agent 기기(`agent-context` 소스, Chat 연결 제외), 연결에 `secrets:*` 범위가 있으면 `secrets:use` 필요, 비밀값 종류 text·token만(계정·파일·2단계 인증 제외), 현재 revision·policy_revision, `use_tool`("Agent 사용") 권한. 실패는 `secret_use_denied`.
- 봉인: 도메인 `durumari-agent-secret-v1`, X25519-HKDF-SHA256-AES256GCM, binding `{challenge_id, connection_id, device_id, project_id, request_sha256, revision}`. 평문 `{secrets:[{secret_id,label,revision,policy_revision,value,receipt_id}], cache_seconds}`. 응답 `Cache-Control: no-store`, 512,000바이트 제한.
- 감사: `secret.agent_device.enrolled`, `skill.secret.used`(비밀값별 receipt), `secret.agent.delivered`(대상 종류·fingerprint·비밀값 ID·revision), `secret.agent.denied`(코드). 값 없음.

## 3. 대상별 첫 사용 승인 (#29, #371)

- 대상 = `run`(실행 파일 이름, 인자 제외) 또는 `env`(작업 폴더 기준 출력 경로). 기기는 `sha256({kind,name,workspace})`와 짧은 라벨(`run: npm`, `env: .env`)을 보낸다.
- 함께 보내는 것(선택, 서명에 포함, #371): `run` 대상의 저장소 범위 `scope = {fingerprint: sha256({kind:"scope", workspace}), label}`(CLI 기기는 `git: owner/repo`, 폴더 연결은 `folder: <폴더 이름>`)와 요청자 라벨 `requester`(`Claude Code · <작업 폴더 이름>`). 둘 다 기기가 하는 말이라 화면에 보여 줄 뿐 믿지 않는다. 서버는 보낸 필드만으로 서명 본문을 다시 만들므로 이 필드를 모르는 이전 플러그인도 그대로 동작한다. 새 플러그인은 이전 서버가 `invalid_request`로 거절하면 새 필드 없이 한 번 다시 요청한다.
- 서버 `agent_secret_targets`(연결 또는 CLI 기기·비밀값·종류·fingerprint 고유): `pending` → `approved`/`denied`(결정자·시각). `approved`만 전달하고, 그 밖에는 403 `target_approval_required`, `details = {target_id, target_ids, state, interpreter, secure_url}`. 한 요청에 든 비밀값은 모두 이번에 대기 행이 생긴다(`target_ids`). 거부돼도 대기 행과 요청 횟수·마지막 요청 시각·요청자 라벨은 남는다.
- `secure_url` = `/projects/{project_id}/secrets/targets/{target_id}`: 웹이 그 공간의 비밀값 화면에서 해당 요청을 연다.
- CLI 안내(#467): `secret run`·`secret env`가 `target_approval_required`를 받으면 대상 이름과 안내 뒤에 대기 대상마다 `보안 화면에서 확인·승인해 주세요: <URL>`을 stderr에 출력한다(`secure_url`, `target_ids`가 여럿이면 같은 화면의 각 대상 주소, 최대 20개). 주소는 https(또는 loopback http)의 `/projects/{id}/secrets/targets/{id}` 모양만 쓰고, 그 밖의 값은 버린다.
  - 브라우저: 화면이 있는 컴퓨터면 앞 5개 주소를 브라우저로 연다. SSH 접속(`SSH_CONNECTION`·`SSH_TTY`)과 `DISPLAY`·`WAYLAND_DISPLAY` 없는 Linux에서는 열지 않는다(CLI 기기 승인과 같은 판단). `--no-open`이면 주소만 출력한다.
  - `--wait[=분]`(#468, 기본 10분, 1~120분): 대기 대상의 상태를 값 없는 읽기 경로로 2초(1분 뒤부터 5초) 간격으로 읽다가, 모든 대상이 `approved`가 되면 같은 요청을 **한 번** 다시 보내 이어서 실행한다. 터미널이 아니어도(Agent가 실행해도) 기다린다. 한 대상이라도 `denied`면 「거절되어 실행하지 않았습니다」, 시간이 지나면 「기다리는 동안 승인되지 않았습니다」로 끝난다(둘 다 종료 코드 2, `target_approval_required`). 승인된 뒤에도 같은 대상이 다시 거부되면 한 번만 시도하고 멈춘다. 상태 읽기는 전달 요청이 아니라서 보안 화면의 요청 횟수·마지막 요청 시각을 늘리지 않고, 승인·거절은 사람만 보안 화면에서 한다. 읽기 경로가 없는 옛 서버(404)에서는 예전처럼 터미널(stdin·stderr가 TTY)에서 「승인한 뒤 Enter」를 기다리고, 터미널이 아니면 바로 끝난다.
  - Agent가 실행한 경우(stdin이 TTY 아님): `durumari_secret_status(target_ids=[…])` 안내를 한 줄 더 출력한다. 로컬 플러그인 MCP의 이 도구는 연결의 서버·공간으로 같은 주소를 만들어 대상마다 「보안 화면 열기」 버튼 카드를 보이고, 대상마다 상태를 값 없는 읽기 경로로 다시 읽어 `approved`(승인됨)·`denied`(거절됨)·그 밖(`approval_required`, 승인 대기)을 보인다(#468). 이 컴퓨터의 CLI 기기 로그인이 있으면 그 기기의 대상을, 아니면 폴더 연결의 대상을 읽고, 로그인·승인을 새로 시작하지 않는다. 읽지 못한 대상은 승인 대기로 둔다. 보안 화면에서 돌아오면 카드가 같은 도구로 상태를 다시 읽는다. 승인은 사람만 보안 화면에서 하고, Agent는 그 뒤 명령을 다시 실행하거나 처음부터 `--wait`로 실행한다. 원격 MCP와 공식 REST에는 이 인자·경로가 없다: 대상은 로컬 기기·폴더 연결의 것이고, 사람은 웹 보안 화면에서 같은 상태를 본다(대상 승인 화면은 사람 전용, Policy 1d6a76ae B 묶음).
- 대기 만료: 7일(`PENDING_EXPIRES_DAYS`) 동안 다시 요청되지 않은 대기 요청은 화면에서 `expired`로 보인다. 저장 상태는 `pending` 그대로라 다시 요청하면 대기로 돌아오고, 승인도 할 수 있다.
- 웹 결정(사람만, 비밀번호 재확인): 한 건(`…/targets/{id}/decision`), 여러 건(`…/targets/decisions`, 최대 200건, `approved`·`denied`·`dismissed`, 건별 결과와 건너뛴 이유). `dismissed`는 대기 행만 지운다. 거부는 비밀값마다 `policy_revision`을 한 번 올려 기기 캐시를 끝낸다.
- 저장소 범위 승인(`…/targets/{id}/scope`, `allow_scope: true`): `run` 요청 하나에서 (기기, 비밀값, 저장소 범위) 규칙 행(`kind = "scope"`)을 승인하고 같은 범위의 대기 `run` 요청을 승인한다. 이후 그 범위의 새 명령은 처음 요청할 때 규칙으로 승인된 행(`via_target_id`)으로 기록되고 값을 받는다. 복구용 등급과 Live 환경 비밀값은 범위 승인을 할 수 없다(`scope_target_forbidden`). 사람이 명령 하나를 거부한 것은 규칙보다 우선한다. 규칙을 거부하면 그 규칙으로 승인된 행도 거부된다.
- 범위 승인의 위험: 그 저장소에서 Agent가 실행하는 어떤 명령도 값을 받는다(예: `curl`로 밖에 보내기). 명령 이름 승인도 같은 사용자 권한의 Agent가 이름을 바꾼 실행 파일로 피할 수 있는 "새 사용을 사람에게 보이는 장치"이고(6절), 범위 승인은 그 장치를 그 저장소에서 끈다. 명령 해석기 승인(#304)과 같은 무게의 확인을 받는다.
- 캐시는 값을 받은 대상 fingerprint를 기억하고, 새 대상은 캐시가 있어도 서버를 거친다(오프라인이면 `secret_offline_unavailable`).

## 4. 로컬 캐시

- OS 저장소만(`DURUMARI.AgentSecretCache.v1`): macOS Keychain, Windows 자격 증명 관리자, Linux Secret Service. 평문 파일·대체 저장소 없음. 연결 ID로 묶음.
- Windows 자격 증명 크기(2,560바이트) 때문에 1,000자 단위 분할 + sha256 확인. 끊긴 쓰기는 미스로 처리.
- 무효화: 목록의 revision·policy_revision 불일치, `use_tool` 상실·이름 사라짐(캐시 삭제), 만료(서버 `cache_seconds` 기본 86,400초, 클라이언트 상한 7일).
- 오프라인(`project_delivery_unknown`·`project_unavailable` 또는 `--offline`): 만료 전이고 같은 대상에서 받은 값만.

## 5. CLI 기기 (폴더 연결 없이)

설계: Context 2de33c88, 이슈 #159. 서버 계약은 `backend/src/durumari/skills/cli_devices.py`.

- 이 컴퓨터가 CLI 기기이면 `secret run/env/put/list/info/status`는 폴더 연결 대신 기기 경로(`/api/v2/agent/cli-devices/**`)를 쓴다. 기기 키와 로그인은 OS 보관함 `DURUMARI.CliDevice.v1`에 서버 주소별로 둔다.
- 처음 쓸 때: CLI가 `127.0.0.1`의 임의 포트를 열고 브라우저를 `…/cli-devices/authorize`로 보낸다(공개키, PKCE 검증값의 해시, 포트). 사람이 본인 확인으로 승인하면 브라우저가 일회용 코드를 이 컴퓨터로 돌려주고, CLI가 코드 + 검증값 + 기기 키 서명으로 교환한다. 5분 안에 승인이 없으면 `device_approval_required`로 끝난다.
- 브라우저를 열 수 없으면(SSH, 화면 없는 Linux) 승인을 시작하지 않고 안내만 출력한다. 사람이 웹에서 만든 코드를 `durumari-mcp device add`에 입력한다. CLI가 보인 코드를 웹에 입력하는 방식은 없다.
- 공간: `--project <공간 ID>` → `.env.durumari`의 `# durumari-project: <공간 ID>` → 연결된 폴더의 공간 순서로 정한다.
- 연결 선택: `--project`를 주었거나 폴더 연결이 없으면 CLI 기기. 폴더 연결이 있고 이 컴퓨터가 이미 CLI 기기이면 CLI 기기. 그 밖에는 폴더 연결.
- 전달: 서명 본문에 공간 ID가 들어간다(`{"purpose":"deliver","request":{project_id, secrets, target}}`). 봉투는 `durumari-cli-device-v1` 도메인으로 봉인되고 사람·기기·공간에 묶인다. 등록(`put`)도 기기 키가 공간·이름·값의 sha256을 서명한다.
- 대상 지문: Git 원격이 있으면 저장소 기준(`git:` + 저장소 식별 해시)이라 워크트리와 클론이 같은 대상이다. 원격이 없으면 폴더 경로다.
- 폴더 연결에서 승인받은 대상: 같은 폴더에 폴더 연결이 있으면, 첫 사용 승인이 필요하다는 응답을 받았을 때 두 기기 키로 서명해 그 승인을 CLI 기기로 옮기고 한 번 다시 시도한다(`…/secret-devices/{id}/target-exports`).
- 로그인이 끝난 경우(비밀번호 변경, 90일 미사용): 다음 호출이 승인을 한 번 다시 받고 이어서 실행한다. 기기 키와 승인된 대상은 유지된다.
- 스킬 기기: 폴더 연결이 없거나 `--project <공간 ID>`를 주면 `project-device enroll|status|receive`와 `project-skills run|list`가 CLI 기기를 쓴다. 스킬 기기는 폴더 연결 대신 CLI 기기에 붙고(`/api/v2/agent/cli-devices/skill-devices`), 사람이 웹에서 승인하기 전에는 값이 나가지 않는 규칙과 버전·슬롯 규칙은 그대로다. 스킬 설치·가져오기·동기화는 Context를 읽는 연결이 맡는다.
- `durumari-mcp device status|add|forget`: 이 컴퓨터의 기기 상태, 코드로 추가, 로컬 키·로그인 삭제(서버의 기기는 웹에서 회수).

## 6. 한계

"Agent로부터 완전 격리"가 아니라 "두루마리 경로에서 값 비노출"이다(#30).

- 출력 가리기(`secret_redact.py`): `secret run`은 자식의 stdout·stderr에서 주입한 값을 `[REDACTED]`로 바꾼다. 대상은 원문, 앞뒤 공백을 뺀 값, base64(표준·URL-safe, 패딩 유무), URL 인코딩(대·소문자 hex, `+` 공백), JSON 문자열 이스케이프다. 여러 줄 값은 8자 이상인 각 줄도 가린다. 4자 미만 값은 가리지 않는다.
- 가리지 못하는 것: 자식이 값을 다른 모양으로 바꿔 내보내는 경우다(hex, 해시, 일부만 자르기, 거꾸로, 압축·암호화, 위 목록 밖의 인코딩). 자식이 파일·네트워크·다른 프로세스로 직접 쓰는 값도 가리지 못한다. 가리기는 사고로 찍히는 값을 막는 장치이지 악의적인 자식 명령을 막지 않는다.
- `.env`: `secret env`는 `recovery`·`runtime` 등급과 정책이 금지한 비밀값을 쓰지 않는다. 쓴 `.env`는 평문 파일이라 같은 사용자 권한의 Agent가 읽을 수 있다. 가능한 곳에서는 `secret run --template .env.durumari`를 쓴다.
- 로컬 캐시: Windows·Linux OS 저장소의 값은 같은 사용자 권한의 프로세스가 읽을 수 있다. 캐시 시간 0이면 저장하지 않는다.
- 사람의 원문 열람: 평시에는 막고, 보안 담당자의 비상 절차(재인증 + 사유 + 감사 기록)로만 연다(서버, PR #82).
- 두루마리가 값을 기기로 내려보내지 않고 대신 호출하는 방식은 없다. 이 방식은 #30에서 검토만 했다. 값이 기기에 닿지 않아야 하는 비밀값은 `secret run`·`.env` 대상으로 승인하지 않는다.
