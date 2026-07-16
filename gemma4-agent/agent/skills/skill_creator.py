"""
skill_create 스킬: 모델이 새로운 도구(스킬)를 직접 작성할 수 있게 한다.

경고(반드시 읽을 것, docs/skill.md 참고):
    이 스킬은 "모델이 생성한 파이썬 코드를 그대로 import해서 실행"하는 것과 동일한 수준의
    코드 실행 권한을 부여한다. 사실상 bash 스킬과 동등하거나 그 이상으로 위험할 수 있다.
    프로덕션에서는 ALLOW_SKILL_CREATION=false로 기본 비활성화하고, 생성된 스킬 파일을
    사람이 리뷰한 뒤 배포하는 게이트를 두는 것을 권장한다(agent/config.py 참고).

동작:
    1. 이름을 새니타이즈(영숫자/밑줄만, 최대 64자)한다.
    2. agent/skills/dynamic/<name>.py 로 저장한다(기존 내장 스킬 이름과 충돌 시 거부).
    3. 저장된 모듈을 즉시 importlib로 로드해 `run(args, body, ctx) -> str` 를 찾고
       실행 중인 registry에 등록한다(다음 스텝부터 바로 tool:<name> 으로 호출 가능).
"""
from __future__ import annotations

import importlib.util
import re
import textwrap

from ..config import settings

NAME = "skill_create"

_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")

_RESERVED = {"bash", "file_write", "file_read", "skill_create"}

_TEMPLATE_HEADER = '''"""자동 생성된 동적 스킬: {name}
skill_create 도구를 통해 모델이 생성했습니다. 실행 전 반드시 코드 리뷰를 권장합니다.
"""
'''


def create(args: dict, body: str, ctx) -> str:
    if not settings.ALLOW_SKILL_CREATION:
        return "[거부됨] ALLOW_SKILL_CREATION=false 로 설정되어 새 스킬 생성이 비활성화되어 있습니다."

    name = args.get("name", "").strip()
    if not name or not _NAME_RE.match(name):
        return "[오류] name 인자가 필요하며 영문/숫자/밑줄만 허용됩니다(첫 글자는 영문/밑줄). 예: name=disk_check"
    if name in _RESERVED:
        return f"[거부됨] '{name}' 은 내장 스킬 이름과 충돌합니다."

    code = body.strip("\n")
    if "def run(" not in code:
        return "[오류] 코드에 `def run(args: dict, body: str, ctx) -> str:` 함수가 있어야 합니다."

    registry = getattr(ctx, "registry", None)
    if registry is None:
        return "[오류] 내부 오류: registry가 컨텍스트에 연결되어 있지 않습니다."

    dynamic_dir = registry.dynamic_dir
    dynamic_dir.mkdir(parents=True, exist_ok=True)
    target = dynamic_dir / f"{name}.py"

    full_source = _TEMPLATE_HEADER.format(name=name) + "\n" + textwrap.dedent(code) + "\n"
    target.write_text(full_source, encoding="utf-8")

    try:
        registry.load_module_file(target, expected_name=name)
    except Exception as e:  # noqa: BLE001
        target.unlink(missing_ok=True)
        return f"[오류] 스킬 코드를 로드하는 중 실패했습니다(파일은 롤백됨): {e}"

    return f"새 스킬 '{name}'을(를) 생성하고 등록했습니다. 이제 ```tool:{name}``` 으로 호출할 수 있습니다."
