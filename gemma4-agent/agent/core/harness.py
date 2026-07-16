"""
Gemma 4 E4B 대상 미니멀 ReAct 하네스.

설계 결정(사용자 확정안 반영):
    1. 행동 포맷 = 텍스트 코드블록 ReAct (minimal-agent 방식).
       네이티브 tool_call 토큰을 쓰지 않고 ```tool:<name> ...``` 코드블록을 정규식으로 파싱한다.
       -> 약한 모델에서 네이티브 토큰보다 안정적이고, 스트리밍/디버깅이 쉽다.
    2. 시스템 프롬프트 무시 문제 -> 지시문·툴 카탈로그를 매 user 턴에 주입한다(system role 미사용).
       전체 지시문(퓨샷 예제 포함)은 세션의 1턴, 그리고 REMINDER_EVERY_N_TURNS마다 재주입하고,
       그 사이 턴에는 축약된 리마인더만 넣어 컨텍스트 낭비를 줄인다.
    3. 컨텍스트 급락 문제 -> 긴 도구 출력은 MAX_OUTPUT_CHARS로 캡하고 나머지는
       memory/.../logs/ 로 오프로드(Memory.offload_if_long). 히스토리도 롤링 윈도우로 예산 트리밍.
    4. 다중턴 도구 호출 회피 문제 -> 퓨샷 프라이밍 + 액션 미검출 시 명시적 넛지.
       MAX_CONSECUTIVE_NUDGES 넘게 액션도 final도 없으면 마지막 텍스트를 final로 강제 종료(무한루프 방지).
    5. 연속 user 턴이 Gemma chat template의 교대 제약을 깨는 vLLM 400 버그
       -> llm_client.enforce_alternation()에서 인접 동일 role 메시지를 병합해 원천 차단.
"""
from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from .llm_client import ChatMessage, LLMBadRequestError, LLMError, VLLMClient
from .memory import Memory

logger = logging.getLogger("gemma4_agent.harness")

ACTION_RE = re.compile(r"```tool:(?P<name>[a-zA-Z_][\w]*)(?P<args>[^\n]*)\n(?P<body>.*?)```", re.DOTALL)
FINAL_RE = re.compile(r"```final\s*\n(?P<body>.*?)```", re.DOTALL)

TOOL_CATALOG_KO = """\
사용 가능한 도구 (반드시 아래 형식의 마크다운 코드블록으로만 호출하세요. 한 턴에 하나만 호출):

```tool:bash
<실행할 쉘 명령>
```

```tool:file_write path=<상대경로>
<파일에 쓸 전체 내용>
```

```tool:file_read path=<상대경로>
```

```tool:skill_create name=<새_스킬_이름>
<파이썬 코드. 반드시 def run(args: dict, body: str, ctx) -> str 함수를 정의할 것>
```

작업이 끝나서 사용자에게 최종 답변을 줄 준비가 되면, 다른 어떤 것도 출력하지 말고 아래 형식만 출력하세요:

```final
<최종 답변>
```
"""

FEWSHOT_KO = """\
예시:
사용자: "현재 폴더의 파일 목록을 보여줘"
모델:
```tool:bash
ls -la
```
(도구 결과가 주어지면, 이어서)
```final
현재 폴더에는 다음 파일들이 있습니다: ...
```
"""

FULL_INSTRUCTIONS = (
    "당신은 파일시스템과 쉘에 접근할 수 있는 온디바이스 에이전트입니다. "
    "반드시 한국어로 답하세요.\n\n" + TOOL_CATALOG_KO + "\n" + FEWSHOT_KO
)

SHORT_REMINDER = (
    "[리마인더] 도구가 필요하면 ```tool:bash```, ```tool:file_write path=...```, "
    "```tool:file_read path=...```, ```tool:skill_create name=...``` 코드블록을 사용하고, "
    "끝났으면 ```final``` 블록으로만 답하세요."
)

NUDGE_KO = (
    "[시스템 알림] 도구 호출도 최종 답변도 감지되지 않았습니다. "
    "작업을 계속하려면 ```tool:...``` 블록을 사용하고, 완료되었다면 ```final``` 블록으로 답하세요."
)


@dataclass
class AgentResult:
    final: str
    steps: List[dict] = field(default_factory=list)
    turn_index: int = 0
    error: Optional[str] = None


SkillFn = Callable[[dict, str, "SkillContext"], str]


@dataclass
class SkillContext:
    memory: Memory
    max_output_chars: int
    registry: object = None  # skills.registry.SkillRegistry (skill_create가 사용, 순환 임포트 방지 위해 object로 타이핑)


class ReactAgent:
    def __init__(
        self,
        llm: VLLMClient,
        skills: Dict[str, SkillFn],
        max_steps: int,
        max_output_chars: int,
        max_consecutive_nudges: int,
        reminder_every_n_turns: int,
        registry: object = None,
    ) -> None:
        self.llm = llm
        self.skills = skills
        self.max_steps = max_steps
        self.max_output_chars = max_output_chars
        self.max_consecutive_nudges = max_consecutive_nudges
        self.reminder_every_n_turns = reminder_every_n_turns
        self.registry = registry

    @staticmethod
    def _parse_args(arg_str: str) -> dict:
        args: dict = {}
        try:
            tokens = shlex.split(arg_str.strip())
        except ValueError:
            tokens = arg_str.strip().split()
        for tok in tokens:
            if "=" in tok:
                k, _, v = tok.partition("=")
                args[k] = v
        return args

    def _build_instruction_block(self, turn_index: int) -> str:
        """turn_index(1-indexed, 이번 턴 번호) 기준으로 전체 지시문 또는 축약 리마인더 선택."""
        if turn_index == 1 or (self.reminder_every_n_turns > 0 and turn_index % self.reminder_every_n_turns == 0):
            return FULL_INSTRUCTIONS
        return SHORT_REMINDER

    def run(self, task: str, memory: Memory, use_history: bool = True) -> AgentResult:
        turn_index = memory.turn_count() + 1
        instruction_block = self._build_instruction_block(turn_index)

        history_block = ""
        if use_history:
            # 첫 턴(turn_count()==0)에는 conversation.jsonl이 비어있으므로 자연히 ""가 반환된다.
            history_block = memory.render_recent_turns(limit=_RECENT_TURNS, budget_chars=_HISTORY_BUDGET)

        first_user_parts = [instruction_block]
        if history_block:
            first_user_parts.append("이전 대화 요약(참고용):\n" + history_block)
        first_user_parts.append(f"사용자 요청: {task}")

        messages: List[ChatMessage] = [ChatMessage("user", "\n\n".join(first_user_parts))]

        steps: List[dict] = []
        consecutive_nudges = 0

        for step_i in range(1, self.max_steps + 1):
            try:
                reply = self.llm.chat(messages)
            except LLMBadRequestError as e:
                logger.error("LLM 400 at step %d: %s", step_i, e)
                return AgentResult(
                    final="", steps=steps, turn_index=turn_index,
                    error=f"vLLM이 잘못된 요청(400)으로 거부했습니다: {e}",
                )
            except LLMError as e:
                logger.error("LLM error at step %d: %s", step_i, e)
                return AgentResult(
                    final="", steps=steps, turn_index=turn_index,
                    error=f"LLM 호출 실패: {e}",
                )

            messages.append(ChatMessage("assistant", reply))

            final_match = FINAL_RE.search(reply)
            if final_match:
                final_text = final_match.group("body").strip()
                steps.append({"type": "final", "text": final_text})
                memory.append_turn(task, final_text, {"steps": len(steps), "turn_index": turn_index})
                return AgentResult(final=final_text, steps=steps, turn_index=turn_index)

            action_match = ACTION_RE.search(reply)
            if not action_match:
                consecutive_nudges += 1
                steps.append({"type": "no_action", "text": reply})
                if consecutive_nudges > self.max_consecutive_nudges:
                    # 무한루프 방지: 모델의 마지막 발화를 최종 답변으로 강제 확정
                    fallback = reply.strip() or "작업을 완료하지 못했습니다."
                    memory.append_turn(task, fallback, {"steps": len(steps), "turn_index": turn_index, "forced": True})
                    return AgentResult(final=fallback, steps=steps, turn_index=turn_index)
                messages.append(ChatMessage("user", NUDGE_KO))
                continue

            consecutive_nudges = 0
            name = action_match.group("name")
            args = self._parse_args(action_match.group("args"))
            body = action_match.group("body")
            # 원본 body에서 마지막 개행 하나만 제거(들여쓰기/내용 보존)
            if body.endswith("\n"):
                body = body[:-1]

            skill_fn = self.skills.get(name)
            ctx = SkillContext(memory=memory, max_output_chars=self.max_output_chars, registry=self.registry)
            if skill_fn is None:
                result = f"[오류] 알 수 없는 도구 '{name}'. 사용 가능한 도구: {', '.join(self.skills)}"
            else:
                try:
                    result = skill_fn(args, body, ctx)
                except Exception as e:  # noqa: BLE001 - 스킬 실행 오류는 모델에게 그대로 피드백
                    logger.exception("skill '%s' failed", name)
                    result = f"[오류] 도구 '{name}' 실행 중 예외 발생: {e}"

            result = memory.offload_if_long(result, label=name, max_chars=self.max_output_chars)
            steps.append({"type": "action", "name": name, "args": args, "result": result})
            messages.append(ChatMessage("user", f"[도구 결과: {name}]\n{result}"))

        # max_steps 도달: 마지막 assistant 응답을 final로 사용
        last_text = ""
        for m in reversed(messages):
            if m.role == "assistant":
                last_text = m.content.strip()
                break
        fallback = last_text or "최대 스텝 수에 도달하여 작업을 종료합니다."
        memory.append_turn(task, fallback, {"steps": len(steps), "turn_index": turn_index, "forced": "max_steps"})
        return AgentResult(final=fallback, steps=steps, turn_index=turn_index)


# harness 인스턴스 생성 시 config에서 주입되지만, render_recent_turns 호출 시 기본값으로도 동작하도록
# 모듈 전역에 폴백 값을 둔다(Agent 팩토리에서 실제 설정으로 덮어씀).
_RECENT_TURNS = 6
_HISTORY_BUDGET = 4000


def configure_history_defaults(recent_turns: int, budget_chars: int) -> None:
    global _RECENT_TURNS, _HISTORY_BUDGET
    _RECENT_TURNS = recent_turns
    _HISTORY_BUDGET = budget_chars
