"""Step 3 tests for the four course API routes."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan

PASSWORD = "correct-horse-battery-staple"
EMAIL_A = "course-api-a@example.com"
EMAIL_B = "course-api-b@example.com"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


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
    tenant_id = db.execute(
        text("SELECT tenant_id FROM app_users WHERE email = :email"),
        {"email": email},
    ).scalar_one()
    apply_plan(db, tenant_id, "TRADER")
    db.commit()
    return tenant_id


def sign_in(client: TestClient, email: str) -> str:
    response = client.post(
        "/api/auth/login",
        json={"email": email, "password": PASSWORD, "device_name": "Beacon Web"},
    )
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


def test_course_ui_is_present_in_learn_mode() -> None:
    db = make_db()
    register(db, EMAIL_A)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        sign_in(client, EMAIL_A)
        page = client.get("/ui/companion")
        assert page.status_code == 200, page.text[:400]
        assert 'id="companion-course"' in page.text
        assert 'id="companion-course-body"' in page.text
        assert "Teach me forex step by step" in page.text


def test_course_progress_and_quiz_pass_fail_and_isolation() -> None:
    db = make_db()
    register(db, EMAIL_A)
    register(db, EMAIL_B)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as client:
        csrf = sign_in(client, EMAIL_A)

        course = client.get("/api/companion/course")
        assert course.status_code == 200, course.text
        body = course.json()
        assert body["version"]
        assert len(body["modules"]) == 6
        assert body["completed_modules"] == 0
        assert all(module["status"] == "not_started" for module in body["modules"])
        assert all("correct" not in item for item in body["progress"])

        no_csrf = client.post(
            "/api/companion/course/progress",
            json={"module_id": "pips_lots_costs", "lesson_id": "pips"},
        )
        assert no_csrf.status_code == 403, no_csrf.text

        started = client.post(
            "/api/companion/course/progress",
            json={"module_id": "pips_lots_costs", "lesson_id": "pips"},
            headers={"X-CSRF-Token": csrf},
        )
        assert started.status_code == 200, started.text
        assert started.json()["progress"]["status"] == "in_progress"
        assert started.json()["progress"]["current_lesson_id"] == "pips"

        lesson = client.get("/api/companion/course/lessons/pips")
        assert lesson.status_code == 200, lesson.text
        assert lesson.json()["lesson"]["module_id"] == "pips_lots_costs"
        assert lesson.json()["lesson"]["risk_warning"]
        assert len(lesson.json()["quiz"]) == 2
        assert all("correct" not in item for item in lesson.json()["quiz"])
        assert all("explanation" not in item for item in lesson.json()["quiz"])

        wrong = client.post(
            "/api/companion/course/modules/pips_lots_costs/quiz",
            json={
                "answers": [
                    {"question_id": "pips_lots_costs_q1", "chosen": "a"},
                    {"question_id": "pips_lots_costs_q2", "chosen": "a"},
                ]
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert wrong.status_code == 200, wrong.text
        assert wrong.json()["passed"] is False
        assert wrong.json()["score"] < 70
        assert wrong.json()["progress"]["status"] == "in_progress"
        assert wrong.json()["progress"]["attempts"] == 1

        passed = client.post(
            "/api/companion/course/modules/pips_lots_costs/quiz",
            json={
                "answers": [
                    {"question_id": "pips_lots_costs_q1", "chosen": "b"},
                    {"question_id": "pips_lots_costs_q2", "chosen": "c"},
                ]
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert passed.status_code == 200, passed.text
        assert passed.json()["passed"] is True
        assert passed.json()["score"] == 100.0
        assert passed.json()["progress"]["status"] == "completed"
        assert passed.json()["progress"]["best_score"] == 100
        assert passed.json()["progress"]["attempts"] == 2
        assert passed.json()["progress"]["completed_at"]

        updated = client.get("/api/companion/course")
        module = next(item for item in updated.json()["modules"] if item["id"] == "pips_lots_costs")
        assert module["status"] == "completed"
        assert module["best_score"] == 100
        assert updated.json()["completed_modules"] == 1

        missing = client.get("/api/companion/course/lessons/no_such_lesson")
        assert missing.status_code == 404, missing.text
        bad_module = client.post(
            "/api/companion/course/modules/no_such_module/quiz",
            json={"answers": []},
            headers={"X-CSRF-Token": csrf},
        )
        assert bad_module.status_code in {404, 422}
        mismatch = client.post(
            "/api/companion/course/progress",
            json={"module_id": "forex_basics", "lesson_id": "pips"},
            headers={"X-CSRF-Token": csrf},
        )
        assert mismatch.status_code == 400, mismatch.text

        existing_lesson = client.get("/api/companion/lessons/position_sizing")
        assert existing_lesson.status_code == 200, existing_lesson.text
        existing_quiz = client.get("/api/companion/quiz?topic=position_sizing")
        assert existing_quiz.status_code == 200, existing_quiz.text
        existing_answer = client.post(
            "/api/companion/quiz/answer",
            json={
                "topic": "position_sizing",
                "question_id": "position_sizing_q1",
                "chosen": "b",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert existing_answer.status_code == 200, existing_answer.text

    with TestClient(app) as other:
        sign_in(other, EMAIL_B)
        other_course = other.get("/api/companion/course")
        assert other_course.status_code == 200, other_course.text
        assert all(
            module["status"] == "not_started"
            for module in other_course.json()["modules"]
        )
        assert other_course.json()["progress"] == []
        other_lesson = other.get("/api/companion/course/lessons/pips")
        assert other_lesson.status_code == 200, other_lesson.text
        assert other_lesson.json()["progress"]["status"] == "not_started"
