"""
런타임 설정. 모두 환경변수로 오버라이드 가능 (.env -> docker-compose -> 프로세스 env).
"""
from __future__ import annotations

import os
from pathlib import Path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return int(v)


class Settings:
    # --- vLLM (OpenAI 호환) 엔드포인트 ---
    VLLM_BASE_URL: str = os.environ.get("VLLM_BASE_URL", "http://vllm:8000/v1")
    VLLM_MODEL: str = os.environ.get("VLLM_MODEL_NAME", "/models/gemma-4-E4B-it")
    VLLM_API_KEY: str = os.environ.get("VLLM_API_KEY", "not-needed")
    VLLM_TIMEOUT_S: float = float(os.environ.get("VLLM_TIMEOUT_S", "120"))
    VLLM_MAX_RETRIES: int = _int("VLLM_MAX_RETRIES", 3)
    LLM_TEMPERATURE: float = float(os.environ.get("LLM_TEMPERATURE", "0.3"))
    LLM_MAX_TOKENS: int = _int("LLM_MAX_TOKENS", 1024)

    # --- 영구 메모리 (파일시스템) ---
    MEMORY_ROOT: Path = Path(os.environ.get("MEMORY_ROOT", "/data/memory")).resolve()
    RECENT_TURNS: int = _int("RECENT_TURNS", 6)
    HISTORY_BUDGET_CHARS: int = _int("HISTORY_BUDGET_CHARS", 4000)

    # --- Gemma 4 약점 대응 파라미터 ---
    MAX_OUTPUT_CHARS: int = _int("MAX_OUTPUT_CHARS", 3000)  # 이 길이를 넘는 도구 출력은 logs/로 오프로드
    REMINDER_EVERY_N_TURNS: int = _int("REMINDER_EVERY_N_TURNS", 3)  # N턴마다 전체 지시문(퓨샷 포함) 재주입
    MAX_REACT_STEPS: int = _int("MAX_REACT_STEPS", 8)  # 턴 1회당 최대 ReAct 스텝(도구 호출) 수
    MAX_CONSECUTIVE_NUDGES: int = _int("MAX_CONSECUTIVE_NUDGES", 2)  # 액션 미검출 시 넛지 한도

    # --- 스킬 / 워크스페이스 ---
    ALLOW_SKILL_CREATION: bool = _bool("ALLOW_SKILL_CREATION", True)
    BASH_TIMEOUT_S: int = _int("BASH_TIMEOUT_S", 30)
    BASH_MAX_OUTPUT_CHARS: int = _int("BASH_MAX_OUTPUT_CHARS", 6000)

    # --- 서버 ---
    HOST: str = os.environ.get("AGENT_HOST", "0.0.0.0")
    PORT: int = _int("AGENT_PORT", 8080)


settings = Settings()
settings.MEMORY_ROOT.mkdir(parents=True, exist_ok=True)
