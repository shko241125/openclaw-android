"""
bash 스킬: 세션 워크스페이스(memory/.../workspace/) 안에서 쉘 명령을 실행한다.

주의(중요, docs/agent.md 참고):
    이 스킬은 "샌드박스"가 아니다. subprocess로 실제 쉘을 실행하며, cwd만 세션 워크스페이스로
    고정할 뿐 커널 수준 격리는 없다(예: `cd /`, 심볼릭 링크 등으로 워크스페이스를 벗어날 수 있음).
    진짜 격리는 agent 컨테이너 자체의 경계(비루트 유저, 최소 권한, 워크스페이스 볼륨만 마운트)에서
    확보해야 한다. 아래 DENYLIST는 명백히 파괴적인 패턴에 대한 최소한의 보조 방어선일 뿐이다.
"""
from __future__ import annotations

import subprocess

from ..config import settings

_DENYLIST_SUBSTRINGS = (
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    ":(){:|:&};:",  # fork bomb
    "dd if=/dev/zero",
    "dd if=/dev/random",
)

NAME = "bash"


def run(args: dict, body: str, ctx) -> str:
    cmd = body.strip()
    if not cmd:
        return "[오류] 실행할 명령이 비어 있습니다."

    lowered = cmd.lower()
    for pattern in _DENYLIST_SUBSTRINGS:
        if pattern in lowered:
            return f"[거부됨] 명백히 파괴적인 패턴이 감지되어 실행을 거부했습니다: '{pattern}'"

    workspace = ctx.memory.workspace_dir
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd],
            cwd=str(workspace),
            timeout=settings.BASH_TIMEOUT_S,
            capture_output=True,
            text=True,
        )
    except subprocess.TimeoutExpired:
        return f"[오류] 명령이 {settings.BASH_TIMEOUT_S}초 내에 끝나지 않아 종료되었습니다."
    except Exception as e:  # noqa: BLE001
        return f"[오류] 명령 실행 실패: {e}"

    output = f"$ {cmd}\n(exit={proc.returncode})\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    if len(output) > settings.BASH_MAX_OUTPUT_CHARS:
        output = output[: settings.BASH_MAX_OUTPUT_CHARS] + "\n[...출력 일부 생략...]"
    return output
