"""
FastAPI 진입점. POST /chat 하나로 세션 기반 멀티턴 ReAct 에이전트를 노출한다.

동시성 노트: 각 /chat 호출은 동기적으로 ReAct 루프 전체(최대 MAX_REACT_STEPS번의 vLLM 호출)를
끝까지 실행한 뒤 응답한다. 같은 session_id로의 멀티턴은 클라이언트가 이전 호출의 응답을 받은
뒤 다음 호출을 순차적으로 보내는 것을 전제로 한다(스크립트 예시: scripts/multiturn_test.sh).
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .config import settings
from .core.harness import ReactAgent, configure_history_defaults
from .core.llm_client import VLLMClient
from .core.memory import InvalidIdError, Memory
from .skills.registry import SkillRegistry

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("gemma4_agent.main")

app = FastAPI(title="Gemma4 On-Device Minimal Agent")

configure_history_defaults(settings.RECENT_TURNS, settings.HISTORY_BUDGET_CHARS)

_llm = VLLMClient(
    base_url=settings.VLLM_BASE_URL,
    model=settings.VLLM_MODEL,
    api_key=settings.VLLM_API_KEY,
    timeout_s=settings.VLLM_TIMEOUT_S,
    max_retries=settings.VLLM_MAX_RETRIES,
    temperature=settings.LLM_TEMPERATURE,
    max_tokens=settings.LLM_MAX_TOKENS,
)

_registry = SkillRegistry(dynamic_dir=settings.MEMORY_ROOT / "skills" / "dynamic")

_agent = ReactAgent(
    llm=_llm,
    skills=_registry.skills,
    max_steps=settings.MAX_REACT_STEPS,
    max_output_chars=settings.MAX_OUTPUT_CHARS,
    max_consecutive_nudges=settings.MAX_CONSECUTIVE_NUDGES,
    reminder_every_n_turns=settings.REMINDER_EVERY_N_TURNS,
    registry=_registry,
)


class ChatRequest(BaseModel):
    task: str = Field(..., min_length=1)
    session_id: str = Field(..., min_length=1)
    user_id: str = Field(default="default")
    use_history: bool = Field(default=True)
    debug: bool = Field(default=False, description="true면 응답에 스텝별 트레이스를 포함")


class ChatResponse(BaseModel):
    final: str
    turn_index: int
    session_id: str
    user_id: str
    steps: list | None = None
    error: str | None = None


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    try:
        memory = Memory(root=settings.MEMORY_ROOT, session_id=req.session_id, user_id=req.user_id)
    except InvalidIdError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    result = _agent.run(task=req.task, memory=memory, use_history=req.use_history)

    if result.error:
        # 부분 실패도 200으로 반환하되 error 필드를 채운다(클라이언트가 최종/에러 둘 다 볼 수 있게).
        logger.warning("session=%s user=%s error=%s", req.session_id, req.user_id, result.error)

    return ChatResponse(
        final=result.final,
        turn_index=result.turn_index,
        session_id=req.session_id,
        user_id=req.user_id,
        steps=result.steps if req.debug else None,
        error=result.error,
    )
