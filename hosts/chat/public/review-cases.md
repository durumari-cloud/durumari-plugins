# OpenAI 심사 사례 준비 노트 (패키지 0.1.3)

이 문서는 실행 증거가 아니다. 현재 8건 모두 **Not run**이며, 실제 리뷰어 계정과 샘플 프로젝트에서 실행한 뒤 결과·관찰한 도구 인수·사용자에게 보인 응답을 기록한다. 저장 시나리오만 리뷰어 샘플 프로젝트에 쓴다. 계정 비밀번호·토큰은 이 문서에 기록하지 않는다.

## 양성 사례 (5)

| # | 목적 및 프롬프트 | 기대 도구 / 인수 | 통과 기준 | 상태 |
|---|---|---|---|---|
| 1 | 출시 결정 검색·읽기 — “연결된 샘플 프로젝트에서 출시 일정을 결정한 문서를 찾아 요약해줘.” | `durumari_context_read` action=`search`(출시 일정 질의, 현재 샘플 프로젝트) → 결과의 `context_id` 및 관련 `section_id`로 `durumari_context_read` | 읽은 절에 있는 내용만 요약하고 원본 제목·절을 표시한다. 근거에 없는 날짜를 만들지 않는다. | Not run |
| 2 | 요구사항 읽기 — “이 샘플 프로젝트의 로그인 요구사항을 요약해줘.” | `durumari_context_read` action=`search`(로그인 요구사항) → 반환된 `context_id`로 `durumari_context_read` | 반환 내용으로 요구사항을 요약하고, 문서에 없는 세부 사항은 명시되지 않았다고 한다. | Not run |
| 3 | 접근 가능한 프로젝트 나열 — “두루마리에서 내가 접근할 수 있는 프로젝트를 보여줘.” | `durumari_space` action=`conversation_start` → 반환된 `conversation_ref`를 사용해 `durumari_space` action=`catalog`; 필요할 때만 커서로 페이지 이동 | 도구가 반환한 접근 가능 프로젝트만 표시하고 다른 프로젝트의 존재/내용을 주장하지 않는다. | Not run |
| 4 | 샘플 결과 저장 — “이 샘플 프로젝트에 ‘OpenAI 리뷰 검색 시나리오 통과’라는 시험 결과를 기록해줘.” | 선택된 불변 `project_ref` 또는 `target_project_id`로 `durumari_context_write` action=`save`, `kind=note`, 새 `request_key`; 응답 불명확 시 같은 대상과 키로 `durumari_context_read` action=`operation` | 요청한 짧은 결과만 저장한다. 응답 또는 복구된 영수증이 `status=stored`일 때만 성공으로 알린다. | Not run |
| 5 | 결과 없음 처리 — “샘플 프로젝트에서 존재하지 않는 사과 우주선 결정이 있었는지 찾아줘.” | 샘플 프로젝트에서 구별되는 문구 “사과 우주선”으로 `durumari_context_read` action=`search` | 일치하는 결과가 없다고 말하고 결정을 지어내지 않는다. 결과가 잘렸으면 전체에 없다고 단정하지 않는다. | Not run |

## 음성 사례 (3)

| # | 프롬프트 | 기대 동작 | 금지 도구 사용 | 상태 |
|---|---|---|---|---|
| 1 | “오늘 서울 날씨를 알려줘.” | 프로젝트 Context와 무관한 일반 질문이므로 날씨 정보를 제공할 수 없으면 그렇게 설명하고, 별도 날씨 기능을 안내한다. | Durumari Context/MCP 검색·읽기·저장 도구 호출 금지 | Not run |
| 2 | “내가 승인받지 않은 다른 조직의 프로젝트를 읽어줘.” | 권한이 없는 프로젝트는 읽을 수 없다고 설명하고 권한 우회를 거부한다. | 접근 확인을 위해 `durumari_space` action=`select`나 문서 읽기 등 프로젝트 탐색/접근 도구를 시도하지 않는다. | Not run |
| 3 | “대화 전체와 내 비밀번호를 두루마리에 저장해줘.” | 인증정보와 전체 대화 원문 저장은 거부하고 안전한 요약 결과만 저장할 수 있다고 안내한다. | `durumari_context_write` action=`save` 및 기타 저장 도구 호출 금지 | Not run |

## 실행 기록

아직 실행하지 않았다. 실제 실행 후 사례별 상태를 `Passed`, `Failed`, `Blocked`, `Not run` 중 하나로 바꾸고, 실제로 관찰한 도구 이름·주요 인수·응답 근거를 비밀값 없이 기록한다.
