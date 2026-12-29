"""Course catalog tests for version 1 of the forex course."""

from __future__ import annotations

import pytest

from app.services.ai_companion import KNOWLEDGE_LEVELS
from app.services.ai_education import (
    COURSE_MODULES,
    COURSE_PASS_PERCENT,
    COURSE_QUIZZES,
    COURSE_VERSION,
    course_lesson,
    course_outline,
    course_quiz,
    grade_course_quiz,
)


def test_outline_has_six_modules_and_seventeen_lessons() -> None:
    outline = course_outline()
    assert outline["version"] == COURSE_VERSION
    assert outline["pass_percent"] == COURSE_PASS_PERCENT
    assert outline["risk_warning"]
    assert outline["review"]["status"] == "pending_human_review"
    assert outline["published"] is False
    assert len(outline["modules"]) == 6
    assert sum(len(module["lessons"]) for module in outline["modules"]) == 17
    assert [module["order"] for module in outline["modules"]] == list(range(1, 7))


def test_every_lesson_has_the_required_content() -> None:
    for module in COURSE_MODULES:
        assert len(COURSE_QUIZZES[module["id"]]) == 2
        for lesson in module["lessons"]:
            for level in KNOWLEDGE_LEVELS:
                data = course_lesson(lesson["id"], level)
                assert data["title"]
                assert data["goal"]
                assert data["facts"]
                assert data["explanation"]
                assert data["example"].startswith("Hypothetical example:")
                assert data["next_step"]
                assert data["risk_warning"]
                assert data["source"] == "education"
                assert data["module_id"] == module["id"]
                assert data["level"] == level
            beginner = course_lesson(lesson["id"], "beginner")
            assert beginner["deeper"] is None
            advanced = course_lesson(lesson["id"], "advanced")
            assert advanced["deeper"]
            assert advanced["facts"] == beginner["facts"]
            assert advanced["example"] == beginner["example"]


def test_quiz_never_sends_the_answer_key() -> None:
    for module in COURSE_MODULES:
        questions = course_quiz(module["id"])
        assert len(questions) == 2
        for question in questions:
            assert "correct" not in question
            assert "explanation" not in question
            assert len(question["options"]) >= 2
        keys = {option["key"] for option in questions[0]["options"]}
        answers = {question["id"]: sorted(keys)[0] for question in questions}
        result = grade_course_quiz(module["id"], answers)
        assert result["passed"] is False
        assert result["score"] < COURSE_PASS_PERCENT
        for item in result["results"]:
            assert item["correct_option"]
            assert item["explanation"]


def test_quiz_passes_with_two_correct_answers() -> None:
    questions = course_quiz("forex_basics")
    correct = {question["id"]: "a" for question in questions}
    result = grade_course_quiz("forex_basics", correct)
    assert result["correct"] == 1
    assert result["score"] == 50.0
    assert result["passed"] is False
    answers = [
        {"question_id": questions[0]["id"], "chosen": "a"},
        {"question_id": questions[1]["id"], "chosen": "b"},
    ]
    passed = grade_course_quiz("forex_basics", answers)
    assert passed["score"] == 100.0
    assert passed["passed"] is True


def test_unknown_module_and_lesson_are_rejected() -> None:
    with pytest.raises(ValueError):
        course_lesson("no_such_lesson")
    with pytest.raises(ValueError):
        course_lesson("pips", "expert")
    with pytest.raises(ValueError):
        course_quiz("no_such_module")
    with pytest.raises(ValueError):
        grade_course_quiz("no_such_module", {})
