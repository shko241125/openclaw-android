"""
MCP(Model Context Protocol) 연동 인터페이스 스캐폴드.

현재 하네스에는 실제로 연결되어 있지 않다(설계 결정: "MCP는 인터페이스만 스캐폴드").
나중에 MCP 서버(예: 파일시스템, 깃, 브라우저 등 외부 MCP 서버)를 붙이고 싶을 때,
이 인터페이스를 구현하고 skills.registry.SkillRegistry에 어댑터 스킬로 등록하면 된다.

예상 연동 방식(구현 시):
    class MyMCPClient(MCPClientInterface):
        ...
    mcp_client = MyMCPClient(...)
    registry.skills["mcp_<tool_name>"] = make_mcp_skill_adapter(mcp_client, "<tool_name>")
"""
from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class MCPToolSpec:
    name: str
    description: str
    input_schema: Dict[str, Any]


class MCPClientInterface(abc.ABC):
    """MCP 클라이언트가 구현해야 하는 최소 인터페이스."""

    @abc.abstractmethod
    def connect(self) -> None:
        """MCP 서버에 연결(stdio/subprocess 또는 HTTP transport)."""

    @abc.abstractmethod
    def list_tools(self) -> List[MCPToolSpec]:
        """서버가 제공하는 툴 목록 조회."""

    @abc.abstractmethod
    def call_tool(self, name: str, args: Dict[str, Any]) -> str:
        """툴 호출, 텍스트 결과 반환(하네스의 SkillFn과 호환되는 문자열 반환 규약)."""

    @abc.abstractmethod
    def close(self) -> None:
        """연결 종료."""


class NullMCPClient(MCPClientInterface):
    """실제 연동 전 기본값. 모든 메서드가 명시적으로 미구현 상태임을 알린다."""

    def connect(self) -> None:  # noqa: D401
        return None

    def list_tools(self) -> List[MCPToolSpec]:
        return []

    def call_tool(self, name: str, args: Dict[str, Any]) -> str:
        raise NotImplementedError(
            "MCP는 아직 스캐폴드 단계입니다. 실제 MCP 서버 연동이 필요하면 "
            "MCPClientInterface를 구현하고 main.py에서 NullMCPClient 대신 주입하세요."
        )

    def close(self) -> None:
        return None
