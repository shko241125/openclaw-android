# L40S + Gemma 4 E4B MTP 설정 엄밀 검토

대상: 사용자가 확정한 아래 설정.

```
MTP => "./gemma-4-E4B-it, ./gemma-4-E4B-it-assistant"
GPU => L40S
ENABLE_MTP=true
MODELS_DIR=/home/personaai/workspace/projects
MODEL_NAME=/models/gemma-4-E4B-it
SPEC_ASSISTANT_MODEL=/models/gemma-4-E4B-it-assistant
LLM_LOG_LEVEL=full
KV_CACHE_DTYPE=float16
HF_TOKEN='hf_***' (대화에 노출됨)
docker compose -f docker/docker-compose.yml up -d
```

참고: `ai.google.dev/gemma/docs/core/prompt-formatting-gemma4`, `ai.google.dev/gemma/docs/mtp/overview`,
xbill999 Medium 글(L4 + Gemma4 QAT MTP)은 이번 세션에서 403(봇 차단)으로 직접 인용할 수 없었다.
아래 검토는 `vllm-project/recipes/Google/Gemma4.md`(정상 fetch됨)와 vLLM 스펙 디코딩 문서에 대한
일반 지식을 근거로 하며, **배포 전 반드시 실제 문서/설치된 vLLM 버전의 `--help`로 재확인**할 것을
전제로 한다. 아래에 확인이 필요한 항목을 모두 명시했다.

## 1. 즉시 보안 조치가 필요한 항목

- **`HF_TOKEN` 노출**: 실제 토큰 형식(`hf_...`)이 대화창에 그대로 입력되었다. 대화 로그/세션 기록에
  남을 수 있으므로 **이 토큰은 이미 유출된 것으로 간주하고 즉시 폐기(revoke) 후 재발급**해야 한다.
  커밋된 `.env.example`에는 플레이스홀더만 넣었고, 실제 `.env`는 `.gitignore`에 포함해 커밋되지
  않도록 했다.
- 로컬 경로(`/models/...`)로 서빙하는 한 서빙 시점에는 `HF_TOKEN`이 필요 없다(최초 모델 다운로드
  시에만 필요). 가능하면 모델을 미리 다운로드해 두고 서빙 컨테이너에는 토큰을 아예 넘기지 않는
  구성을 권장한다.

## 2. `--speculative-config` 스키마 확인 필요

vLLM MTP 문서 기준으로 `--speculative-config`는 JSON 문자열이며 최소 `model`, `num_speculative_tokens`
필드가 필요하다. Gemma 4 MTP(자체 draft head 내장 모델 계열)의 경우 `method` 필드를 명시적으로
`"mtp"`로 지정해야 하는 vLLM 버전과, 모델 아키텍처에서 자동으로 method를 추론하는 버전이 섞여 있을
수 있다(스펙 디코딩 방식이 eagle/ngram/medusa/mtp로 다양해지면서 vLLM 릴리스마다 스키마가 계속
바뀌어 왔다). 이 저장소의 `docker/vllm-entrypoint.sh`는 안전하게 **명시적으로 `"method": "mtp"`를
포함**시킨다:

```json
{"method": "mtp", "model": "/models/gemma-4-E4B-it-assistant", "num_speculative_tokens": 4}
```

**배포 전 확인 필수**: 고정하려는 `VLLM_IMAGE` 태그로 컨테이너를 띄운 뒤
`docker compose run --rm vllm vllm serve --help | grep -A3 speculative-config` 로 실제 스키마를
확인하고, 필요하면 `method` 필드 유무를 조정할 것.

## 3. `num_speculative_tokens=4`

`vllm-project/recipes/Google/Gemma4.md`에서 확인된 권장값과 일치한다(E4B assistant 모델은
"centroids masking"으로 lm_head 연산을 크게 줄여 draft 오버헤드가 낮으므로 4 토큰이 처리량/정확도
균형점이라는 설명). 그대로 사용 권장. 실제 배포 후에는 `num_speculative_tokens`를 2/4/6으로 바꿔가며
p50/p99 토큰당 지연시간을 벤치마크해 워크로드(짧은 답변 위주 vs 긴 코드 생성 위주)에 맞게 튜닝할 것.

## 4. `KV_CACHE_DTYPE=float16` — 값 유효성 확인 필요 (주의)

vLLM의 `--kv-cache-dtype` 플래그는 일반적으로 `auto | fp8 | fp8_e4m3 | fp8_e5m2` 같은 리터럴을
받는 경우가 많고, 모델 가중치 dtype(bf16/fp16)과 KV 캐시 dtype은 별개 개념이다. `"float16"`이라는
문자열이 설치된 vLLM 버전에서 그대로 허용되는지 **`vllm serve --help`로 반드시 확인**해야 한다.
만약 유효하지 않은 값이면 vLLM이 기동 시점에 즉시 실패(argparse 에러)하므로 다운타임으로 이어진다.

- L40S는 48GB VRAM으로 여유가 있는 편이라, 굳이 fp8 KV 캐시로 압축할 필요는 크지 않다.
- **권장**: 먼저 `KV_CACHE_DTYPE=auto`(모델 dtype 그대로 사용, 가장 안전)로 기동 테스트를 통과시킨
  뒤, 컨텍스트 길이를 늘리며 KV 캐시 메모리 압박이 실제로 발생할 때만 `fp8`류로 전환.
- 엔트리포인트 스크립트는 `KV_CACHE_DTYPE`이 비어있지 않을 때만 `--kv-cache-dtype`을 추가하므로,
  값이 유효하지 않다고 확인되면 `.env`에서 `KV_CACHE_DTYPE=auto`로 즉시 되돌릴 수 있다.

## 5. `LLM_LOG_LEVEL=full` — vLLM 표준 env var 아님

vLLM이 실제로 읽는 로그 레벨 환경변수는 `VLLM_LOGGING_LEVEL`(`DEBUG|INFO|WARNING|ERROR`)이다.
`LLM_LOG_LEVEL=full`은 vLLM이 인식하는 값이 아니므로 그대로 넘기면 아무 효과가 없다.
`docker/vllm-entrypoint.sh`에서 `LLM_LOG_LEVEL=full|debug|verbose` -> `VLLM_LOGGING_LEVEL=DEBUG`로
매핑하도록 처리했다. `full`이 실제로 "모든 요청/응답 페이로드까지 로깅"을 의미했다면, 이는 vLLM
DEBUG 레벨로도 완전히 커버되지 않을 수 있어(요청 바디 로깅은 별도 옵션/미들웨어가 필요할 수 있음),
그런 상세 로깅이 꼭 필요하면 agent 쪽(FastAPI)에서 vLLM으로 보내는 요청/응답을 직접 로깅하는 편이
더 확실하다(agent/core/llm_client.py에 logger.debug 추가로 확장 가능).

## 6. L40S 하드웨어 특성과 이 구성의 정합성

- **VRAM**: L40S는 48GB GDDR6(ECC). Gemma 4 E4B(명명 규칙상 Gemma 3n의 "Effective-4B"와 유사하게,
  실제 디스크상 파라미터 수는 표기된 "4B"보다 클 수 있음 — per-layer embedding 등으로 유효 활성
  파라미터만 4B 수준으로 줄인 구조일 가능성이 높음)와 이보다 작은 assistant/draft 모델을 bf16으로
  동시에 얹어도 48GB 안에서 여유가 크다. `--gpu-memory-utilization 0.90`은 표준적인 값이며 KV 캐시
  여유 공간을 위해 무리 없다.
- **NVLink 없음**: L40S는 NVLink를 지원하지 않고 PCIe(4.0 x16)로만 통신한다. 지금 구성은
  `TENSOR_PARALLEL_SIZE=1`(GPU 1장)이므로 문제 없다. **향후 GPU를 늘려 TP>1로 확장할 계획이면**,
  PCIe 전용 인터커넥트에서는 텐서 병렬 통신 오버헤드가 NVLink 대비 커서 스케일링 효율이 떨어질 수
  있음을 감안해야 한다(멀티 L40S보다는 L40S 1장 + 양자화, 혹은 NVLink가 있는 GPU로의 이전을 고려).
- **Ada Lovelace(FP8 텐서 코어)**: L40S는 FP8을 하드웨어 가속하므로, 향후 KV 캐시나 가중치를 FP8로
  옮길 여지는 있다(단, 위 4번 항목의 스키마 확인이 선행되어야 함).
- **shm_size**: vLLM은 NCCL/멀티프로세싱을 위해 충분한 `/dev/shm`이 필요하다. `docker-compose.yml`에
  `shm_size: 16gb`를 명시했다(기본 Docker 64MB로는 기동 중 NCCL 오류가 날 수 있음).

## 7. `MAX_MODEL_LEN=8192`

vLLM 레시피 기본값과 동일. Gemma 4의 "컨텍스트가 길어질수록 성능이 급락한다"는 사용자 관찰과도
정합적인 보수적 선택이다 — 모델 자체의 최대 지원 컨텍스트가 훨씬 길더라도, 실사용 품질이 급격히
나빠지는 구간까지 컨텍스트를 채우는 것은 무의미하다. 에이전트 하네스(`agent/core/harness.py`,
`agent/core/memory.py`)도 이 철학에 맞춰 히스토리를 6턴/4000자로 강하게 트리밍하고 긴 도구 출력은
파일로 오프로드하도록 만들었다(§ agent.md 참고).

## 8. 헬스체크 / 기동 시간

MTP를 켜면 draft 모델 로딩이 추가되어 콜드 스타트가 길어진다. `docker-compose.yml`의 헬스체크
`start_period`를 300초로 넉넉히 잡았다 — 실제 로딩 시간을 측정한 뒤 필요하면 조정할 것.

## 9. 종합 결론

| 항목 | 판정 | 비고 |
|---|---|---|
| MODEL_NAME / SPEC_ASSISTANT_MODEL 경로 구조 | 적절 | 로컬 마운트 경로 규약과 일치 |
| ENABLE_MTP 토글 | 적절 | entrypoint에서 조건부 분기 구현 |
| num_speculative_tokens=4 | 적절 | 레시피 권장값과 일치 |
| method: mtp 명시 | **추가 필요(반영함)** | 원 요청엔 없었으나 안전하게 명시 |
| KV_CACHE_DTYPE=float16 | **확인 필요** | vLLM 버전별 유효 리터럴 재확인, 우선 auto 권장 |
| LLM_LOG_LEVEL=full | **비표준, 매핑 처리함** | VLLM_LOGGING_LEVEL=DEBUG로 변환 |
| HF_TOKEN 평문 노출 | **보안 조치 필요** | 즉시 폐기/재발급, .env.example엔 placeholder만 |
| gpu-memory-utilization=0.90 | 적절 | L40S 48GB 기준 여유 있음 |
| shm_size | **추가함(16gb)** | 원 요청엔 없었음, NCCL 안정성 위해 필요 |
| TENSOR_PARALLEL_SIZE=1 | 적절 | 단일 L40S, NVLink 미지원과도 정합 |
