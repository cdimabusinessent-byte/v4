"""Step 4 tests for course tools, prompt and answer safety."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models import Base
from app.services.ai_companion import (
    SAFE_ANSWER,
    SYSTEM_PROMPT,
    TOOL_LABELS,
    AiCompanionService,
    tool_names,
)
from app.services.tenancy import TenantScope

MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def service() -> AiCompanionService:
    return AiCompanionService(
        Settings(
            ai_companion_enabled=True,
            ai_companion_model=MODEL,
            ai_companion_api_url=URL,
            ai_companion_api_key="sk-course-tools",
        )
    )


def test_course_tools_are_read_only_and_labeled() -> None:
    assert "get_course_outline" in tool_names()
    assert "get_course_lesson" in tool_names()
    assert TOOL_LABELS["get_course_outline"] == "education"
    assert TOOL_LABELS["get_course_lesson"] == "education"
    for spec in service().list_tools():
        if spec.name.startswith("get_course"):
            assert spec.read_only is True


def test_course_tools_return_catalog_text_without_answer_keys() -> None:
    db = make_db()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    outline = service().run_tool(db, scope, "get_course_outline")
    assert outline["label"] == "education"
    assert len(outline["data"]["modules"]) == 6
    assert "correct" not in str(outline["data"])

    lesson = service().run_tool(
        db, scope, "get_course_lesson", {"lesson_id": "what_is_forex"}
    )
    assert lesson["label"] == "education"
    assert lesson["data"]["lesson"]["facts"]
    assert len(lesson["data"]["quiz"]) == 2
    assert all("correct" not in item for item in lesson["data"]["quiz"])
    assert all("explanation" not in item for item in lesson["data"]["quiz"])

    missing = service().run_tool(
        db, scope, "get_course_lesson", {"lesson_id": "no_such_lesson"}
    )
    assert missing["error"] == "not_available"


def test_prompt_offers_the_course_and_safety_filter_blocks_forex_claims() -> None:
    assert "teach general forex" in SYSTEM_PROMPT
    assert "Would you like me to teach you forex step by step?" in SYSTEM_PROMPT

    svc = service()
    assert svc._safety_filter_answer("This pair will go up.") == SAFE_ANSWER
    assert svc._safety_filter_answer("You will win.") == SAFE_ANSWER
    assert svc._safety_filter_answer("This trade will win.") == SAFE_ANSWER
    assert svc._safety_filter_answer("Don't remove your stop loss.") == SAFE_ANSWER

    quoted = (
        'A lesson may quote a bad claim: "This pair will go up." '
        "Then it explains why that is not a forecast."
    )
    assert svc._safety_filter_answer(quoted) == quoted
    normal = "The course explains pips and how to measure price movement."
    assert svc._safety_filter_answer(normal) == normal
