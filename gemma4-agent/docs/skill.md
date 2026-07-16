# 스킬(도구) 작성 가이드

## 1. 스킬 인터페이스 계약

모든 스킬은 아래 시그니처를 갖는 파이썬 함수 하나로 정의된다.

```python
def run(args: dict, body: str, ctx) -> str:
    """
    args: 액션 헤더 라인의 key=value 쌍 (예: ```tool:file_write path=a.py``` -> {"path": "a.py"})
    body: 코드블록 안의 본문 텍스트
    ctx:  agent.core.harness.SkillContext
          - ctx.memory: agent.core.memory.Memory (세션 워크스페이스/로그 접근)
          - ctx.max_output_chars: 오프로드 기준 길이
          - ctx.registry: agent.skills.registry.SkillRegistry (skill_create 전용)
    반환값은 반드시 문자열이며, 모델에게 그대로 "[도구 결과: <name>]\n<반환값>" 형태로 전달된다.
    """
```

예외를 던지면 하네스가 잡아서 `[오류] 도구 '<name>' 실행 중 예외 발생: ...` 문자열로 변환해
모델에게 넘긴다 — 즉 스킬 내부에서 굳이 try/except로 전부 감쌀 필요는 없다(파일시스템 경로
탈출처럼 **사용자에게 명확히 알려야 하는 오류**만 직접 잡아서 친절한 메시지로 반환하면 된다).

## 2. 내장 스킬 목록

| 이름 | 모듈 | 설명 |
|---|---|---|
| `bash` | `agent/skills/bash_skill.py` | 세션 워크스페이스(`memory/.../workspace/`)를 cwd로 쉘 명령 실행 |
| `file_write` | `agent/skills/file_skill.py` | 워크스페이스 상대경로에 파일 저장(덮어쓰기) |
| `file_read` | `agent/skills/file_skill.py` | 워크스페이스 상대경로 파일 읽기(길면 캡) |
| `skill_create` | `agent/skills/skill_creator.py` | 새 스킬을 즉석에서 작성/등록 |

레지스트리 조립: `agent/skills/registry.py: SkillRegistry`.

## 3. 새 스킬을 "코드로" 추가하는 방법 (개발자용)

1. `agent/skills/<name>_skill.py`를 만들고 `NAME = "<name>"`, `def run(args, body, ctx) -> str` 정의.
2. `agent/skills/registry.py`의 `_register_builtins()`에 한 줄 추가:
   `self.skills[<module>.NAME] = <module>.run`
3. `docs/agent.md`의 `TOOL_CATALOG_KO`(`agent/core/harness.py`)에 사용법을 추가해서 모델이
   존재를 알 수 있게 한다 — Gemma 4는 시스템 프롬프트를 무시하므로, 카탈로그에 없는 도구는
   모델이 사실상 쓰지 못한다고 가정할 것.

## 4. 모델이 "런타임에" 새 스킬을 만드는 방법 (`skill_create`)

```
```tool:skill_create name=disk_check
def run(args: dict, body: str, ctx) -> str:
    import shutil
    total, used, free = shutil.disk_usage("/")
    return f"total={total//1024//1024}MB used={used//1024//1024}MB free={free//1024//1024}MB"
```
```

동작 순서 (`agent/skills/skill_creator.py`):

1. `ALLOW_SKILL_CREATION` 확인(false면 즉시 거부).
2. `name`을 새니타이즈(영문/숫자/밑줄, 첫 글자 영문/밑줄, 최대 64자), 내장 스킬 이름과 충돌 검사.
3. `agent/skills/dynamic/<name>.py`로 저장(코드 안에 `def run(` 존재 여부만 최소 검증).
4. `SkillRegistry.load_module_file()`로 즉시 `importlib` 로드 → 실패하면 파일을 롤백(삭제)하고
   오류를 모델에게 반환 → 성공하면 그 즉시 같은 세션 안에서 `tool:<name>`으로 호출 가능.
5. 서버가 재시작돼도 `agent/skills/dynamic/*.py`에 저장된 스킬은 시작 시 자동으로 다시 로드된다
   (`SkillRegistry._load_existing_dynamic_skills`).

### 4.1 위험성 — 반드시 이해할 것

`skill_create`가 생성한 코드는 **다음 호출 시 서버 프로세스 안에서 그대로 import되어 실행**된다.
이는 `bash` 스킬과 동등하거나 그 이상의 임의 코드 실행 권한이다(예: 파이썬에서 직접
`subprocess`/`socket`/`os.remove` 등 무엇이든 가능 — 워크스페이스 경로 제한 같은 게 전혀 없다).

권장 운영 방식:

- 프로덕션에서는 기본적으로 `ALLOW_SKILL_CREATION=false`로 끄고, 필요할 때만 사람이 지켜보는
  환경에서 한시적으로 켠다.
- 켜두더라도, `agent/skills/dynamic/*.py`에 새 파일이 생기면 **사람이 diff를 리뷰**하고 문제가
  있으면 파일을 지우고 프로세스를 재시작하는 운영 절차를 두는 것을 권장한다(파일 기반이라
  리뷰/롤백이 쉬운 것이 이 설계의 장점이다 — autoresearch의 "diff가 리뷰 가능해야 한다"는
  최소 스코프 원칙과 동일한 이유).
- 컨테이너 자체를 비루트 유저(`agent.Dockerfile`에서 이미 `USER agent`로 실행), 최소 권한,
  워크스페이스 볼륨만 마운트하는 것으로 blast radius를 줄인다.

## 5. 워크스페이스 경로 규칙

`bash`/`file_write`/`file_read` 모두 `Memory.workspace_dir`(세션 전용) 기준으로 동작한다.
`file_*`는 `Memory.resolve_workspace_path()`로 `../` 탈출을 차단하지만, `bash`는 쉘을 그대로
실행하므로 `cd ..`나 절대경로로 워크스페이스 밖에 접근하는 것을 코드 레벨에서 막지 못한다
(§ `agent/skills/bash_skill.py` 상단 주석, `docs/agent.md` §8 참고). 진짜 격리가 필요하면
컨테이너 자체를 격리 단위로 삼을 것.
