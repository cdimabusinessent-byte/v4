"""Static education catalog for the AI companion (Phase E).

Knowledge level changes depth only. Every level of one topic has the same
``facts`` list. The explanations get longer and more detailed from beginner
to advanced. Questions are small multiple-choice items graded on the server.
"""

from __future__ import annotations

from typing import Any

KNOWLEDGE_LEVELS = ("beginner", "intermediate", "advanced")

LESSON_TOPICS: dict[str, dict[str, Any]] = {
    "position_sizing": {
        "title": "Position sizing",
        "facts": [
            "Risk per trade is the part of the account that a losing trade would cost.",
            "Position size is the trade risk divided by the distance from entry to stop.",
            "A wider stop needs a smaller position for the same risk.",
        ],
        "levels": {
            "beginner": {
                "summary": "Position size keeps the money at risk small and planned.",
                "explanation": [
                    "First decide how much money you can lose on the trade. Then measure the distance from entry to stop. Divide the risk by that distance to get the position size.",
                ],
                "next_step": "Write your risk per trade and your stop distance before you enter.",
            },
            "intermediate": {
                "summary": "Position size links the stop distance to a fixed money risk.",
                "explanation": [
                    "Position size is not a fixed lot value. It changes with the stop distance. If the stop is wider, the size must be smaller to keep the same money at risk.",
                    "Beacon's risk settings decide the allowed risk. The companion only explains the rule; it does not change the size or place the order.",
                ],
                "next_step": "Compare two trades with the same money risk and different stop distances.",
            },
            "advanced": {
                "summary": "Position size is a risk-control calculation, not a forecast.",
                "explanation": [
                    "For a fixed money risk R and a stop distance D in price units, the position size is R / D. The stop distance should come from the trade plan and market structure, not from a target lot size.",
                    "Transaction costs, slippage and instrument tick value change the real loss. The calculation still sets the planned risk, and the stop defines the point where the plan is wrong.",
                    "Changing size after a loss to win the money back is not part of this rule. The risk engine sets the limit and the companion cannot override it.",
                ],
                "next_step": "Check how slippage and costs change the planned loss on your usual symbol.",
            },
        },
    },
    "stop_loss": {
        "title": "Stop loss",
        "facts": [
            "A stop loss is a planned exit price that limits the loss on a trade.",
            "The stop must come from the trade plan, not from the size of a past loss.",
            "Moving a stop away from the entry adds risk.",
        ],
        "levels": {
            "beginner": {
                "summary": "A stop loss is the planned exit if the trade goes the wrong way.",
                "explanation": [
                    "Set the stop before you enter. It marks the price where the trade idea is no longer valid. If price reaches it, the trade closes and the loss stays near the planned amount.",
                ],
                "next_step": "Find the stop price on your trade plan before you enter a trade.",
            },
            "intermediate": {
                "summary": "A stop loss defines the risk and must stay tied to the plan.",
                "explanation": [
                    "The stop is part of the entry plan. It sets the distance used in position sizing and the reward-to-risk calculation.",
                    "Do not move the stop farther away to avoid a loss. That adds risk after the trade starts, which is the opposite of a planned limit.",
                ],
                "next_step": "Review one past trade and check whether the stop was set before entry.",
            },
            "advanced": {
                "summary": "The stop is the price-based invalidation point of the trade.",
                "explanation": [
                    "A stop should sit where the reason for the trade no longer holds, with enough distance for normal market noise. Position size then adapts to that distance so the money risk stays inside the limit.",
                    "A trailing stop or a move to break-even changes the plan in a defined way. It is not the same as widening the stop to avoid a loss.",
                    "Beacon's risk engine can block an entry or enforce a limit. The companion cannot remove or widen a protective stop.",
                ],
                "next_step": "Compare a fixed stop with a trailing stop and list the rule for each.",
            },
        },
    },
    "risk_reward": {
        "title": "Risk and reward",
        "facts": [
            "Risk is the distance from entry to stop. Reward is the distance from entry to target.",
            "A reward of two times the risk needs a win rate above one third to break even, before costs.",
            "A high reward does not make a trade likely to win.",
        ],
        "levels": {
            "beginner": {
                "summary": "Risk and reward compare what you can lose with what you aim to gain.",
                "explanation": [
                    "Risk is the price gap from entry to stop. Reward is the price gap from entry to target. If the target is twice as far as the stop, the reward is two times the risk.",
                ],
                "next_step": "Measure the stop and target gaps on your next trade plan.",
            },
            "intermediate": {
                "summary": "Reward-to-risk is a ratio, not a probability of success.",
                "explanation": [
                    "A 2:1 reward-to-risk plan means the target gap is twice the stop gap. It still loses when the stop is hit. A larger reward can balance a lower win rate, but only if the plan is tested and costs stay small.",
                    "A high ratio alone does not make a trade good. Check the win rate, the sample size and the costs.",
                ],
                "next_step": "Calculate the break-even win rate for a 2:1 plan before costs.",
            },
            "advanced": {
                "summary": "Reward-to-risk must be read together with win rate, costs and sample size.",
                "explanation": [
                    "With a fixed reward-to-risk ratio R, the break-even win rate before costs is 1 / (1 + R). For 2:1 that is one third. Costs raise the required win rate.",
                    "A backtest can show a high ratio on a small sample by chance. Use enough trades, out-of-sample data and forward tests before you trust the result.",
                    "A high reward does not lower the risk per trade. The stop distance and position size still set the money at risk.",
                ],
                "next_step": "Add spread and commission to the break-even win-rate calculation.",
            },
        },
    },
    "testing": {
        "title": "Testing a strategy",
        "facts": [
            "A backtest shows how a fixed rule behaved on past data.",
            "Past data can flatter a rule. Use out-of-sample data and forward tests.",
            "A tested edge is not a promise of future profit.",
        ],
        "levels": {
            "beginner": {
                "summary": "A backtest runs a rule on old prices to see what happened.",
                "explanation": [
                    "A backtest shows how a fixed rule would have behaved on past prices. It is a record of the past, not a promise about the next trade. Always test on data the rule was not built on.",
                ],
                "next_step": "Look for a strategy's sample size and test period in Beacon.",
            },
            "intermediate": {
                "summary": "Testing needs data the strategy has not seen.",
                "explanation": [
                    "If you tune a rule on all your history, it can fit noise. Keep a separate out-of-sample period, then run a forward test on paper or small size before real money.",
                    "A good backtest is evidence, not proof. Costs, slippage and changes in the market can reduce the result.",
                ],
                "next_step": "Split your test data into in-sample and out-of-sample periods.",
            },
            "advanced": {
                "summary": "A strategy claim needs an out-of-sample test and a forward track.",
                "explanation": [
                    "Backtests on overlapping data, many parameter trials or a short sample can look strong by chance. Report the sample size, the test period, costs and the drawdown, not only the final return.",
                    "An untested or unverified strategy cannot be called profitable. Even a tested edge is a distribution of outcomes, not a guarantee for the next trade.",
                    "Beacon keeps a scorecard and forward track. Use those stored results as the evidence, and keep the risk limits in charge.",
                ],
                "next_step": "Read the strategy scorecard and check the sample size and forward track.",
            },
        },
    },
}

QUESTION_BANK: dict[str, tuple[dict[str, Any], ...]] = {
    "position_sizing": (
        {
            "id": "position_sizing_q1",
            "prompt": "An account risks 1% of 10,000. How much money is at risk?",
            "options": [
                {"key": "a", "text": "10"},
                {"key": "b", "text": "100"},
                {"key": "c", "text": "1,000"},
                {"key": "d", "text": "500"},
            ],
            "correct": "b",
            "explanation": "1% of 10,000 is 100. Position size must keep the planned loss near that amount.",
        },
        {
            "id": "position_sizing_q2",
            "prompt": "Two trades risk the same money. One has a wider stop. What position size fits it?",
            "options": [
                {"key": "a", "text": "A larger size"},
                {"key": "b", "text": "A smaller size"},
                {"key": "c", "text": "The same size"},
                {"key": "d", "text": "Double the size"},
            ],
            "correct": "b",
            "explanation": "Position size is risk divided by stop distance. A wider stop needs a smaller size for the same money risk.",
        },
    ),
    "stop_loss": (
        {
            "id": "stop_loss_q1",
            "prompt": "What should set the stop distance on a trade?",
            "options": [
                {"key": "a", "text": "The trade plan and market structure"},
                {"key": "b", "text": "The size of the last loss"},
                {"key": "c", "text": "The account balance only"},
                {"key": "d", "text": "A wish to avoid a loss"},
            ],
            "correct": "a",
            "explanation": "The stop belongs to the trade plan. The money risk and position size adapt to that stop distance.",
        },
        {
            "id": "stop_loss_q2",
            "prompt": "Price moves close to the stop. What does the plan say to do?",
            "options": [
                {"key": "a", "text": "Move the stop farther away"},
                {"key": "b", "text": "Let the stop work as planned"},
                {"key": "c", "text": "Remove the stop"},
                {"key": "d", "text": "Double the position size"},
            ],
            "correct": "b",
            "explanation": "Moving or removing the stop adds risk after entry. The planned stop defines the loss.",
        },
    ),
    "risk_reward": (
        {
            "id": "risk_reward_q1",
            "prompt": "The stop is 20 pips away. The target is 40 pips away. What is the reward-to-risk ratio?",
            "options": [
                {"key": "a", "text": "1:2"},
                {"key": "b", "text": "1:1"},
                {"key": "c", "text": "2:1"},
                {"key": "d", "text": "4:1"},
            ],
            "correct": "c",
            "explanation": "Reward is 40 pips and risk is 20 pips, so the reward-to-risk ratio is 2:1.",
        },
        {
            "id": "risk_reward_q2",
            "prompt": "A plan has a 2:1 reward-to-risk ratio. Which statement is true?",
            "options": [
                {"key": "a", "text": "It will win"},
                {"key": "b", "text": "It can lose and still be part of a tested plan"},
                {"key": "c", "text": "It needs no stop"},
                {"key": "d", "text": "The risk is zero"},
            ],
            "correct": "b",
            "explanation": "Reward-to-risk is not a win probability. The trade can hit the stop, so the risk stays real.",
        },
    ),
    "testing": (
        {
            "id": "testing_q1",
            "prompt": "What does a backtest show?",
            "options": [
                {"key": "a", "text": "Future profit"},
                {"key": "b", "text": "How fixed rules behaved on past data"},
                {"key": "c", "text": "A guaranteed win rate"},
                {"key": "d", "text": "That no risk exists"},
            ],
            "correct": "b",
            "explanation": "A backtest is a record of a fixed rule on past data. It does not promise future results.",
        },
        {
            "id": "testing_q2",
            "prompt": "A strategy looks strong on all past data. What is the best next step?",
            "options": [
                {"key": "a", "text": "Go live with maximum size"},
                {"key": "b", "text": "Test it on out-of-sample or forward data"},
                {"key": "c", "text": "Tell users it is profitable"},
                {"key": "d", "text": "Remove the stop"},
            ],
            "correct": "b",
            "explanation": "A rule tuned on all history can fit noise. Test on unseen data and a forward track before trusting it.",
        },
    ),
}


def _topic_key(topic: str) -> str:
    return str(topic or "").strip().lower().replace("-", "_").replace(" ", "_")


def _check_level(level: str) -> str:
    value = str(level or "").strip().lower()
    if value not in KNOWLEDGE_LEVELS:
        raise ValueError(f"Unknown knowledge level: {level}")
    return value


def list_topics() -> list[dict[str, str]]:
    return [
        {"topic": key, "title": value["title"]}
        for key, value in LESSON_TOPICS.items()
    ]


def lesson_for(topic: str, level: str = "beginner") -> dict[str, Any]:
    """Return one lesson. The facts are identical across all levels."""
    key = _topic_key(topic)
    value = LESSON_TOPICS.get(key)
    if value is None:
        raise ValueError(f"Unknown topic: {topic}")
    checked = _check_level(level)
    detail = value["levels"][checked]
    return {
        "topic": key,
        "title": value["title"],
        "level": checked,
        "summary": detail["summary"],
        "explanation": list(detail["explanation"]),
        "facts": list(value["facts"]),
        "next_step": detail["next_step"],
        "source": "education",
    }


def quiz_for(topic: str, level: str = "beginner") -> list[dict[str, Any]]:
    """Return public question items without the correct answer."""
    key = _topic_key(topic)
    questions = QUESTION_BANK.get(key)
    if questions is None:
        raise ValueError(f"Unknown topic: {topic}")
    checked = _check_level(level)
    return [
        {
            "id": item["id"],
            "topic": key,
            "level": checked,
            "prompt": item["prompt"],
            "options": [dict(option) for option in item["options"]],
        }
        for item in questions
    ]


def grade_answer(topic: str, question_id: str, chosen: str) -> dict[str, Any]:
    """Grade one answer against the static bank. No state is stored here."""
    key = _topic_key(topic)
    questions = QUESTION_BANK.get(key)
    if questions is None:
        raise ValueError(f"Unknown topic: {topic}")
    question = next((item for item in questions if item["id"] == str(question_id or "")), None)
    if question is None:
        raise ValueError(f"Unknown question: {question_id}")
    choice = str(chosen or "").strip().lower()
    keys = {str(option["key"]) for option in question["options"]}
    if choice not in keys:
        raise ValueError("Choose one of the listed options.")
    return {
        "topic": key,
        "question_id": question["id"],
        "chosen": choice,
        "correct": choice == str(question["correct"]),
        "correct_option": str(question["correct"]),
        "explanation": question["explanation"],
    }
