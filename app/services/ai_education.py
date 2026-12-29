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
                {"key": "a", "text": "It has a fixed win rate"},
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
                {"key": "c", "text": "A fixed win rate"},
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
                {"key": "c", "text": "Publish it without more tests"},
                {"key": "d", "text": "Remove the stop"},
            ],
            "correct": "b",
            "explanation": "A rule tuned on all history can fit noise. Test on unseen data and a forward track before trusting it.",
        },
    ),
}


COURSE_ID = "forex_foundations"
COURSE_VERSION = "2026-12-29.1"
COURSE_PASS_PERCENT = 70
COURSE_REVIEW: dict[str, Any] = {
    "status": "pending_human_review",
    "reviewer": None,
    "reviewed_at": None,
}
COURSE_RISK_WARNING = (
    "Trading involves risk of loss. Past examples do not predict future results. "
    "Check all broker values with your broker."
)

# Version 1 course: 6 modules and 17 lessons. A lesson either has its own
# content or points to a topic in LESSON_TOPICS. One quiz of 2 questions
# belongs to each module. Answer keys stay on the server.
COURSE_MODULES: tuple[dict[str, Any], ...] = (
    {
        "id": "forex_basics",
        "order": 1,
        "title": "Forex basics",
        "lessons": (
            {
                "id": "what_is_forex",
                "title": "What forex is and how pairs work",
                "goal": "Understand what forex is and what a currency pair shows.",
                "facts": [
                    "Forex is the market where one currency is exchanged for another.",
                    "A currency pair names the base currency and the quote currency.",
                    "The price of a pair is how much of the quote currency buys one unit of the base currency.",
                ],
                "explanation": [
                    "In a pair such as EUR/USD, the first currency is the base and the second is the quote. The quoted price is the amount of USD needed to buy one EUR. When the price rises, the euro is stronger against the US dollar; when it falls, the euro is weaker."
                ],
                "example": "Hypothetical example: if EUR/USD is quoted at 1.1000, one euro costs 1.1000 US dollars.",
                "next_step": "Find the base and quote currency in one pair on your watchlist.",
                "deeper": "Most retail forex trades are spot contracts. The quoted price is a rate, not a prediction. Currency values change with interest rates, growth, trade flows and risk sentiment.",
            },
            {
                "id": "quotes_and_movement",
                "title": "Quotes and price movement",
                "goal": "Read a forex quote and understand price movement in pips.",
                "facts": [
                    "A quote has a bid price and an ask price.",
                    "Bid is the price at which you can sell the base currency; ask is the price at which you can buy it.",
                    "The spread is the difference between bid and ask.",
                ],
                "explanation": [
                    "The bid is the price a buyer offers and the ask is the price a seller asks. You sell at the bid and buy at the ask. The gap between them is the spread, which is a cost of the trade. Price movement is measured in pips from one quote to the next."
                ],
                "example": "Hypothetical example: if the bid is 1.1000 and the ask is 1.1002, the spread is 0.0002, or 2 pips.",
                "next_step": "Compare the bid and ask prices for one pair.",
                "deeper": "Quotes change many times per second. A price you see is the latest available quote, not a promise that your order will fill at that price.",
            },
            {
                "id": "who_trades_and_when",
                "title": "Who trades and when",
                "goal": "Know who takes part in forex and when the market is active.",
                "facts": [
                    "Central banks, banks, funds, companies and retail traders take part in forex.",
                    "The forex market is open 24 hours a day on weekdays.",
                    "Trading volume changes across sessions and is usually higher when major markets overlap.",
                ],
                "explanation": [
                    "Forex is a global market. Banks, funds, companies and governments trade currencies for trade, investment and policy. Retail traders use brokers to take part. The market runs through the trading week as the main financial centres open and close."
                ],
                "example": "Hypothetical example: a company sells goods in another country and exchanges the payment into its home currency.",
                "next_step": "Check the session hours for your broker.",
                "deeper": "Liquidity varies by session and currency pair. Wider spreads and faster moves are more common around major news releases and at the daily rollover.",
            },
        ),
    },
    {
        "id": "pips_lots_costs",
        "order": 2,
        "title": "Pips, lots and costs",
        "lessons": (
            {
                "id": "pips",
                "title": "Pips",
                "goal": "Measure price movement in pips.",
                "facts": [
                    "A pip is a standard unit of price movement in forex.",
                    "For most pairs, a pip is the fourth decimal place (0.0001).",
                    "For pairs quoted in Japanese yen, a pip is usually the second decimal place (0.01).",
                ],
                "explanation": [
                    "A pip is the small step used to count price movement. On EUR/USD, a move from 1.1000 to 1.1001 is one pip. On USD/JPY, a move from 150.00 to 150.01 is one pip. Pips keep stop distance and targets easy to compare across trades."
                ],
                "example": "Hypothetical example: if EUR/USD moves from 1.1000 to 1.1010, it moved 10 pips.",
                "next_step": "Find the pip size for one pair you follow.",
                "deeper": "Some brokers quote fifth decimal places as fractional pips, or pipettes. Check how your broker shows pips before you calculate risk.",
            },
            {
                "id": "lots_and_pip_value",
                "title": "Lots and pip value",
                "goal": "Understand lot sizes and how pip value is set.",
                "facts": [
                    "A lot is a fixed amount of the base currency.",
                    "A standard lot is 100,000 units, a mini lot is 10,000 and a micro lot is 1,000.",
                    "Pip value depends on the lot size, the pair and the account currency.",
                ],
                "explanation": [
                    "Lot size sets how much one pip is worth. A larger lot makes each pip cost or earn more. Pip value also depends on the pair and on your account currency. Check the exact value with your broker before you size a trade."
                ],
                "example": "Hypothetical example: for a standard lot of 100,000 units on EUR/USD, one pip is about 10 US dollars if the account is in US dollars. Check the exact value with your broker.",
                "next_step": "Use your broker's pip-value calculator for one lot size.",
                "deeper": "Pip value in your account currency changes with the exchange rate between the quote currency and your account currency. Do not guess it; use your broker's value.",
            },
            {
                "id": "spread_commission_swap",
                "title": "Spread, commission and swap",
                "goal": "Name the main costs of a forex trade.",
                "facts": [
                    "The spread is a cost built into the buy and sell prices.",
                    "Commission is a separate fee some brokers charge per lot or per trade.",
                    "A swap is a rollover charge or credit for holding a position overnight.",
                ],
                "explanation": [
                    "Every trade has costs. The spread is paid when you enter and when you exit. Some accounts add a commission. If you hold a position past the daily rollover, the broker applies a swap. These costs reduce the result of a trade and add up over many trades."
                ],
                "example": "Hypothetical example: a spread of 1 pip, a commission of 5 US dollars per standard lot and a negative swap are three separate costs of one trade.",
                "next_step": "Ask your broker how spread, commission and swap are charged on your account.",
                "deeper": "Costs are charged on each trade. A strategy must cover its costs before it can break even. Broker values differ, so check the contract specifications.",
            },
        ),
    },
    {
        "id": "leverage_and_margin",
        "order": 3,
        "title": "Leverage and margin",
        "lessons": (
            {
                "id": "leverage",
                "title": "Leverage",
                "goal": "Understand what leverage does and why it raises risk.",
                "facts": [
                    "Leverage lets you open a position that is larger than your deposited money.",
                    "Leverage is shown as a ratio, such as 1:30 or 1:100.",
                    "Leverage raises both gains and losses.",
                ],
                "explanation": [
                    "Leverage is a tool that lets a small deposit control a larger position. It does not remove risk. A small adverse price move on a large position can use a big part of your equity. Position size and the stop distance still decide the planned loss."
                ],
                "example": "Hypothetical example: with 1:30 leverage and 1,000 US dollars of margin, you could control a position of 30,000 US dollars. A small adverse move then has a large effect on your equity.",
                "next_step": "Find the maximum leverage your broker offers for your account.",
                "deeper": "Leverage does not set your risk by itself. Position size, stop distance and margin usage together decide how much a moving price can cost you. Regulators and brokers set leverage limits that differ by region and account type.",
            },
            {
                "id": "margin_and_stop_out",
                "title": "Margin, free margin and stop out",
                "goal": "Know how margin and a stop-out affect open positions.",
                "facts": [
                    "Margin is the money your broker sets aside as security for an open position.",
                    "Free margin is equity minus used margin.",
                    "A stop-out is the broker's automatic close of positions when margin falls below a set level.",
                ],
                "explanation": [
                    "When you open a position, the broker sets aside margin. The margin left over is free margin. If losses reduce your equity, free margin falls. At the broker's stop-out level, the broker may close positions to limit further loss. The exact level depends on your broker."
                ],
                "example": "Hypothetical example: if equity is 1,200 and used margin is 500, free margin is 700. If the stop-out level is 50%, the broker may close positions when equity falls near 250. Confirm the exact level with your broker.",
                "next_step": "Find your broker's margin rate and stop-out level.",
                "deeper": "Margin requirements can change before news events or at weekends. A stop-out does not guarantee a planned loss, because price can gap past the level.",
            },
        ),
    },
    {
        "id": "orders_and_entries",
        "order": 4,
        "title": "Orders and entries",
        "lessons": (
            {
                "id": "order_types",
                "title": "Market, limit and stop orders",
                "goal": "Choose the order type that matches the plan.",
                "facts": [
                    "A market order asks to trade now at the current available price.",
                    "A limit order sets a maximum buy price or minimum sell price.",
                    "A stop order waits for a price level and then sends a market order.",
                ],
                "explanation": [
                    "A market order enters at the next available price. A limit order waits for a price no worse than the limit. A stop order waits until price reaches a level, then enters at the market. Each type fits a different trade plan."
                ],
                "example": "Hypothetical example: with EUR/USD at 1.1000, a buy limit at 1.0950 waits for a lower price. A buy stop at 1.1050 waits for a higher price.",
                "next_step": "Identify which order type matches your trade plan.",
                "deeper": "Limit and stop orders do not guarantee a fill. A limit order can miss the market if price turns before it reaches the level. A stop order can fill at a worse price in fast markets.",
            },
            {
                "id": "stop_loss_take_profit",
                "title": "Stop loss and take profit",
                "goal": "Set a stop loss and a take profit from the plan.",
                "facts": [
                    "A stop loss is an order that closes a position at a chosen loss level.",
                    "A take profit is an order that closes a position at a chosen profit level.",
                    "Both levels should come from the trade plan before entry.",
                ],
                "explanation": [
                    "A stop loss marks the price where the trade idea is no longer valid. A take profit marks a price where the plan aims to take the gain. Set both before entry. The stop distance sets the risk, and the target distance sets the reward."
                ],
                "example": "Hypothetical example: a buy at 1.1000 has a stop at 1.0950 and a take profit at 1.1100.",
                "next_step": "Write the stop and target for your next trade plan before entry.",
                "deeper": "Moving the stop farther from entry adds risk. A trailing stop or a move to break-even should be a defined rule in the plan, not a reaction to a loss.",
            },
            {
                "id": "slippage_and_execution",
                "title": "Slippage and execution",
                "goal": "Understand slippage and how orders fill.",
                "facts": [
                    "Slippage is the difference between the expected price and the filled price.",
                    "Slippage can be positive or negative.",
                    "Fast markets and low liquidity can increase slippage.",
                ],
                "explanation": [
                    "An order fills at the next price the broker can match. If price moves between the request and the fill, the result differs from the expected price. This gap is slippage. It is more likely in fast markets, around news and when liquidity is thin."
                ],
                "example": "Hypothetical example: a stop order at 1.1000 fills at 1.0995 in a fast market. The 5-pip difference is negative slippage.",
                "next_step": "Check the execution policy and typical slippage at your broker.",
                "deeper": "Execution can differ by account type and order size. Some brokers use instant execution; others use market execution. Read your broker's order execution policy.",
            },
        ),
    },
    {
        "id": "risk_management",
        "order": 5,
        "title": "Risk management",
        "lessons": (
            {
                "id": "position_sizing",
                "topic": "position_sizing",
                "title": "Position sizing",
                "goal": "Set a position size that keeps the planned loss small.",
                "example": "Hypothetical example: an account of 10,000 US dollars with 1% risk has 100 US dollars at risk. If the stop is 50 pips away, the size must make 50 pips equal about 100 US dollars. Check pip value with your broker.",
            },
            {
                "id": "stop_loss",
                "topic": "stop_loss",
                "title": "Stop loss",
                "goal": "Use a planned stop to limit the loss on a trade.",
                "example": "Hypothetical example: you plan a buy at 1.1000 with a stop at 1.0950. The stop is 50 pips below entry and does not move while the trade is open.",
            },
            {
                "id": "risk_reward",
                "topic": "risk_reward",
                "title": "Risk and reward",
                "goal": "Compare the risk on a trade with its possible reward.",
                "example": "Hypothetical example: a buy at 1.1000 has a stop at 1.0950 and a target at 1.1100. Risk is 50 pips and reward is 100 pips, a reward-to-risk ratio of 2:1.",
            },
        ),
    },
    {
        "id": "testing_and_review",
        "order": 6,
        "title": "Testing and review",
        "lessons": (
            {
                "id": "backtesting",
                "topic": "testing",
                "title": "Backtesting",
                "goal": "Understand what a backtest can and cannot show.",
                "example": "Hypothetical example: a rule tested on 2020 to 2023 data is then checked on 2024 data it did not use.",
            },
            {
                "id": "paper_trading",
                "title": "Paper trading",
                "goal": "Test a plan with simulated money before risking real money.",
                "facts": [
                    "Paper trading uses simulated money and live or recorded prices.",
                    "It lets you test order handling and your own process without real loss.",
                    "Paper results do not include real slippage, emotions or every cost.",
                ],
                "explanation": [
                    "Paper trading runs your plan on a demo account or simulator. It helps you check that you can follow the rules and handle orders. It is practice, not proof of future results. Real fills and real losses can feel different."
                ],
                "example": "Hypothetical example: a trader follows one strategy on a demo account for 30 trading days and records each entry, exit and cost.",
                "next_step": "Choose one strategy and a fixed paper-trading period.",
                "deeper": "Use the same plan, risk limit and record keeping as real trading. Paper results can look better than live results because fills may be ideal and no real money is at risk.",
            },
            {
                "id": "journal_and_review",
                "title": "Journal and review",
                "goal": "Keep a record that helps you review your process.",
                "facts": [
                    "A trading journal records each trade, the reason and the result.",
                    "Review looks for patterns across many trades, not one outcome.",
                    "The review checks whether the plan was followed, not only profit or loss.",
                ],
                "explanation": [
                    "A journal turns trades into evidence. Record why you entered, the stop, the target, the result and whether you followed the plan. Review a group of trades to find repeated mistakes or good habits. One win or one loss does not prove a rule works."
                ],
                "example": "Hypothetical example: a journal entry records a EUR/USD buy, the stop at 1.0950, the target at 1.1100 and whether the plan was followed.",
                "next_step": "Add the reason, risk and result to your next journal entry.",
                "deeper": "Track costs, mistakes and rule breaks as well as profit and loss. A small sample can mislead. Review enough trades and compare the results with the tested plan.",
            },
        ),
    },
)

COURSE_QUIZZES: dict[str, tuple[dict[str, Any], ...]] = {
    "forex_basics": (
        {
            "id": "forex_basics_q1",
            "prompt": "In EUR/USD, which currency is the base currency?",
            "options": [
                {"key": "a", "text": "EUR"},
                {"key": "b", "text": "USD"},
                {"key": "c", "text": "Both currencies"},
                {"key": "d", "text": "Neither currency"},
            ],
            "correct": "a",
            "explanation": "EUR/USD has EUR as the base currency and USD as the quote currency.",
        },
        {
            "id": "forex_basics_q2",
            "prompt": "What does a wider bid-ask spread mean?",
            "options": [
                {"key": "a", "text": "A lower cost to trade"},
                {"key": "b", "text": "A higher cost to trade"},
                {"key": "c", "text": "No cost to trade"},
                {"key": "d", "text": "A fixed profit"},
            ],
            "correct": "b",
            "explanation": "The spread is the gap between bid and ask. A wider spread is a higher cost.",
        },
    ),
    "pips_lots_costs": (
        {
            "id": "pips_lots_costs_q1",
            "prompt": "EUR/USD moves from 1.1000 to 1.1030. How many pips is that?",
            "options": [
                {"key": "a", "text": "3"},
                {"key": "b", "text": "30"},
                {"key": "c", "text": "300"},
                {"key": "d", "text": "0.3"},
            ],
            "correct": "b",
            "explanation": "For EUR/USD, one pip is 0.0001. A move of 0.0030 is 30 pips.",
        },
        {
            "id": "pips_lots_costs_q2",
            "prompt": "Which cost is a rollover charge for holding a position overnight?",
            "options": [
                {"key": "a", "text": "Spread"},
                {"key": "b", "text": "Commission"},
                {"key": "c", "text": "Swap"},
                {"key": "d", "text": "Margin"},
            ],
            "correct": "c",
            "explanation": "A swap is the rollover charge or credit for holding a position overnight.",
        },
    ),
    "leverage_and_margin": (
        {
            "id": "leverage_and_margin_q1",
            "prompt": "What does leverage do?",
            "options": [
                {"key": "a", "text": "It removes risk"},
                {"key": "b", "text": "It raises both gains and losses"},
                {"key": "c", "text": "It sets a stop loss"},
                {"key": "d", "text": "It removes the spread"},
            ],
            "correct": "b",
            "explanation": "Leverage makes a position larger than the deposit. It raises both gains and losses.",
        },
        {
            "id": "leverage_and_margin_q2",
            "prompt": "What is free margin?",
            "options": [
                {"key": "a", "text": "Equity minus used margin"},
                {"key": "b", "text": "Total profit"},
                {"key": "c", "text": "The spread"},
                {"key": "d", "text": "The stop distance"},
            ],
            "correct": "a",
            "explanation": "Free margin is equity minus the margin already used by open positions.",
        },
    ),
    "orders_and_entries": (
        {
            "id": "orders_and_entries_q1",
            "prompt": "Which order waits for a lower buy price?",
            "options": [
                {"key": "a", "text": "Market buy"},
                {"key": "b", "text": "Buy limit"},
                {"key": "c", "text": "Buy stop"},
                {"key": "d", "text": "Sell stop"},
            ],
            "correct": "b",
            "explanation": "A buy limit sets a maximum buy price and waits for the market to reach it.",
        },
        {
            "id": "orders_and_entries_q2",
            "prompt": "What is slippage?",
            "options": [
                {"key": "a", "text": "A fixed fee"},
                {"key": "b", "text": "The difference between the expected price and the filled price"},
                {"key": "c", "text": "A swap charge"},
                {"key": "d", "text": "A margin level"},
            ],
            "correct": "b",
            "explanation": "Slippage is the gap between the price you expected and the price you got.",
        },
    ),
    "risk_management": (
        {
            "id": "risk_management_q1",
            "prompt": "Two trades risk the same money. One has a wider stop. What position size fits it?",
            "options": [
                {"key": "a", "text": "A larger size"},
                {"key": "b", "text": "A smaller size"},
                {"key": "c", "text": "The same size"},
                {"key": "d", "text": "Double the size"},
            ],
            "correct": "b",
            "explanation": "A wider stop needs a smaller size to keep the same money at risk.",
        },
        {
            "id": "risk_management_q2",
            "prompt": "What does a 2:1 reward-to-risk plan mean?",
            "options": [
                {"key": "a", "text": "The target gap is twice the stop gap"},
                {"key": "b", "text": "The trader will feel calm"},
                {"key": "c", "text": "No stop is needed"},
                {"key": "d", "text": "The risk is zero"},
            ],
            "correct": "a",
            "explanation": "Reward-to-risk compares the target gap with the stop gap. It does not promise a win.",
        },
    ),
    "testing_and_review": (
        {
            "id": "testing_and_review_q1",
            "prompt": "What does a backtest show?",
            "options": [
                {"key": "a", "text": "Future profit"},
                {"key": "b", "text": "How fixed rules behaved on past data"},
                {"key": "c", "text": "A fixed win rate"},
                {"key": "d", "text": "That no risk exists"},
            ],
            "correct": "b",
            "explanation": "A backtest is a record of fixed rules on past data. It does not promise future results.",
        },
        {
            "id": "testing_and_review_q2",
            "prompt": "A strategy looks strong on all past data. What is the best next step?",
            "options": [
                {"key": "a", "text": "Go live with maximum size"},
                {"key": "b", "text": "Test it on out-of-sample or forward data"},
                {"key": "c", "text": "Publish it without more tests"},
                {"key": "d", "text": "Remove the stop"},
            ],
            "correct": "b",
            "explanation": "A rule tuned on all history can fit noise. Test on unseen data and a forward track before trusting it.",
        },
    ),
}

_COURSE_MODULES_BY_ID = {module["id"]: module for module in COURSE_MODULES}
_COURSE_LESSONS_BY_ID: dict[str, tuple[dict[str, Any], str]] = {}
for _module in COURSE_MODULES:
    for _lesson in _module["lessons"]:
        _COURSE_LESSONS_BY_ID[_lesson["id"]] = (_lesson, _module["id"])


def course_outline() -> dict[str, Any]:
    """Public course outline: module and lesson titles only, no answer keys."""
    return {
        "course_id": COURSE_ID,
        "version": COURSE_VERSION,
        "risk_warning": COURSE_RISK_WARNING,
        "pass_percent": COURSE_PASS_PERCENT,
        "review": dict(COURSE_REVIEW),
        "published": bool(COURSE_REVIEW["reviewer"]),
        "modules": [
            {
                "id": module["id"],
                "order": module["order"],
                "title": module["title"],
                "lessons": [
                    {"id": lesson["id"], "title": lesson["title"]}
                    for lesson in module["lessons"]
                ],
                "quiz_questions": len(COURSE_QUIZZES[module["id"]]),
            }
            for module in COURSE_MODULES
        ],
    }


def course_lesson(lesson_id: str, level: str = "beginner") -> dict[str, Any]:
    """Return one course lesson at the user's level. Facts do not change."""
    checked = _check_level(level)
    found = _COURSE_LESSONS_BY_ID.get(str(lesson_id or "").strip())
    if found is None:
        raise ValueError(f"Unknown lesson: {lesson_id}")
    lesson, module_id = found
    if "topic" in lesson:
        topic = lesson["topic"]
        base = lesson_for(topic, "beginner")
        depth = lesson_for(topic, checked)
        explanation = list(base["explanation"])
        deeper = " ".join(depth["explanation"]) if checked != "beginner" else None
        facts = list(base["facts"])
        next_step = lesson.get("next_step") or base["next_step"]
    else:
        explanation = list(lesson["explanation"])
        deeper = lesson.get("deeper") if checked != "beginner" else None
        facts = list(lesson["facts"])
        next_step = lesson["next_step"]
    return {
        "course_id": COURSE_ID,
        "version": COURSE_VERSION,
        "module_id": module_id,
        "lesson_id": lesson["id"],
        "title": lesson["title"],
        "level": checked,
        "goal": lesson.get("goal") or lesson["title"],
        "facts": facts,
        "explanation": explanation,
        "example": lesson["example"],
        "next_step": next_step,
        "deeper": deeper,
        "risk_warning": COURSE_RISK_WARNING,
        "source": "education",
    }


def course_quiz(module_id: str) -> list[dict[str, Any]]:
    """Return public module quiz questions without the answer key."""
    key = str(module_id or "").strip()
    questions = COURSE_QUIZZES.get(key)
    if questions is None:
        raise ValueError(f"Unknown module: {module_id}")
    return [
        {
            "id": item["id"],
            "module_id": key,
            "prompt": item["prompt"],
            "options": [dict(option) for option in item["options"]],
        }
        for item in questions
    ]


def grade_course_quiz(module_id: str, answers: dict[str, str] | list[dict[str, Any]]) -> dict[str, Any]:
    """Grade one module quiz on the server and return the result."""
    key = str(module_id or "").strip()
    questions = COURSE_QUIZZES.get(key)
    if questions is None:
        raise ValueError(f"Unknown module: {module_id}")
    if isinstance(answers, list):
        chosen_by_id = {
            str(item.get("question_id") or ""): str(item.get("chosen") or "")
            for item in answers
            if isinstance(item, dict)
        }
    elif isinstance(answers, dict):
        chosen_by_id = {str(qid): str(choice) for qid, choice in answers.items()}
    else:
        raise ValueError("Answers must be a list or a mapping.")
    results: list[dict[str, Any]] = []
    for question in questions:
        choice = chosen_by_id.get(question["id"], "").strip().lower()
        keys = {str(option["key"]) for option in question["options"]}
        if choice not in keys:
            raise ValueError("Choose one of the listed options for every question.")
        results.append(
            {
                "question_id": question["id"],
                "chosen": choice,
                "correct": choice == str(question["correct"]),
                "correct_option": str(question["correct"]),
                "explanation": question["explanation"],
            }
        )
    total = len(results)
    correct = sum(1 for item in results if item["correct"])
    score = round(correct / total * 100.0, 1) if total else 0.0
    return {
        "module_id": key,
        "correct": correct,
        "total": total,
        "score": score,
        "passed": score >= COURSE_PASS_PERCENT,
        "results": results,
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
