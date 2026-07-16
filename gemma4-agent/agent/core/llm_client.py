"""
vLLM(OpenAI 호환 /v1/chat/completions) 클라이언트.

Gemma 4 관련 실전 버그 대응:
    같은 role의 메시지가 연속으로 붙으면(예: user, user) Gemma의 chat template이
    strict alternation(user/model 교대)을 assert하는 경우가 있어 vLLM이 400을 반환한다.
    (하네스가 시스템 프롬프트를 쓰지 않고 지시문·리마인더·툴 결과를 모두 "user" 턴으로
    주입하기 때문에 이 문제가 특히 잘 발생한다.)
    -> 전송 직전에 인접한 동일 role 메시지를 하나로 병합해 항상 교대가 유지되도록 강제한다.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import List

import httpx

logger = logging.getLogger("gemma4_agent.llm_client")


class LLMError(RuntimeError):
    pass


class LLMBadRequestError(LLMError):
    """vLLM이 400을 반환한 경우(예: chat template 위반). 재시도해도 소용없는 경우가 많다."""


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant"
    content: str


def enforce_alternation(messages: List[ChatMessage]) -> List[ChatMessage]:
    """인접한 동일 role 메시지를 병합해 user/assistant가 항상 교대되도록 만든다."""
    if not messages:
        return []
    merged: List[ChatMessage] = [ChatMessage(messages[0].role, messages[0].content)]
    for m in messages[1:]:
        if m.role == merged[-1].role:
            merged[-1] = ChatMessage(
                merged[-1].role, merged[-1].content + "\n\n" + m.content
            )
        else:
            merged.append(ChatMessage(m.role, m.content))
    return merged


class VLLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "not-needed",
        timeout_s: float = 120.0,
        max_retries: int = 3,
        temperature: float = 0.3,
        max_tokens: int = 1024,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_tokens = max_tokens

    def chat(self, messages: List[ChatMessage]) -> str:
        safe_messages = enforce_alternation(messages)
        if not safe_messages or safe_messages[0].role != "user":
            raise LLMError("첫 메시지는 반드시 user role이어야 합니다 (system role 미사용)")

        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in safe_messages],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout_s) as client:
                    resp = client.post(
                        f"{self.base_url}/chat/completions", json=payload, headers=headers
                    )
                if resp.status_code == 400:
                    # chat template/입력 검증 실패. 재시도해도 동일하게 실패할 확률이 높으므로
                    # 즉시 명확한 예외로 올려 상위(harness)가 사용자에게 알릴 수 있게 한다.
                    raise LLMBadRequestError(
                        f"vLLM 400 Bad Request (chat template 위반 가능성): {resp.text[:500]}"
                    )
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
            except LLMBadRequestError:
                raise
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                last_exc = e
                logger.warning(
                    "vLLM 호출 실패 (attempt %d/%d): %s", attempt, self.max_retries, e
                )
                if attempt < self.max_retries:
                    time.sleep(min(2 ** attempt, 10))
                continue
        raise LLMError(f"vLLM 호출이 {self.max_retries}회 재시도 후에도 실패했습니다: {last_exc}")
