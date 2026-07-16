"""
파일 저장/수정/읽기 스킬. 모든 경로는 세션 워크스페이스(memory/.../workspace/) 기준 상대경로이며,
Memory.resolve_workspace_path()가 경로 탈출(../, 절대경로 등)을 차단한다.
"""
from __future__ import annotations

from ..config import settings
from ..core.memory import InvalidIdError

NAME_WRITE = "file_write"
NAME_READ = "file_read"


def write(args: dict, body: str, ctx) -> str:
    rel_path = args.get("path")
    if not rel_path:
        return "[오류] path 인자가 필요합니다. 예: ```tool:file_write path=test/hello.py```"
    try:
        target = ctx.memory.resolve_workspace_path(rel_path)
    except InvalidIdError as e:
        return f"[거부됨] 잘못된 경로: {e}"

    target.parent.mkdir(parents=True, exist_ok=True)
    content = body
    if not content.endswith("\n"):
        content += "\n"
    target.write_text(content, encoding="utf-8")
    return f"파일을 저장했습니다: {rel_path} ({len(content)} bytes)"


def read(args: dict, body: str, ctx) -> str:
    rel_path = args.get("path")
    if not rel_path:
        return "[오류] path 인자가 필요합니다. 예: ```tool:file_read path=test/hello.py```"
    try:
        target = ctx.memory.resolve_workspace_path(rel_path)
    except InvalidIdError as e:
        return f"[거부됨] 잘못된 경로: {e}"

    if not target.exists():
        return f"[오류] 파일이 존재하지 않습니다: {rel_path}"
    if not target.is_file():
        return f"[오류] 파일이 아닙니다: {rel_path}"

    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > settings.MAX_OUTPUT_CHARS:
        text = text[: settings.MAX_OUTPUT_CHARS] + "\n[...내용 일부 생략...]"
    return f"--- {rel_path} ---\n{text}"
