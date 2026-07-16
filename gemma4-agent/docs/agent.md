# Gemma 4 E4B 온디바이스 미니멀 에이전트 — 하네스 설계 문서

## 1. 왜 이런 구조인가

참고한 자료들의 공통된 결론:

- **minimal-agent (50줄 프로토타입)**: LM 호출 → 응답에서 ` ```bash-action ` 코드블록을 정규식으로
  파싱 → subprocess 실행 → 결과를 메시지에 append하는 루프만으로도 충분히 동작하는 에이전트를
  만들 수 있다. 복잡한 프레임워크 없이도 핵심은 "파싱 가능한 행동 포맷 + 실행 + 피드백"이다.
- **Lilian Weng, harness (2026)**: 컨텍스트를 계속 늘리는 대신 상태를 파일시스템에 외부화하라.
  프롬프트는 "점점 길어지는 문자열"이 아니라 "진화하는 playbook"으로 다뤄야 하며, 로그는 휘발성
  컨텍스트가 아니라 영구 아티팩트로 저장해야 한다.
- **karpathy/autoresearch**: `program.md` 같은 마크다운 지시서로 스킬을 정의하고, 에이전트가 건드릴
  수 있는 범위를 최소화(scope)해 diff를 리뷰 가능한 크기로 유지한다.

이 저장소는 위 원칙들을 Gemma 4 E4B라는 **약한(작은) 모델**에 맞게 구체화한 것이다.

## 2. Gemma 4의 3대 약점과 대응

| 문제 | 대응 | 구현 위치 |
|---|---|---|
| ① 시스템 프롬프트를 사실상 무시함 | system role을 아예 쓰지 않는다. 지시문·툴 카탈로그를 **매 user 턴**에 주입하고, 전체 지시문(퓨샷 포함)은 1턴째와 `REMINDER_EVERY_N_TURNS`마다 재주입, 그 사이엔 축약 리마인더만 삽입 | `agent/core/harness.py: _build_instruction_block` |
| ② 컨텍스트가 채워질수록 성능 급락 | 긴 도구 출력은 `MAX_OUTPUT_CHARS`(기본 3000자)로 캡하고 초과분은 `memory/.../logs/`로 오프로드. 히스토리는 최근 `RECENT_TURNS`개 턴만, 그마저도 `HISTORY_BUDGET_CHARS` 예산 내로 오래된 것부터 트리밍 | `agent/core/memory.py: offload_if_long, render_recent_turns` |
| ③ 다중턴일수록 도구 호출을 회피함 | 퓨샷 예제로 "도구 호출 → 결과 → final" 패턴을 프라이밍. 응답에서 액션도 final도 감지되지 않으면 명시적 넛지(nudge) 메시지를 보내 재요청. `MAX_CONSECUTIVE_NUDGES`를 넘으면 마지막 발화를 최종 답변으로 강제 확정해 무한루프 방지 | `agent/core/harness.py: run()` 내 `no_action` 분기 |
| (리뷰 중 발견한 실제 버그) 연속 user 턴이 Gemma chat template의 교대 제약을 깨서 vLLM이 400을 반환 | 전송 직전 인접한 동일 role 메시지를 자동 병합해 항상 user/assistant가 교대되도록 강제. 400은 재시도해도 소용없으므로 즉시 상위로 명확한 에러를 전달(무한 재시도 방지) | `agent/core/llm_client.py: enforce_alternation`, `LLMBadRequestError` |

## 3. 행동(액션) 포맷 — 텍스트 코드블록 ReAct

네이티브 `tool_call` 토큰을 쓰지 않는다(약한 모델에서 덜 안정적이고, 실제 Gemma 4 특수 토큰 스펙을
이번 세션에서 원문으로 재확인하지 못했기 때문 — `docs/mtp-l40s-review.md` 상단 참고). 대신
minimal-agent 방식을 그대로 채택:

```
```tool:bash
ls -la
```
```

```
```tool:file_write path=test/hello.py
print("hello world")
```
```

```
```tool:file_read path=test/hello.py
```
```

```
```tool:skill_create name=disk_check
def run(args: dict, body: str, ctx) -> str:
    ...
```
```

최종 답변:

```
```final
여기 결과입니다 ...
```
```

파싱은 `agent/core/harness.py`의 `ACTION_RE`/`FINAL_RE` 정규식이 담당하며, 한 스텝에 액션 하나만
실행한다(스트리밍/디버깅이 쉬운 것이 이 포맷을 고른 핵심 이유).

## 4. 메모리 레이아웃 (파일시스템 기반 영구 메모리)

```
<MEMORY_ROOT>/users/<user_id>/sessions/<session_id>/
    conversation.jsonl   # 턴별 {ts, task, final, meta} append-only 기록
    logs/                # MAX_OUTPUT_CHARS 초과 도구 출력 오프로드
    workspace/           # bash/file 스킬이 실제로 읽고 쓰는 세션 전용 디렉터리
```

- `user_id`, `session_id`는 `[A-Za-z0-9_-]`만 허용하도록 새니타이즈되어 경로 순회(`../`, 절대경로
  주입)를 막는다(`agent/core/memory.py: sanitize_id`).
- **같은 `session_id`라도 `user_id`가 다르면 완전히 다른 디렉터리**를 사용하므로 유저 간 데이터가
  절대 섞이지 않는다.
- `use_history=false`로 호출하면 `render_recent_turns`가 호출되지 않아 이전 턴이 프롬프트에 전혀
  포함되지 않는다(그래도 `append_turn`으로 기록 자체는 남는다 — "기록은 하되 이번 턴엔 참고하지
  않음"을 원하면 이 방식이 맞다. 기록조차 원치 않으면 별도 파라미터가 필요하며 현재는 미구현).

## 5. API

`POST /chat`

```json
{
  "task": "test 폴더에 hello world를 출력하는 hello.py를 만들고 실행해서 결과를 보여줘",
  "session_id": "combined-1",
  "user_id": "default",
  "use_history": true,
  "debug": false
}
```

응답:

```json
{
  "final": "...",
  "turn_index": 1,
  "session_id": "combined-1",
  "user_id": "default",
  "steps": null,
  "error": null
}
```

`debug=true`면 `steps`에 이번 턴에서 실행된 모든 ReAct 스텝(액션/도구결과/최종답변)이 담긴다.

멀티턴은 **같은 `session_id`(+`user_id`)로 `/chat`을 순차 호출**하는 구조다. 각 호출은 동기적으로
전체 ReAct 루프(최대 `MAX_REACT_STEPS`번의 vLLM 호출)를 끝까지 실행한 뒤 응답하므로, 클라이언트는
이전 응답을 받은 뒤 다음 턴을 보내야 한다(`scripts/multiturn_test.sh` 참고).

## 6. 스킬(도구)

`docs/skill.md` 참고. 내장 스킬: `bash`, `file_write`, `file_read`, `skill_create`.

## 7. MCP

`agent/mcp/interface.py`는 **인터페이스 스캐폴드만** 제공한다(사용자 확정 설계: "MCP는 인터페이스만
스캐폴드"). 하네스에 실제로 연결되어 있지 않으며, 나중에 외부 MCP 서버를 붙이고 싶을 때
`MCPClientInterface`를 구현하고 `SkillRegistry.skills`에 어댑터로 등록하면 된다.

## 8. 알려진 한계

- `bash` 스킬은 진짜 샌드박스가 아니다(§ `agent/skills/bash_skill.py` 상단 주석 참고). 격리는
  agent 컨테이너 경계(비루트 유저, 최소 마운트)에서 확보해야 한다.
- `skill_create`는 사실상 임의 코드 실행 권한을 부여한다. 프로덕션에서는
  `ALLOW_SKILL_CREATION=false`로 기본 비활성화하고 사람 리뷰 게이트를 두는 것을 권장한다.
- 동시성: 현재는 요청마다 동기적으로 전체 루프를 처리한다. 같은 `session_id`로 동시에 여러 요청이
  들어오는 경우에 대한 락(lock)은 아직 없다 — `conversation.jsonl`에 대한 동시 append가 발생하면
  경쟁 상태(race condition)가 생길 수 있으므로, 프로덕션에서는 세션별 파일 락 추가를 권장한다.
