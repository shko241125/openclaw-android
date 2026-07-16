# Gemma 4 E4B 온디바이스 미니멀 에이전트

`google/gemma-4-E4B-it`를 vLLM(Docker)으로 서빙하고, FastAPI 기반의 미니멀 ReAct 하네스로
bash 실행 / 파일 저장·읽기 / 신규 스킬 작성을 수행하는 온디바이스 에이전트 서버.

- 설계 배경, Gemma 4의 3대 약점(시스템 프롬프트 무시/컨텍스트 급락/도구 호출 회피) 대응 방식:
  [`docs/agent.md`](docs/agent.md)
- 스킬 작성 가이드: [`docs/skill.md`](docs/skill.md)
- L40S + MTP(speculative decoding) 설정 엄밀 검토: [`docs/mtp-l40s-review.md`](docs/mtp-l40s-review.md)
- (계획 단계) 스케줄링(cron) 스킬 작업 계획: [`docs/plan-cron-skill.ko.md`](docs/plan-cron-skill.ko.md)

## 빠른 시작

```bash
cd docker
cp .env.example .env
# .env를 열어 MODELS_DIR, HF_TOKEN 등을 실제 값으로 수정
# (HF_TOKEN을 대화/티켓 등에 평문으로 남긴 적이 있다면 반드시 재발급할 것)

docker compose -f docker-compose.yml up -d --build
curl -s http://localhost:8080/healthz
```

## API

```bash
curl -sS -X POST http://localhost:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"task":"현재 폴더 파일 목록을 보여줘","session_id":"demo-1","user_id":"default"}'
```

멀티턴 5턴 데모: `./scripts/multiturn_test.sh`

## 디렉터리 구조

```
gemma4-agent/
├── docker/                  docker-compose.yml, vLLM entrypoint, .env.example
├── agent/
│   ├── main.py               FastAPI 앱 (/chat, /healthz)
│   ├── config.py              환경변수 기반 설정
│   ├── core/
│   │   ├── harness.py         ReAct 루프, Gemma 4 대응 로직
│   │   ├── llm_client.py       vLLM OpenAI 호환 클라이언트 (턴 교대 강제 포함)
│   │   └── memory.py           파일시스템 기반 영구 메모리
│   ├── skills/
│   │   ├── bash_skill.py
│   │   ├── file_skill.py
│   │   ├── skill_creator.py
│   │   └── registry.py
│   └── mcp/
│       └── interface.py        MCP 인터페이스 스캐폴드(미연동)
├── docs/                     한국어 설계/리뷰 문서
└── scripts/multiturn_test.sh
```

## 로컬 개발(vLLM 없이 문법/임포트만 확인)

```bash
cd agent
pip install -r requirements.txt
python -m py_compile $(find . -name '*.py')
```

실제 채팅을 테스트하려면 vLLM 컨테이너(또는 `VLLM_BASE_URL`로 접근 가능한 OpenAI 호환 엔드포인트)가
필요하다.
