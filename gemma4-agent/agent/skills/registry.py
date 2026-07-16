"""
스킬 레지스트리: 내장 스킬 + 동적으로 생성된 스킬(skill_create)을 하나의 dict로 관리한다.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Callable, Dict

from . import bash_skill, file_skill, skill_creator

logger = logging.getLogger("gemma4_agent.registry")

SkillFn = Callable[[dict, str, object], str]


class SkillLoadError(RuntimeError):
    pass


class SkillRegistry:
    def __init__(self, dynamic_dir: Path) -> None:
        self.dynamic_dir = Path(dynamic_dir)
        self.dynamic_dir.mkdir(parents=True, exist_ok=True)
        self.skills: Dict[str, SkillFn] = {}

        self._register_builtins()
        self._load_existing_dynamic_skills()

    def _register_builtins(self) -> None:
        self.skills[bash_skill.NAME] = bash_skill.run
        self.skills[file_skill.NAME_WRITE] = file_skill.write
        self.skills[file_skill.NAME_READ] = file_skill.read
        self.skills[skill_creator.NAME] = skill_creator.create

    def _load_existing_dynamic_skills(self) -> None:
        """서버 (재)시작 시 이전에 생성된 동적 스킬들을 복원."""
        for path in sorted(self.dynamic_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                self.load_module_file(path, expected_name=path.stem)
            except Exception:  # noqa: BLE001
                logger.exception("동적 스킬 로드 실패: %s (건너뜀)", path)

    def load_module_file(self, path: Path, expected_name: str) -> None:
        """단일 .py 파일을 모듈로 임포트하고 run()을 찾아 등록한다."""
        module_name = f"gemma4_agent_dynamic_skill_{expected_name}"
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise SkillLoadError(f"모듈 스펙을 생성할 수 없습니다: {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]

        run_fn = getattr(module, "run", None)
        if run_fn is None or not callable(run_fn):
            raise SkillLoadError(f"{path.name} 에 callable `run(args, body, ctx)` 가 없습니다.")

        self.skills[expected_name] = run_fn
        logger.info("동적 스킬 등록됨: %s (%s)", expected_name, path)
