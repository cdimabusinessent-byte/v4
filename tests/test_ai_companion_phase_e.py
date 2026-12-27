"""Phase E tests for education, preferences, progress and answer safety.

Covers: level changes depth but not facts; stored knowledge level selects
lesson depth; quiz scoring persists and is tenant-scoped; preferences API;
the page has a labelled knowledge-level control; and an answer never claims
an untested strategy is profitable.
"""

from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AiLearningProgress,
    AiQuizResult,
    AppUser,
    Base,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_companion import (
    KNOWLEDGE_LEVELS,
    SAFE_ANSWER,
    TOOL_LABELS,
    AiCompanionService,
    tool_names,
)
from app.services.ai_education import lesson_for, list_topics
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"
SECRET = "sk-phase-e-secret"
EMAIL_A = "phase-e-a@example.com"
EMAIL_B = "phase-e-b@example.com"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def settings(**overrides) -> Settings:
    values = {
        "ai_companion_enabled": True,
        "ai_companion_model": MODEL,
        "ai_companion_api_url": URL,
        "ai_companion_api_key": SECRET,
    }
    values.update(overrides)
    return Settings(**values)


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def set_plan(db: Session, tenant_id: str, plan: str) -> None:
    apply_plan(db, tenant_id, plan)
    db.commit()


def headers_for(app, db: Session, email: str) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


def test_level_changes_depth_not_facts() -> None:
    topics = list_topics()
    assert len(topics) >= 4
    for item in topics:
        topic = item["topic"]
        lessons = {level: lesson_for(topic, level) for level in KNOWLEDGE_LEVELS}
        facts = lessons["beginner"]["facts"]
        assert facts, topic
        for level, lesson in lessons.items():
            assert lesson["topic"] == topic
            assert lesson["level"] == level
            assert lesson["facts"] == facts, f"{topic} facts changed at {level}"
            assert lesson["explanation"], (topic, level)
        assert len({lesson["summary"] for lesson in lessons.values()}) == 3, topic
        assert len({tuple(lesson["explanation"]) for lesson in lessons.values()}) == 3, topic
        words = {
            level: len(" ".join(lessons[level]["explanation"]).split())
            for level in KNOWLEDGE_LEVELS
        }
        assert words["beginner"] < words["intermediate"] < words["advanced"], (topic, words)


def test_stored_knowledge_level_selects_lesson_and_quiz_depth() -> None:
    db = make_db()
    service = AiCompanionService(settings())
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)

    assert "get_education_topic" in tool_names()
    assert "get_quiz" in tool_names()
    assert TOOL_LABELS["get_education_topic"] == "education"
    assert TOOL_LABELS["get_quiz"] == "education"

    beginner = service.run_tool(
        db, scope, "get_education_topic", {"topic": "position_sizing"}
    )
    assert beginner["label"] == "education"
    assert beginner["data"]["level"] == "beginner"

    saved = service.update_preferences(
        db, scope, personality="strategist", knowledge_level="advanced"
    )
    assert saved["personality"] == "strategist"
    assert saved["knowledge_level"] == "advanced"

    advanced = service.run_tool(
        db, scope, "get_education_topic", {"topic": "position_sizing"}
    )
    assert advanced["data"]["level"] == "advanced"
    assert advanced["data"]["facts"] == beginner["data"]["facts"]
    assert advanced["data"]["explanation"] != beginner["data"]["explanation"]

    quiz = service.run_tool(db, scope, "get_quiz", {"topic": "testing"})
    assert quiz["label"] == "education"
    assert quiz["data"]["level"] == "advanced"
    assert len(quiz["data"]["questions"]) == 2
    assert all("correct" not in question for question in quiz["data"]["questions"])

    other_user = service.get_preferences(db, TenantScope(tenant_id="tenant-a", actor_user_id=2))
    other_tenant = service.get_preferences(db, TenantScope(tenant_id="tenant-b", actor_user_id=1))
    assert other_user["knowledge_level"] == "beginner"
    assert other_tenant["knowledge_level"] == "beginner"

    missing = service.run_tool(
        db, scope, "get_education_topic", {"topic": "no_such_topic"}
    )
    assert missing["error"] == "not_available"


def test_answer_never_claims_untested_strategy_is_profitable() -> None:
    captured: list[dict] = []

    async def fetcher(url, headers, payload):
        captured.append(payload)
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [
                    {
                        "message": {
                            "content": "This untested strategy is profitable and it will win."
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 8},
            },
            request=request,
        )

    db = make_db()
    apply_plan(db, "tenant-a", "TRADER")
    db.commit()
    service = AiCompanionService(settings(), fetcher=fetcher)
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    service.update_preferences(db, scope, knowledge_level="advanced")

    reply = asyncio.run(
        service.ask(db, scope, message="Is this new strategy profitable?", mode="education")
    )
    assert reply["answer"] == SAFE_ANSWER
    assert "profitable" not in reply["answer"].lower()
    assert "will win" not in reply["answer"].lower()
    stored = service.list_messages(db, scope, reply["conversation_id"])
    assert stored[-1]["role"] == "assistant"
    assert stored[-1]["content"] == SAFE_ANSWER

    system_text = captured[0]["messages"][0]["content"]
    assert "Knowledge level: advanced" in system_text
    assert "untested" in system_text.lower()
    for unsafe in (
        "This untested strategy is profitable and it will win.",
        "This untested strategy makes money for sure.",
        "The strategy is profitable.",
        "Use revenge trading to get it back.",
        "Increase your risk to recover the loss.",
        "Remove your stop loss if price goes against you.",
    ):
        assert service._safety_filter_answer(unsafe) == SAFE_ANSWER, unsafe
    assert (
        service._safety_filter_answer("Your stored equity is 1180.")
        == "Your stored equity is 1180."
    )


def test_preferences_api_lessons_and_page_selector() -> None:
    db = make_db()
    tenant_a = register(db, EMAIL_A)
    register(db, EMAIL_B)
    set_plan(db, tenant_a, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as client:
        headers_a = headers_for(app, db, EMAIL_A)
        page = client.get("/ui/companion", headers=headers_a)
        assert page.status_code == 200, page.text
        assert 'id="companion-knowledge-level"' in page.text
        assert 'for="companion-knowledge-level"' in page.text
        assert "Beginner" in page.text and "Advanced" in page.text

        initial = client.get("/api/companion/preferences", headers=headers_a)
        assert initial.status_code == 200, initial.text
        body = initial.json()
        assert body["knowledge_level"] == "beginner"
        assert body["personality"] == "mentor"
        assert set(body["knowledge_levels"]) == set(KNOWLEDGE_LEVELS)
        assert "education" in body["modes"]

        saved = client.put(
            "/api/companion/preferences",
            json={"personality": "strategist", "knowledge_level": "advanced"},
            headers=headers_a,
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["personality"] == "strategist"
        assert saved.json()["knowledge_level"] == "advanced"

        again = client.get("/api/companion/preferences", headers=headers_a)
        assert again.json()["knowledge_level"] == "advanced"
        assert again.json()["personality"] == "strategist"

        bad = client.put(
            "/api/companion/preferences",
            json={"knowledge_level": "expert"},
            headers=headers_a,
        )
        assert bad.status_code == 400, bad.text

        lessons = client.get("/api/companion/lessons", headers=headers_a)
        assert lessons.status_code == 200, lessons.text
        assert lessons.json()["level"] == "advanced"
        assert len(lessons.json()["topics"]) >= 4

        lesson = client.get("/api/companion/lessons/position_sizing", headers=headers_a)
        assert lesson.status_code == 200, lesson.text
        assert lesson.json()["lesson"]["level"] == "advanced"
        assert lesson.json()["lesson"]["facts"]
        assert lesson.json()["progress"] is None

        missing = client.get("/api/companion/lessons/no_such_topic", headers=headers_a)
        assert missing.status_code == 404, missing.text

        bad_level = client.get(
            "/api/companion/lessons/position_sizing?level=expert", headers=headers_a
        )
        assert bad_level.status_code == 400, bad_level.text
        bad_quiz_level = client.get(
            "/api/companion/quiz?topic=position_sizing&level=expert", headers=headers_a
        )
        assert bad_quiz_level.status_code == 400, bad_quiz_level.text

        headers_b = headers_for(app, db, EMAIL_B)
        other = client.get("/api/companion/preferences", headers=headers_b)
        assert other.status_code == 200, other.text
        assert other.json()["knowledge_level"] == "beginner"


def test_quiz_scoring_persists_and_is_tenant_scoped() -> None:
    db = make_db()
    tenant_a = register(db, EMAIL_A)
    tenant_b = register(db, EMAIL_B)
    set_plan(db, tenant_a, "TRADER")
    set_plan(db, tenant_b, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as client:
        headers_a = headers_for(app, db, EMAIL_A)
        headers_b = headers_for(app, db, EMAIL_B)

        quiz = client.get(
            "/api/companion/quiz?topic=position_sizing&level=beginner",
            headers=headers_a,
        )
        assert quiz.status_code == 200, quiz.text
        questions = quiz.json()["questions"]
        assert len(questions) == 2
        assert all("correct" not in question for question in questions)
        first = questions[0]
        assert first["id"] == "position_sizing_q1"

        correct = client.post(
            "/api/companion/quiz/answer",
            json={
                "topic": "position_sizing",
                "question_id": first["id"],
                "chosen": "b",
            },
            headers=headers_a,
        )
        assert correct.status_code == 200, correct.text
        body = correct.json()
        assert body["correct"] is True
        assert body["correct_option"] == "b"
        assert body["progress"]["attempts"] == 1
        assert body["progress"]["correct"] == 1
        assert body["progress"]["percent"] == 100.0

        wrong = client.post(
            "/api/companion/quiz/answer",
            json={
                "topic": "position_sizing",
                "question_id": first["id"],
                "chosen": "a",
            },
            headers=headers_a,
        )
        assert wrong.status_code == 200, wrong.text
        assert wrong.json()["correct"] is False
        assert wrong.json()["progress"]["attempts"] == 2
        assert wrong.json()["progress"]["correct"] == 1
        assert wrong.json()["progress"]["percent"] == 50.0

        progress = client.get(
            "/api/companion/progress?topic=position_sizing", headers=headers_a
        )
        assert progress.status_code == 200, progress.text
        rows = progress.json()["progress"]
        assert len(rows) == 1
        assert rows[0]["attempts"] == 2
        assert rows[0]["correct"] == 1

        other = client.get("/api/companion/progress", headers=headers_b)
        assert other.status_code == 200, other.text
        assert other.json()["progress"] == []

        results_a = db.scalars(
            select(AiQuizResult).where(AiQuizResult.tenant_id == tenant_a)
        ).all()
        results_b = db.scalars(
            select(AiQuizResult).where(AiQuizResult.tenant_id == tenant_b)
        ).all()
        assert [(row.question_id, row.correct) for row in results_a] == [
            ("position_sizing_q1", True),
            ("position_sizing_q1", False),
        ]
        assert results_b == []

        progress_rows = db.scalars(
            select(AiLearningProgress).where(AiLearningProgress.tenant_id == tenant_a)
        ).all()
        assert len(progress_rows) == 1
        assert progress_rows[0].topic == "position_sizing"
        assert progress_rows[0].attempts == 2
        assert progress_rows[0].correct == 1
