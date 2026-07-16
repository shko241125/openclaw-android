#!/usr/bin/env bash
# vLLM 서빙 커맨드를 환경변수로부터 조립하는 엔트리포인트.
# ENABLE_MTP=true 일 때만 --speculative-config 를 추가한다.
set -euo pipefail

MODEL_NAME="${MODEL_NAME:?MODEL_NAME env var is required (e.g. /models/gemma-4-E4B-it)}"

# vLLM 자체는 LLM_LOG_LEVEL을 모르므로 VLLM_LOGGING_LEVEL로 매핑한다.
case "$(echo "${LLM_LOG_LEVEL:-info}" | tr '[:upper:]' '[:lower:]')" in
  full|debug|verbose) export VLLM_LOGGING_LEVEL=DEBUG ;;
  warning|warn) export VLLM_LOGGING_LEVEL=WARNING ;;
  error) export VLLM_LOGGING_LEVEL=ERROR ;;
  *) export VLLM_LOGGING_LEVEL=INFO ;;
esac

# HF_TOKEN -> HUGGING_FACE_HUB_TOKEN 둘 다 세팅(로컬 경로만 쓰면 실제로는 필요 없음)
if [ -n "${HF_TOKEN:-}" ]; then
  export HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}"
fi

ARGS=(
  "${MODEL_NAME}"
  --host 0.0.0.0
  --port 8000
  --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION:-0.90}"
  --max-model-len "${MAX_MODEL_LEN:-8192}"
)

# KV 캐시 dtype: vLLM 버전에 따라 허용값이 다를 수 있음(auto/fp8/fp8_e4m3/fp8_e5m2 등).
# "float16" 같은 값이 설치된 vLLM 버전에서 실제로 유효한지 반드시 `vllm serve --help`로
# 사전 확인할 것 (docs/mtp-l40s-review.md 참고). 기본값은 안전한 auto.
if [ -n "${KV_CACHE_DTYPE:-}" ]; then
  ARGS+=(--kv-cache-dtype "${KV_CACHE_DTYPE}")
fi

if [ "${TENSOR_PARALLEL_SIZE:-1}" != "1" ]; then
  ARGS+=(--tensor-parallel-size "${TENSOR_PARALLEL_SIZE}")
fi

if [ "$(echo "${ENABLE_MTP:-false}" | tr '[:upper:]' '[:lower:]')" = "true" ]; then
  SPEC_ASSISTANT_MODEL="${SPEC_ASSISTANT_MODEL:?ENABLE_MTP=true requires SPEC_ASSISTANT_MODEL}"
  NUM_SPECULATIVE_TOKENS="${NUM_SPECULATIVE_TOKENS:-4}"
  SPEC_CONFIG=$(printf '{"method": "mtp", "model": "%s", "num_speculative_tokens": %s}' \
    "${SPEC_ASSISTANT_MODEL}" "${NUM_SPECULATIVE_TOKENS}")
  ARGS+=(--speculative-config "${SPEC_CONFIG}")
  echo "[vllm-entrypoint] MTP enabled: ${SPEC_CONFIG}"
else
  echo "[vllm-entrypoint] MTP disabled (ENABLE_MTP=${ENABLE_MTP:-false})"
fi

echo "[vllm-entrypoint] exec: vllm serve ${ARGS[*]}"
exec vllm serve "${ARGS[@]}"
