"""
파일시스템 기반 영구 메모리.

레이아웃:
    <MEMORY_ROOT>/users/<user_id>/sessions/<session_id>/
        conversation.jsonl   각 턴(task, final, meta)을 append-only로 기록
        logs/                MAX_OUTPUT_CHARS를 넘는 도구 출력의 오프로드 저장소
        workspace/           bash/file 스킬이 사용하는 세션 전용 작업 디렉터리

같은 session_id라도 user_id가 다르면 완전히 분리된 디렉터리를 사용한다(유저 간 격리).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class InvalidIdError(ValueError):
    pass


def sanitize_id(value: str, label: str = "id") -> str:
    """user_id/session_id 새니타이즈. 영숫자/-/_ 만 허용, 길이 1~128.

    경로 순회(.., /, 절대경로 등)를 원천 차단한다.
    """
    if not value or not isinstance(value, str):
        raise InvalidIdError(f"{label} must be a non-empty string")
    if not _ID_RE.match(value):
        raise InvalidIdError(
            f"{label} '{value}' is invalid: only [A-Za-z0-9_-], length 1-128 allowed"
        )
    return value


def _ensure_within(base: Path, target: Path) -> Path:
    base_r = base.resolve()
    target_r = target.resolve()
    if base_r != target_r and base_r not in target_r.parents:
        raise InvalidIdError(f"path escapes sandbox: {target_r} not under {base_r}")
    return target_r


@dataclass
class Memory:
    root: Path
    session_id: str
    user_id: str = "default"

    def __post_init__(self) -> None:
        self.user_id = sanitize_id(self.user_id, "user_id")
        self.session_id = sanitize_id(self.session_id, "session_id")
        self.root = Path(self.root).resolve()

        self.session_dir = _ensure_within(
            self.root, self.root / "users" / self.user_id / "sessions" / self.session_id
        )
        self.logs_dir = self.session_dir / "logs"
        self.workspace_dir = self.session_dir / "workspace"
        self.conversation_path = self.session_dir / "conversation.jsonl"

        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 대화 기록 ----------

    def turn_count(self) -> int:
        if not self.conversation_path.exists():
            return 0
        with self.conversation_path.open("r", encoding="utf-8") as f:
            return sum(1 for line in f if line.strip())

    def append_turn(self, task: str, final: str, meta: Optional[dict] = None) -> int:
        """턴 완료 시 (task, final)을 기록. 반환값은 새 turn_count (1-indexed)."""
        record = {
            "ts": time.time(),
            "task": task,
            "final": final,
            "meta": meta or {},
        }
        with self.conversation_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return self.turn_count()

    def render_recent_turns(self, limit: int, budget_chars: int) -> str:
        """최근 `limit`개 턴을 최신순으로 읽어 오래된 순으로 렌더링.

        budget_chars를 넘으면 오래된 턴부터 제거(트리밍)한다.
        기록이 없으면 빈 문자열을 반환한다(호출측은 이 경우 히스토리 블록을 생략해야 함).
        """
        if not self.conversation_path.exists() or limit <= 0:
            return ""

        lines = []
        with self.conversation_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    lines.append(line)
        if not lines:
            return ""

        recent = lines[-limit:]
        records = [json.loads(l) for l in recent]

        # 예산 내에 들어올 때까지 오래된 것부터 제거
        while records:
            blocks = []
            for i, r in enumerate(records, 1):
                blocks.append(f"[턴 {i}] 요청: {r['task']}\n[턴 {i}] 결과: {r['final']}")
            rendered = "\n\n".join(blocks)
            if len(rendered) <= budget_chars or len(records) == 1:
                return rendered
            records.pop(0)
        return ""

    # ---------- 긴 출력 오프로드 ----------

    def offload_if_long(self, text: str, label: str, max_chars: int) -> str:
        """text가 max_chars를 넘으면 logs/에 전체를 저장하고, 캡션+미리보기+경로를 반환.

        컨텍스트가 길어질수록 Gemma 4 성능이 급락하는 문제에 대응하기 위해
        긴 도구 출력은 컨텍스트에 그대로 넣지 않고 파일로 오프로드한다.
        """
        if len(text) <= max_chars:
            return text

        ts = time.strftime("%Y%m%d-%H%M%S")
        safe_label = re.sub(r"[^A-Za-z0-9_-]", "_", label)[:64] or "output"
        log_path = self.logs_dir / f"{ts}_{safe_label}.txt"
        log_path.write_text(text, encoding="utf-8")

        preview = text[:max_chars]
        rel = log_path.relative_to(self.session_dir)
        return (
            f"{preview}\n"
            f"\n[...출력이 {max_chars}자를 초과하여 생략됨. 전체 내용은 "
            f"세션 메모리의 '{rel}' 파일에 저장되었습니다. 필요하면 tool:file_read로 열람하세요.]"
        )

    # ---------- 워크스페이스 경로 검증 ----------

    def resolve_workspace_path(self, rel_path: str) -> Path:
        """워크스페이스 하위의 상대경로를 안전하게 절대경로로 변환(탈출 차단)."""
        if rel_path.startswith("/"):
            rel_path = rel_path.lstrip("/")
        candidate = (self.workspace_dir / rel_path)
        return _ensure_within(self.workspace_dir, candidate)
