# 스케줄링(cron) 스킬 추가 — 엄밀 검토 및 작업 계획

**본 문서는 계획서다. 아직 구현하지 않았다.** 아래 curl 시나리오를 검토한 결과를 바탕으로
설계와 리스크, 구현 순서를 정리했으며, §5의 미해결 질문에 답을 주면 바로 구현에 들어갈 수 있다.

## 1. 검토 대상 요청

```bash
curl -sS -X POST http://localhost:8080/chat -H 'Content-Type: application/json' -d '{
  "task":"한 시간마다 현재 디스크 용량을 확인하는 크론잡 스케줄을 작성해 줘. 작성 결과를 보고하고 바로 한번 실행해서 결과를 출력해 줘.",
  "session_id":"combined-1",
  "user_id":"default"
}'
```

이 요청은 스킬 카탈로그에 스케줄링 도구가 없으므로 **현재 구현으로는 실패한다**: 모델이 쓸 수
있는 도구는 `bash`/`file_write`/`file_read`/`skill_create`뿐이라, "한 시간마다 실행되는 것"을
표현할 방법이 없다(`bash`로 disk usage를 한 번 확인하는 것까지는 가능하지만, 그것을 "매시간
반복"시킬 수단이 없다 — `skill_create`로 새 스킬을 만들 수는 있어도, 새로 만든 스킬 역시
"호출되어야 실행되는 함수"일 뿐 스스로 스케줄에 맞춰 깨어나지 못한다).

요청은 세 가지를 원한다: (a) 반복 스케줄 등록, (b) 등록 결과 보고, (c) 등록과 별개로 지금 즉시
1회 실행해서 결과 확인. (c)는 "스케줄이 실제로 도는지 기다리지 않고 지금 검증하고 싶다"는 합리적
요구이며, 설계에 반드시 반영해야 한다.

## 2. 엄밀 검토: 진짜 시스템 크론탭 vs 인프로세스 스케줄러

### 2.1 진짜 crontab/cron 데몬 방식의 문제

- `agent.Dockerfile`은 **비루트 유저(`agent`, uid 1000)**로 실행되도록 이미 만들어져 있다
  (`docs/agent.md` §8의 보안 권고와 일치). 시스템 crontab(`crontab -e`)은 보통 루트 권한이나
  최소한 cron 데몬 자체의 실행 권한이 필요하고, 이미지에 `cron`/`supercronic` 같은 데몬을 추가로
  설치해야 한다.
- 컨테이너는 관례상 **프로세스 하나(PID 1)** 만 실행한다(`CMD ["uvicorn", ...]`). cron 데몬을
  같이 띄우려면 supervisor(예: `supervisord`, `s6-overlay`) 도입이 필요해 이미지/운영이 복잡해진다.
- crontab 항목은 컨테이너가 재생성(이미지 리빌드, `docker compose up --force-recreate` 등)되면
  **사라진다** — 볼륨에 crontab 파일 자체를 마운트해서 영속화해야 하는데, 이는 지금까지 만든
  "애플리케이션 레벨 파일시스템 메모리(`memory/`)" 모델과 별도의 영속화 경로가 하나 더 생기는
  것이라 일관성이 떨어진다.
- **결론**: 진짜 crontab 방식은 이 프로젝트의 최소주의(minimal-agent, autoresearch의 "최소
  스코프") 철학과 컨테이너 보안 모델(비루트, 단일 프로세스) 모두와 어긋난다. **권장하지 않음.**

### 2.2 권장안: 인프로세스(in-process) 스케줄러

FastAPI 앱(uvicorn) 프로세스 안에서 asyncio 백그라운드 태스크로 스케줄을 직접 관리한다.

- 새 의존성: `croniter`(cron 표현식 파싱, 매우 가볍고 데몬 불필요, 순수 파이썬)만 추가.
  APScheduler 같은 무거운 프레임워크는 이 프로젝트 규모에 비해 과하다고 판단(최소주의 원칙).
- 잡 정의는 기존 메모리 모델과 동일하게 **파일시스템에 JSON으로 영속화**한다:
  `<MEMORY_ROOT>/cron/jobs.json` — 앱 재시작 시 이 파일을 읽어 재등록.
- 실행 로그도 파일로: `<MEMORY_ROOT>/cron/logs/<job_id>/<timestamp>.txt`.
- FastAPI `lifespan`(startup)에서 백그라운드 태스크 하나를 띄우고, 예: 30~60초 간격으로 깨어나
  `croniter`로 "지금 실행해야 할 잡이 있는가"를 확인 후 실행한다(초 단위 정밀도가 필요 없는
  "시간당/일별" 스케줄에는 충분).

### 2.3 스코프: 전역인가, 유저별인가?

디스크 용량 확인처럼 **시스템 자체에 대한 잡**은 특정 대화 세션에 속한 것이 아니라 에이전트
인스턴스 전체에 대한 것이다. 따라서 잡 정의는 `session_id` 하위가 아니라
`<MEMORY_ROOT>/cron/jobs.json`에 **전역으로** 두되, 잡을 만든 `user_id`/`session_id`를
메타데이터로 남겨 "누가 만들었는지"는 추적 가능하게 한다(§5 질문 1 참고 — 유저별 완전 격리를
원하면 설계를 바꿔야 한다).

### 2.4 보안/안정성 리스크

| 리스크 | 대응(안) |
|---|---|
| 반복 실행되는 임의 bash 명령 = `skill_create`와 동급 이상의 권한 | 신규 플래그 `ALLOW_CRON_SKILL`(기본 false 권장)로 게이트. `bash_skill`의 DENYLIST를 재사용 |
| 모델이 잡을 무한정 생성해 리소스 고갈 | `MAX_CRON_JOBS`(예: 20) 상한, 초과 시 생성 거부 |
| uvicorn을 `--workers > 1`로 띄우면 워커마다 스케줄러가 떠서 잡이 중복 실행됨 | 문서화: 이 스킬을 쓰려면 **단일 워커**로만 운영(현재 docker-compose 구성은 이미 단일 프로세스이므로 문제 없음, 향후 스케일아웃 시 주의 필요) |
| 최소 간격보다 촘촘한 크론식(예: `* * * * *`, 매분)으로 서버에 부하 | `MIN_INTERVAL_SECONDS`(예: 60) 미만 간격은 생성 거부 |
| 앱 재시작 중 놓친 실행(catch-up) 처리 | 1차 구현에서는 "놓친 실행은 건너뛴다"로 단순화(at-most-once), 필요시 나중에 catch-up 옵션 추가 |
| 잡 실행 결과가 길 경우 컨텍스트/로그 비대화 | 기존 `Memory.offload_if_long` 패턴을 그대로 재사용해 로그 파일로 오프로드 |

## 3. 설계안 (구현 시 그대로 따를 스펙)

### 3.1 신규 모듈: `agent/skills/cron_skill.py`

새 액션 4개:

```
```tool:cron_create name=<job_name> schedule="0 * * * *"
<실행할 bash 명령>
```

```tool:cron_list
```

```tool:cron_remove name=<job_name>
```

```tool:cron_run_now name=<job_name>
```
```

- `cron_create`: `croniter`로 `schedule` 유효성 검사 → `jobs.json`에 append → 다음 실행 시각 계산해
  보고 텍스트 반환(예: "잡 'disk_check_hourly' 등록됨. 다음 실행: 2026-07-16 13:00 KST").
- `cron_run_now`: 스케줄과 무관하게 즉시 1회 실행하고 결과를 바로 반환 — 위 curl 시나리오의
  "바로 한번 실행해서 결과를 출력해 줘" 요구를 이 액션으로 충족한다.

### 3.2 신규 모듈: `agent/core/scheduler.py`

- `CronStore`: `jobs.json` 로드/저장(원자적 쓰기: 임시파일 후 rename).
- `CronRunner`: asyncio 태스크. tick마다 각 잡의 `croniter.get_next()`와 마지막 실행시각을 비교,
  실행 시각이 지났으면 `subprocess`로 명령 실행 → 결과를 `cron/logs/<job_id>/...`에 기록 →
  `last_run_at` 갱신.
- `agent/main.py`의 FastAPI `lifespan`에서 `CronRunner.start()`/`stop()` 연결.

### 3.3 설정 추가 (`agent/config.py`)

```
ALLOW_CRON_SKILL: bool = False   # 기본 비활성화(명시적 opt-in)
MAX_CRON_JOBS: int = 20
MIN_CRON_INTERVAL_SECONDS: int = 60
CRON_TICK_SECONDS: int = 30
```

### 3.4 위 curl 시나리오가 구현 후 실제로 동작하는 방식(시뮬레이션)

1. 모델이 `tool:cron_create name=disk_check_hourly schedule="0 * * * *"` + body `df -h /` 실행.
2. 스킬이 `jobs.json`에 저장하고 "매시 정각 실행되도록 등록했다"고 보고하는 텍스트를 반환.
3. 모델이 이어서 (지시문 예시에 따라) `tool:cron_run_now name=disk_check_hourly` 호출 →
   `df -h /` 결과가 바로 도구 결과로 돌아온다.
4. 모델이 두 결과를 종합해 `final` 블록으로 "매시간 디스크 용량을 확인하는 잡을 등록했고,
   지금 실행한 결과는 다음과 같습니다: ..." 형태로 보고.

## 4. 구현 작업 목록 (승인 시 순서대로 진행)

1. `croniter`를 `agent/requirements.txt`에 추가.
2. `agent/core/scheduler.py` 작성(CronStore, CronRunner).
3. `agent/skills/cron_skill.py` 작성(4개 액션 핸들러).
4. `agent/skills/registry.py`에 `ALLOW_CRON_SKILL`일 때만 조건부로 4개 액션 등록.
5. `agent/config.py`에 §3.3 설정 추가.
6. `agent/main.py`에 lifespan 훅으로 `CronRunner` 연결.
7. `agent/core/harness.py`의 `TOOL_CATALOG_KO`에 cron 액션 설명 추가(활성화된 경우에만 노출 —
   비활성 상태에서 카탈로그에 있으면 모델이 시도했다가 매번 거부당하는 노이즈가 생기므로,
   `ALLOW_CRON_SKILL=false`면 카탈로그 텍스트 자체에서 제외).
8. 테스트: 위 §3.4 시나리오를 실제 curl로 재현, `cron_run_now`로 즉시 실행 검증,
   `CRON_TICK_SECONDS`를 짧게(예: 5초) 설정한 통합 테스트 환경에서 실제 스케줄 실행도 검증.
9. `docs/agent.md`, `docs/skill.md`에 cron 스킬 섹션 추가.

## 5. 구현 전에 확인이 필요한 질문

1. **스코프**: 잡을 전역(§2.3)으로 둘지, 아니면 `user_id`별로 완전히 격리(`cron/users/<user_id>/jobs.json`)할지?
   — 이 프로젝트의 다른 리소스(메모리)는 유저별 격리가 원칙이었으므로, 일관성을 원하면 유저별
   격리로 변경할 수 있다. 다만 디스크 용량 확인처럼 "시스템 전역 정보"를 다루는 잡은 유저 개념이
   약하다는 점도 감안할 것.
2. **기본 활성화 여부**: `ALLOW_CRON_SKILL` 기본값을 `false`(안전, 명시적 opt-in)로 둘지,
   `true`(즉시 사용 가능)로 둘지?
3. **최대 잡 개수/최소 간격** 기본값(`MAX_CRON_JOBS=20`, `MIN_CRON_INTERVAL_SECONDS=60`)이
   실사용 목적에 적절한지?
4. 운영 환경에서 **uvicorn 워커 수**가 항상 1로 고정되는지(멀티 워커 스케일아웃 계획이 있다면
   스케줄러를 별도 프로세스로 분리하는 재설계가 필요).

위 질문에 답을 주시면 §4 작업 목록대로 바로 구현하겠습니다.
