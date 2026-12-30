from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppUser, PersonalApiKey, Tenant, TenantEntitlement, TenantNotification
from app.services.api_keys import ApiKeyError, create_key, list_keys, revoke_key, verify_key
from app.services.entitlements import PlanRequired
from app.services.notifications import list_notifications, mark_read, notify
from app.services.plans import PLAN_CATALOG
from app.services.tenancy import CurrentPrincipal


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def _tenant(db, slug, plan):
    tenant = Tenant(id=f"tenant-{slug}", name=slug, status="ACTIVE")
    db.add(tenant)
    db.flush()
    spec = PLAN_CATALOG[plan]
    db.add(TenantEntitlement(
        tenant_id=tenant.id, plan_code=plan, status="ACTIVE", source="TEST",
        features_json=json.dumps(list(spec.features)), limits_json=json.dumps(dict(spec.limits)),
    ))
    db.flush()
    return tenant


def _user(db, tenant, email):
    user = AppUser(
        public_id=str(uuid.uuid4()), tenant_id=tenant.id, owner_id=f"owner-{email}",
        email=email, display_name=email.split("@")[0], password_hash="x", is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _principal(tenant, user):
    return CurrentPrincipal(user_id=user.id, user_public_id=user.public_id, tenant_id=tenant.id, role="OWNER", session_id=1, email=user.email, display_name=user.display_name)


def test_desk_user_creates_key_shown_once_then_hash_only(db):
    tenant = _tenant(db, "desk", "DESK")
    user = _user(db, tenant, "desk@example.com")
    principal = _principal(tenant, user)
    created = create_key(db, principal, "My laptop")
    assert created["key"].startswith("beacon_")
    row = db.query(PersonalApiKey).one()
    assert row.key_hash != created["key"]
    assert created["key"] not in row.key_hash
    assert verify_key(db, principal.scope, created["key"]) is not None
    listed = list_keys(db, principal)
    assert listed["keys"][0]["label"] == "My laptop"
    assert "key" not in listed["keys"][0]
    revoked = revoke_key(db, principal, row.id)
    assert revoked["status"] == "REVOKED"
    assert verify_key(db, principal.scope, created["key"]) is None


def test_paper_user_is_refused_api_keys(db):
    tenant = _tenant(db, "paper", "PAPER")
    user = _user(db, tenant, "paper@example.com")
    principal = _principal(tenant, user)
    with pytest.raises(PlanRequired):
        create_key(db, principal, "Nope")


def test_cross_tenant_key_cannot_be_revoked_or_read(db):
    desk = _tenant(db, "desk2", "DESK")
    other = _tenant(db, "other", "DESK")
    desk_user = _user(db, desk, "desk2@example.com")
    other_user = _user(db, other, "other@example.com")
    created = create_key(db, _principal(desk, desk_user), "Mine")
    row = db.query(PersonalApiKey).one()
    with pytest.raises(ApiKeyError):
        revoke_key(db, _principal(other, other_user), row.id)
    assert verify_key(db, _principal(other, other_user).scope, created["key"]) is None


def test_notifications_are_tenant_scoped_and_markable_read(db):
    tenant = _tenant(db, "notes", "PAPER")
    other = _tenant(db, "notes2", "PAPER")
    user = _user(db, tenant, "notes@example.com")
    principal = _principal(tenant, user)
    notify(db, tenant.id, "Trial ends soon", "Two days left.", "BILLING")
    notify(db, other.id, "Other tenant", "Secret.", "INFO")
    db.commit()
    listed = list_notifications(db, principal.scope)
    assert listed["unread_count"] == 1
    assert listed["notifications"][0]["title"] == "Trial ends soon"
    row = db.query(TenantNotification).filter_by(tenant_id=tenant.id).one()
    marked = mark_read(db, principal.scope, row.id)
    assert marked["is_read"] is True
    assert list_notifications(db, principal.scope)["unread_count"] == 0


def test_notification_categories_snooze_and_muted_preferences(db):
    from app.services.notifications import (
        get_preferences,
        notice_category,
        set_preferences,
        snooze,
    )

    tenant = _tenant(db, "alerts", "TRADER")
    user = _user(db, tenant, "alerts@example.com")
    principal = _principal(tenant, user)
    notify(db, tenant.id, "Card failed", "Fix the card.", "BILLING")
    notify(db, tenant.id, "High-impact event", "NFP soon.", "INTELLIGENCE")
    notify(db, tenant.id, "Near stop", "EURUSD near stop.", "AI_EVENT_NEAR_STOP")
    db.commit()
    assert notice_category("BILLING") == "billing"
    assert notice_category("INTELLIGENCE") == "event"
    assert notice_category("AI_EVENT_NEAR_STOP") == "risk"
    listed = list_notifications(db, principal.scope)
    assert listed["unread_count"] == 3
    assert {item["category"] for item in listed["notifications"]} == {"billing", "event", "risk"}
    counts = {item["key"]: item["count"] for item in listed["categories"]}
    assert counts["billing"] == 1 and counts["event"] == 1 and counts["risk"] == 1
    only = list_notifications(db, principal.scope, category="risk")
    assert [item["title"] for item in only["notifications"]] == ["Near stop"]
    assert only["unread_count"] == 3
    billing_row = next(item for item in listed["notifications"] if item["category"] == "billing")
    snoozed = snooze(db, principal.scope, billing_row["id"], 60)
    assert snoozed is not None and snoozed["is_snoozed"] is True
    after = list_notifications(db, principal.scope)
    assert after["unread_count"] == 2
    assert all(item["id"] != billing_row["id"] for item in after["notifications"])
    other_tenant = _tenant(db, "alerts2", "TRADER")
    other_user = _user(db, other_tenant, "alerts2@example.com")
    other_principal = _principal(other_tenant, other_user)
    assert snooze(db, other_principal.scope, billing_row["id"], 60) is None
    prefs = set_preferences(db, principal.scope, {"muted_categories": ["event", "unknown"]})
    assert prefs["muted_categories"] == ["event"]
    muted = list_notifications(db, principal.scope)
    assert all(item["category"] != "event" for item in muted["notifications"])
    assert get_preferences(db, principal.scope)["muted_categories"] == ["event"]


def test_public_pages_render_without_login():
    from app.main import create_app

    app = create_app()
    # Lifespan does not run in this client; give it the settings the
    # handlers read, the same way other page tests do.
    from app.config import get_settings
    app.state.settings = get_settings()
    from app.database import get_db as _get_db
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    app.dependency_overrides[_get_db] = lambda: session
    client = TestClient(app)
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 200
    assert "Sign In" in home.text
    assert "Explore the Platform" in home.text
    # The six-card platform summary was cut as repetitive. The sections
    # below it carry the same facts with more detail.
    assert "Everything Your Trading Workflow Needs." not in home.text
    assert 'class="feature-card"' not in home.text
    assert "dedicated Windows execution worker" in home.text
    assert "AI Strategy Research" in home.text and "Machine-Learning Risk Models" in home.text
    assert "Every Strategy Earns Its Place." in home.text
    assert "Each strategy passes five gates." in home.text
    for title in ("Research", "Backtesting", "Validation", "Paper Trading", "Active"):
        assert title in home.text
    assert "must improve your portfolio before it trades live" in home.text
    assert "AI models and RSI signals build candidate strategies" in home.text
    assert "data it has not seen" in home.text
    for number in ("Stage 01", "Stage 02", "Stage 03", "Stage 04", "Stage 05"):
        assert number in home.text
    assert "Don&rsquo;t Just Test Strategies. Understand Them." in home.text
    assert "Machine learning tests each strategy on data it has not seen." in home.text
    for label in ("Historical backtest results", "Walk-forward performance", "Monte Carlo simulation ranges", "Drawdown analysis", "Portfolio contribution"):
        assert label in home.text
    assert "Illustrative analytics." in home.text
    assert "Sample figures only. They are not a promise of future results." in home.text
    assert "Past performance does not guarantee future results" in home.text
    assert "Show research detail" in home.text
    assert "aria-controls=\"analytics-detail\"" in home.text
    assert "Control Is Built Into Every Trade." in home.text
    assert "Beacon integrates risk checks and execution safeguards into the trading workflow." in home.text
    for label in ("Pre-trade risk validation", "Entry, stop-loss and take-profit planning", "Position and exposure monitoring", "Emergency trading halt", "Controlled order execution"):
        assert label in home.text
    assert "Emergency halt" in home.text
    assert "Stop new entries when conditions require intervention while preserving the ability to manage and close existing positions." in home.text
    for label in ("New entries", "Existing positions", "Exit operations"):
        assert label in home.text
    for state in ("HALTED", "MANAGED", "ENABLED"):
        assert state in home.text
    assert "Trading foreign exchange involves significant risk." in home.text
    assert 'id="analytics-head" hidden' in home.text
    detail = home.text.split('id="analytics-detail"', 1)[1].split("</section>", 1)[0]
    assert 'id="analytics-detail" aria-label="Illustrative strategy analytics preview">' in home.text
    assert "hidden" not in home.text.split('id="analytics-detail"', 1)[1].split(">", 1)[0], (
        "without JavaScript the analytics panel must be visible; "
        "only the toggle head may start hidden"
    )
    assert "Historical backtest results" in detail
    assert "Illustrative analytics." in detail
    assert 'class="hero-actions"' in home.text
    assert home.text.index('hero-side reveal') < home.text.index('Portfolio overview')
    assert "Connected to MetaTrader 5. Engineered for Controlled Execution." in home.text
    assert "Beacon connects your trading intelligence to MetaTrader 5 through a dedicated Windows execution worker, keeping broker connectivity and order execution separate from the web application." in home.text
    for node in ("USER", "BEACON WEB APPLICATION", "SECURE JOB QUEUE", "MT5 WINDOWS WORKER", "METATRADER 5", "BROKER"):
        assert node in home.text
    assert home.text.index("USER") < home.text.index("BEACON WEB APPLICATION") < home.text.index("SECURE JOB QUEUE") < home.text.index("MT5 WINDOWS WORKER") < home.text.index("METATRADER 5") < home.text.index("BROKER")
    for highlight in ("Dedicated execution worker", "Queued trading instructions", "Separated web and execution responsibilities", "Automated order processing"):
        assert highlight in home.text
    assert "One Platform. Multiple Traders. Complete Visibility." in home.text
    assert "Each workspace keeps its own team and work." in home.text
    team_text = home.text.split('id="team"', 1)[1].split('id="pricing"', 1)[0]
    # Short team section: roles stay. The four preview cards (invitations,
    # notices, push) were cut as low relevance for solo traders.
    for label in ("Workspace management",):
        assert label in team_text
    for gone in ("Invitations", "In-app notices", "Push notifications", "Personal access"):
        assert gone not in team_text, f"cut team detail must stay cut: {gone!r}"
    for role in ("Owner.", "Admin.", "Trader.", "Viewer."):
        assert role in team_text
    assert "Illustrative workspace." in team_text
    for private_detail in (
        "Then hashed",
        "Keys manage keys?",
        "cannot create or revoke other keys",
        "does not move their home workspace",
        "An open invite holds one seat",
        "push payload",
    ):
        assert private_detail not in team_text
    assert "Choose Your Trading Environment." in home.text
    assert "Start with paper trading and unlock more advanced capabilities as your operation grows." in home.text
    pricing = home.text.split('id="pricing"', 1)[1]
    for card in ("Paper", "Trader", "$15", "Desk", "$149", "Enterprise", "Custom"):
        assert card in pricing
    for plan_text in (
        "For exploring Beacon and developing strategies.",
        "For individual traders looking for advanced trading tools.",
        "For traders and teams managing more advanced operations.",
        "For organizations requiring customized access and commercial arrangements.",
        "Compare plans",
        # Payment gateway list cut from the homepage pricing note.
    ):
        assert plan_text in pricing
    # Guard: homepage pricing cannot drift from app/services/plans.py.
    # Prices, limits and feature cells are derived from the catalog, so a
    # catalog change without a matching homepage change fails here.
    import re
    from app.services.plans import public_plan_payload

    payload = public_plan_payload()
    assert [plan["name"] for plan in payload] == ["Paper", "Trader", "Desk", "Enterprise"]

    def _money(cents):
        if cents % 100 == 0:
            return f"${cents // 100:,}"
        return f"${cents / 100:,.2f}"

    def _expected_price(plan):
        if plan["code"] == "ENTERPRISE":
            return "Custom"
        if plan["price_cents"] == 0:
            return "Free"
        return f"{_money(plan['price_cents'])} /month"

    card_chunks = re.findall(r'<article class="price-card[^"]*">(.*?)</article>', pricing, flags=re.S)
    assert len(card_chunks) == len(payload), "homepage must show one pricing card per catalog plan"
    for index, (plan, card) in enumerate(zip(payload, card_chunks)):
        assert plan["name"] in card, f"{plan['code']} card name drifted"
        if plan["price_cents"] == 0 and plan["code"] != "ENTERPRISE":
            assert "Free" in card, f"{plan['code']} card must show Free"
        elif plan["code"] == "ENTERPRISE":
            assert "Custom" in card, "Enterprise card must show Custom (price is negotiated, not in the catalog)"
        else:
            assert _money(plan["price_cents"]) in card, f"{plan['code']} card price drifted: expected {_money(plan['price_cents'])}"
            assert "/month" in card, f"{plan['code']} card must state the monthly interval"
        limits = plan["limits"]
        for key, label in (
            ("max_members", "member"),
            ("max_profiles", "MT5 profiles"),
            ("max_active_workers", "active worker"),
            ("research_runs_per_month", "research runs / month"),
        ):
            expected = f"<strong>{limits[key]:,}</strong>"
            assert expected in card, f"{plan['code']} card limit {key} drifted: expected {expected} ({label})"
        # Featured capabilities named on the card must match the catalog.
        # A card may name a feature directly, or inherit it through an
        # "All <lower plan> features" line when the lower plan has it.
        previous = payload[index - 1] if index else None
        inherited = f"All {previous['name']} features" if previous and f"All {previous['name']} features" in card else None

        def _card_has(label, feature):
            if label in card:
                return True
            return bool(inherited and feature in previous["features"])

        for label, feature in (
            ("Live broker execution", "exec.live"),
            ("Personal access keys", "api.access"),
            ("Remove Beacon branding", "branding"),
        ):
            if feature in plan["features"]:
                assert _card_has(label, feature), f"{plan['code']} card must name {label!r} (or inherit it via {inherited!r})"
            else:
                assert label not in card, f"{plan['code']} card must not promise {label!r}"
                assert not inherited or feature not in previous["features"]

    # Comparison table: every limit row and feature row is checked cell by cell.
    feature_rows = {
        "Paper execution": "exec.paper",
        "Live broker execution": "exec.live",
        "Scheduled automation": "exec.auto",
        "Portfolio backtests": "research.portfolio",
        "Measured risk (VaR)": "risk.var",
        "Personal access keys": "api.access",
        "Priority support": "support.priority",
        "Remove Beacon branding": "branding",
    }
    limit_rows = {
        "Members": "max_members",
        "MT5 profiles": "max_profiles",
        "Active workers": "max_active_workers",
        "Research runs / month": "research_runs_per_month",
    }
    table = pricing.split('class="price-table"', 1)[1] if 'class="price-table"' in pricing else pricing
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, flags=re.S)
    assert rows, "homepage pricing table not found"
    seen = set()
    for row in rows:
        header = re.search(r'<th scope="row">(.*?)</th>', row, flags=re.S)
        if not header:
            continue
        label = re.sub(r"<[^>]+>", "", header.group(1)).strip()
        cells = [re.sub(r"<[^>]+>", "", cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
        assert len(cells) == len(payload), f"table row {label!r} must have one cell per plan"
        seen.add(label)
        if label == "Price":
            expected_row = [_expected_price(plan) for plan in payload]
            assert cells == expected_row, f"table Price row drifted: {cells} != {expected_row}"
        elif label in limit_rows:
            key = limit_rows[label]
            expected_row = [f"{plan['limits'][key]:,}" for plan in payload]
            assert cells == expected_row, f"table {label} row drifted: {cells} != {expected_row}"
        elif label in feature_rows:
            code = feature_rows[label]
            for plan, cell in zip(payload, cells):
                included = code in plan["features"]
                expected = "Yes" if included else "—"
                assert cell == expected, f"table {label} for {plan['code']} drifted: {cell!r} != {expected!r} (feature {code})"
    for required_label in ("Price", *limit_rows, *feature_rows):
        assert required_label in seen, f"homepage pricing table is missing the {required_label!r} row"
    # Desktop and phone collapse: only the key rows show first, on every
    # screen. The server still sends every row (seven carry the extra
    # class), the body has an id, and the button starts hidden. Without
    # JavaScript no row is hidden, the same rule as Section 7. The collapse
    # rule lives outside the phone media query so desktop folds too.
    assert 'id="price-table-body"' in pricing
    assert pricing.count('class="price-row--extra"') == 7, "seven table rows must be marked as collapse extras"
    assert 'id="price-table-more" hidden' in pricing
    assert 'id="price-table-toggle"' in pricing
    assert 'aria-expanded="false" aria-controls="price-table-body"' in pricing
    assert "Show all plan features" in pricing
    assert "data-compact" not in pricing, "without JavaScript the table must not start compact"
    marketing_css = (Path(__file__).resolve().parent.parent / "app" / "static" / "css" / "marketing.css").read_text(encoding="utf-8")
    collapse_rule = ".price-table[data-compact] .price-row--extra { display: none; }"
    assert collapse_rule in marketing_css, "the collapse rule must exist"
    assert marketing_css.index(collapse_rule) < marketing_css.index("@media (max-width: 640px)", marketing_css.index(".price-grid")), "the collapse must apply on desktop, not only in the phone media query"
    marketing_js = (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "marketing.js").read_text(encoding="utf-8")
    assert "window.innerWidth <= 640" not in marketing_js.split("price-table-toggle")[0][-2000:], "price collapse must not be width-gated"
    assert "Built Around Discipline, Not Promises." in home.text
    trust = home.text.split('id="trust"', 1)[1] if 'id="trust"' in home.text else ""
    assert trust, "trust section id missing"
    # Trust cards merged from four to three short cards. The old titles
    # repeated the lifecycle, MT5 and risk sections.
    for title, body in (
        ("Checked before it trades", "Every strategy passes research, backtest, validation, and paper trading first."),
        ("Your broker stays separate", "The web app never talks to your broker."),
        ("Risk controls on every trade", "Each trade gets pre-trade checks, stop-loss and take-profit plans"),
    ):
        assert title in trust, f"trust card {title!r} missing"
        assert body in trust, f"trust card {title!r} body drifted"
    assert trust.count('class="trust-card"') == 3, "trust must hold three short cards"
    assert "Trading foreign exchange involves significant risk." in trust
    assert "Past performance does not guarantee future results" in trust
    for banned in ("guaranteed returns", "risk-free trading", "guarantee profits"):
        assert banned not in trust.lower(), f"trust section must not promise results: {banned!r}"
    # FAQ (brief section 13): the eight questions, in order, as keyboard-
    # friendly accordion buttons. Answers start visible server-side; JS
    # folds them, so without it nothing is hidden behind a dead button.
    assert 'id="faq"' in home.text, "faq section id missing"
    faq = home.text.split('id="faq"', 1)[1] if 'id="faq"' in home.text else ""
    assert faq, "faq section missing"
    faq_questions = (
        "What is Beacon?",
        "Does Beacon use AI and machine learning?",
        "Do I need a Windows computer to execute trades?",
        "How does automated trading work?",
        "What is strategy validation?",
        "How does Beacon protect my trading operations?",
        "What subscription plans are available?",
        "Does Beacon guarantee trading profits?",
    )
    positions = []
    for question in faq_questions:
        assert question in faq, f"faq question missing: {question!r}"
        positions.append(faq.index(question))
    assert positions == sorted(positions), "faq questions must appear in brief order"
    assert faq.count('class="faq-button"') == 8, "faq must have eight accordion buttons"
    for number in range(1, 9):
        assert f'aria-controls="faq-a{number}"' in faq, f"faq button {number} must control its panel"
        assert f'id="faq-a{number}"' in faq, f"faq panel {number} missing"
    assert "faq-a1\" hidden" not in faq, "without JavaScript the faq answers must stay visible"
    assert "does not talk to a broker directly" in faq.lower() or "does not talk to a broker" in faq.lower(), "faq must keep the web tier separate from the broker"
    assert "stops new entries" in faq.lower(), "faq must describe the halt as stopping new entries only"
    assert "does not promise profits" in faq.lower(), "faq must not promise profits"
    for banned in ("guaranteed returns", "risk-free trading"):
        assert banned not in faq.lower(), f"faq must not promise results: {banned!r}"
    faq_js = marketing_js.split("FAQ accordion (brief section 13)")[1] if "FAQ accordion (brief section 13)" in marketing_js else ""
    assert faq_js and "aria-expanded" in faq_js and "panel.hidden" in faq_js, "faq accordion JS must toggle panels"
    # Final call to action and footer (brief sections 14-15).
    assert 'id="get-started"' in home.text, "cta section id missing"
    assert "Your Next Trading Evolution Starts Here." in home.text
    assert "Research smarter. Validate strategies. Manage risk. Execute with Beacon." not in home.text
    assert "Get Started for Free" in home.text
    assert 'href="/register">Get Started for Free</a>' in home.text, "the final call to action must go to sign-up"
    assert "/register?plan=TRADER" in home.text and "/register?plan=DESK" in home.text and "/register?plan=PAPER" in home.text, "pricing cards must carry the picked plan to sign-up"
    assert 'href="#research" id="hero-explore"' in home.text, "Explore must point at the research section"
    assert 'href="#features"' not in home.text and 'id="cta-explore"' not in home.text, "the cut platform section and second CTA button must stay gone"
    assert 'class="cta-mark"' in home.text, "cta must carry the glowing beacon symbol"
    footer = home.text.split("<footer", 1)[1] if "<footer" in home.text else ""
    assert footer, "footer missing"
    assert "Intelligent Trading. Engineered for Precision." in footer
    for title in ("Platform", "Resources", "Legal"):
        assert title in footer, f"footer column {title!r} missing"
    for link in ("Overview", "Features", "Strategy Research", "Pricing", "Documentation", "Getting Started", "FAQ", "Support", "Terms of Service", "Privacy Policy", "Risk Disclosure"):
        assert link in footer, f"footer link {link!r} missing"
    assert 'href="/terms"' in footer
    assert 'href="/privacy"' in footer
    assert 'href="/#trust"' in footer
    assert "Copyright © 2026 Beacon. All rights reserved." in footer
    assert "Trading foreign exchange involves significant risk. Past performance does not guarantee future results." in footer
    # Mobile home: every middle section shows at once. There is no phone
    # hiding rule, no early head script and no Explore reveal class.
    # The Explore buttons keep their plain anchor links.
    # The trust cards form a sideways phone strip, and the auto-swipe
    # code moves that strip by itself, like the other phone strips.
    assert "phone-home" not in marketing_css, "the phone hiding rule must be gone"
    assert "js-mobile-home" not in marketing_css, "the phone hiding mark must be gone"
    assert ":not(.mobile-full)" not in marketing_css, "no section may hide on phones"
    assert "mobile-full" not in marketing_js, "the Explore reveal class must be gone"
    assert "js-mobile-home" not in marketing_js, "marketing.js must not set a phone mark"
    assert "marketing-early" not in home.text, "home must not load the early phone-home script"
    assert not (Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "marketing-early.js").exists(), "the early phone-home script file must be removed"
    assert 'class="site phone-home"' not in home.text, "the home body must be plain site"
    assert '<body class="site">' in home.text, "the home body must stay plain site"
    # /pricing reuses .pricing-m and must show it on phones too.
    pricing_body = client.get("/pricing").text
    assert '<body class="site">' in pricing_body, "/pricing body must stay plain site"
    assert 'class="pricing-m"' in pricing_body, "/pricing must keep its pricing section"
    assert pricing_body.count('<footer class="site-footer">') == 1, "/pricing must show exactly one footer"
    # Trust strip: phone CSS makes a sideways snap strip, and the
    # auto-swipe selector includes it, so it moves by itself.
    assert ".trust-grid::-webkit-scrollbar" in marketing_css, "trust strip must have a thin phone scrollbar"
    assert "flex: 0 0 min(82vw, 340px)" in marketing_css, "trust cards must size as strip cards on phones"
    assert '".lifecycle-rail, .trust-grid, .price-grid"' in marketing_js, "auto-swipe must include the trust and pricing card strips"
    assert "#hero-explore" not in marketing_js, "Explore must stay a plain anchor; no reveal code"
    # Pricing cards strip + collapsed team and table: cards scroll,
    # the table does not move and its extra rows stay collapsed.
    # the team preview starts folded behind its button.
    assert ".price-card:hover { transform: none; }" in marketing_css, "pricing strip must drop the hover lift on phones"
    assert ".price-table-shell" not in marketing_js, "auto-swipe must not move the pricing table"
    assert ".price-table { min-width: 0; font-size: 12.5px; }" in marketing_css, "pricing table must fit the phone width without moving"
    assert 'id="team-head" hidden' in home.text, "team button row must start hidden (no-JS fallback)"
    assert 'id="team-toggle" aria-expanded="false" aria-controls="team-detail"' in home.text, "team toggle must start collapsed"
    assert 'id="team-detail"' in home.text, "team preview must carry the detail id"
    assert 'foldSection("team-head"' in marketing_js, "JS must fold the team preview by default"
    # Risk and MT5 sections start folded; FAQ opens only one answer.
    assert 'id="risk-head" hidden' in home.text, "risk button row must start hidden (no-JS fallback)"
    assert 'id="risk-toggle" aria-expanded="false" aria-controls="risk-detail"' in home.text, "risk toggle must start collapsed"
    assert 'id="risk-detail"' in home.text, "risk detail must carry its id"
    assert 'id="mt5-head" hidden' in home.text, "mt5 button row must start hidden (no-JS fallback)"
    assert 'id="mt5-toggle" aria-expanded="false" aria-controls="mt5-detail"' in home.text, "mt5 toggle must start collapsed"
    assert 'id="mt5-detail"' in home.text, "mt5 detail must carry its id"
    assert 'foldSection("risk-head"' in marketing_js, "JS must fold the risk section by default"
    assert 'foldSection("mt5-head"' in marketing_js, "JS must fold the MT5 section by default"
    assert "closeOtherCollapsibles" in marketing_js, "opening any collapsible must close the open ones"
    assert "registerCollapsible" in marketing_js, "every collapsible must register in the one-open rule"
    assert 'detail.hidden = true' in marketing_js, "folded sections must start hidden with JavaScript"
    for section_id in ("research", "analytics", "risk", "mt5", "team", "pricing", "trust", "faq"):
        assert f'id="{section_id}"' in home.text, f"section {section_id} must stay in the page"
    assert 'id="features"' not in home.text, "the cut platform section must stay cut"
    assert home.text.index('class="hero-m"') < home.text.index('class="lifecycle-m"') < home.text.index('class="cta-m"')
    # The footer lives in one shared file. The marketing base, /pricing and
    # /login all include it. Home must not carry its own copy.
    home_template = (Path(__file__).resolve().parent.parent / "app" / "templates" / "marketing" / "home.html").read_text(encoding="utf-8")
    base_template = (Path(__file__).resolve().parent.parent / "app" / "templates" / "marketing" / "base.html").read_text(encoding="utf-8")
    assert "<footer" not in home_template, "home must not carry a second footer"
    footer_template = (Path(__file__).resolve().parent.parent / "app" / "templates" / "marketing" / "footer.html").read_text(encoding="utf-8")
    assert footer_template.count('<footer class="site-footer">') == 1, "the shared footer file must carry exactly one footer"
    assert '<footer' not in base_template, "base must include the shared footer, not copy it"
    assert base_template.count('{% include "marketing/footer.html" %}') == 1
    # The early head script is the first script in the file; the footer
    # include must still sit before marketing.js (the deferred body script).
    # marketing.js loads through static_url(), so the template carries the
    # helper call, not the literal /static/ path.
    assert base_template.index("</main>") < base_template.index('{% include "marketing/footer.html" %}') < base_template.index("<script src=\"{{ static_url('js/marketing.js') }}\"")
    assert 'href="/#faq"' in footer_template and 'href="/#trust"' in footer_template
    assert 'href="#platform"' not in footer_template.replace('href="/#platform"', ''), "footer anchors must work from any marketing page"
    # A bare page that extends the marketing base inherits the one footer.
    # The app registers static_url as a template global (app/api/pages.py
    # and app/api/dashboard.py); this bare render must do the same, or the
    # base fails on the helper call.
    from jinja2 import Environment, FileSystemLoader, TemplateNotFound
    from app.services.static_assets import static_url
    templates_dir = str(Path(__file__).resolve().parent.parent / "app" / "templates")
    env = Environment(loader=FileSystemLoader(templates_dir))
    env.globals["static_url"] = static_url
    bare_page = env.from_string('{% extends "marketing/base.html" %}{% block content %}<p>Bare page.</p>{% endblock %}').render()
    assert bare_page.count('<footer class="site-footer">') == 1, "a page extending the base must get exactly one footer"
    assert "Copyright © 2026 Beacon. All rights reserved." in bare_page
    # /login keeps its own template and includes the shared footer once.
    # /pricing now extends the marketing base, so it gets the header,
    # the phone menu, the footer and marketing.js from the base.
    login_template = (Path(__file__).resolve().parent.parent / "app" / "templates" / "login.html").read_text(encoding="utf-8")
    assert '<footer' not in login_template, "login.html must include the shared footer, not copy it"
    assert login_template.count('{% include "marketing/footer.html" %}') == 1, "login.html must include the shared footer once"
    assert login_template.index("</main>") < login_template.index('{% include "marketing/footer.html" %}'), "login footer must sit after the content"
    # login.html loads the footer styles through static_url(), like the base.
    assert "static_url('css/marketing.css')" in login_template, "login.html must load the footer styles"
    pricing_template = (Path(__file__).resolve().parent.parent / "app" / "templates" / "pricing.html").read_text(encoding="utf-8")
    assert pricing_template.strip().startswith('{% extends "marketing/base.html" %}'), "pricing must extend the marketing base"
    assert '<footer' not in pricing_template and 'class="site-header"' not in pricing_template and '{% include "marketing/footer.html" %}' not in pricing_template, "pricing gets the header and footer from the base, not from a copy"
    assert "tokens.css" not in pricing_template and "base.css" not in pricing_template and "components.css" not in pricing_template and "pages.css" not in pricing_template, "/pricing must use marketing styles only"
    assert '/register?plan=' in pricing_template and 'href="/login"' in pricing_template, "pricing plan buttons go to sign-up; Enterprise and Sign In stay on sign-in"
    # The base header links must work from any page that extends it.
    assert 'href="#platform"' not in base_template.replace('href="/#platform"', '') and 'href="#features"' not in base_template.replace('href="/#features"', '') and 'href="#research"' not in base_template.replace('href="/#research"', ''), "base section links must point at the home page, so they work from /pricing too"
    pricing_page = client.get("/pricing")
    assert pricing_page.status_code == 200
    assert pricing_page.text.count('<footer class="site-footer">') == 1, "/pricing must show exactly one footer"
    assert "Plans" in pricing_page.text and "Copyright © 2026 Beacon. All rights reserved." in pricing_page.text
    assert "Trading foreign exchange involves significant risk. Past performance does not guarantee future results." in pricing_page.text
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert login_page.text.count('<footer class="site-footer">') == 1, "/login must show exactly one footer"
    assert 'id="login-form"' in login_page.text, "/login must keep its sign-in form"
    assert "Copyright © 2026 Beacon. All rights reserved." in login_page.text
    status = client.get("/status")
    assert status.status_code == 200
    body = status.json()
    assert body["status"] == "operational"
    assert body["database"] == "ok"
    assert body["checked_at"]
    legal = client.get("/privacy")
    assert legal.status_code == 200
    assert "Privacy" in legal.text


def test_stale_session_cookie_stays_on_the_public_home():
    """An expired cookie must show the public home, not a private page."""
    from app.main import create_app
    from app.config import get_settings
    from app.database import get_db as _get_db
    from app.services.auth import MobileAuthService
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    app = create_app()
    settings = get_settings()
    app.state.settings = settings
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    app.dependency_overrides[_get_db] = lambda: session
    app.state.mobile_auth_service = MobileAuthService()
    client = TestClient(app)

    client.cookies.set(settings.saas_cookie_name, "stale-token")
    stale = client.get("/", follow_redirects=False)
    assert stale.status_code == 200, "a stale cookie must not redirect to the app"
    assert "Explore the Platform" in stale.text
    assert settings.saas_cookie_name in stale.headers.get("set-cookie", ""), "the stale cookie is cleared"


def _app_client(db):
    from app.main import create_app, get_db as _get_db
    from app.config import get_settings
    app = create_app()
    app.state.settings = get_settings()
    app.dependency_overrides[_get_db] = lambda: db
    # Lifespan does not run under TestClient without a context manager,
    # so the auth service the handlers read must be set by hand.
    from app.services.auth import MobileAuthService
    app.state.mobile_auth_service = MobileAuthService()
    client = TestClient(app)
    return app, client


def _signed_client(db, email="keyauth@example.com", plan="DESK"):
    from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
    from app.services.auth import MobileAuthService
    from app.services.plans import apply_plan
    tenant_id = MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(email=email, password="correct-horse-battery-staple", display_name=email.split("@")[0], device_name="test"),
    )["user"]["tenant_id"]
    apply_plan(db, tenant_id, plan, status="ACTIVE")
    db.commit()
    app, client = _app_client(db)
    login = MobileAuthService().login_user(db, MobileAuthLoginRequest(email=email, password="correct-horse-battery-staple"))
    return app, client, {"Authorization": f"Bearer {login['session']['token']}"}, tenant_id


def test_api_key_authenticates_me_and_notifications_write(db):
    app, client, session_headers, tenant_id = _signed_client(db)
    created = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Script"})
    assert created.status_code == 200, created.text
    raw_key = created.json()["key"]
    assert raw_key.startswith("beacon_")
    key_headers = {"Authorization": f"Bearer {raw_key}"}
    me = client.get("/api/me", headers=key_headers)
    assert me.status_code == 200, me.text
    assert me.json()["email"] == "keyauth@example.com"
    notes = client.get("/api/me/notifications", headers=key_headers)
    assert notes.status_code == 200, notes.text
    # A key must not manage keys.
    blocked_create = client.post("/api/me/api-keys", headers=key_headers, json={"label": "Nope"})
    assert blocked_create.status_code == 403
    assert client.post(f"/api/me/api-keys/{created.json()['id']}/revoke", headers=key_headers).status_code == 403
    # Session still works, and revoking with the session kills the key at once.
    revoked = client.post(f"/api/me/api-keys/{created.json()['id']}/revoke", headers=session_headers)
    assert revoked.status_code == 200
    dead = client.get("/api/me", headers=key_headers)
    assert dead.status_code == 401
    # A bad key is a clean 401, never a pass.
    assert client.get("/api/me", headers={"Authorization": "Bearer beacon_notreal"}).status_code == 401


def test_downgraded_key_stops_working_until_plan_restored(db):
    from app.services.plans import apply_plan

    app, client, session_headers, tenant_id = _signed_client(db, email="downgrade@example.com")
    created = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Script"})
    assert created.status_code == 200, created.text
    raw_key = created.json()["key"]
    key_headers = {"Authorization": f"Bearer {raw_key}"}
    assert client.get("/api/me", headers=key_headers).status_code == 200

    apply_plan(db, tenant_id, "PAPER", status="ACTIVE", source="TEST")
    db.commit()

    downgraded = client.get("/api/me", headers=key_headers)
    assert downgraded.status_code == 402, downgraded.text
    body = downgraded.json()
    assert body["code"] == "PLAN_REQUIRED"
    assert body["feature"] == "api.access"
    assert body["required_plans"] == ["DESK", "ENTERPRISE"]

    # Sign-in still works after a downgrade. The key row is not revoked.
    assert client.get("/api/me", headers=session_headers).status_code == 200
    row = db.query(PersonalApiKey).one()
    assert row.status == "ACTIVE"

    apply_plan(db, tenant_id, "DESK", status="ACTIVE", source="TEST")
    db.commit()
    assert client.get("/api/me", headers=key_headers).status_code == 200


def test_paid_webhook_writes_billing_notice(db):
    from tests.test_billing_gateways import paid_payload, settings, stripe_signature
    from app.services import billing
    tenant = _tenant(db, "paidnote", "PAPER")
    config = settings()
    raw = json.dumps(paid_payload(tenant.id)).encode()
    result = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "applied"
    db.expire_all()
    rows = db.query(TenantNotification).filter_by(tenant_id=tenant.id, kind="BILLING").all()
    assert any("Payment received" in row.title for row in rows)
    # A replay writes no second notice.
    again = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert again["status"] == "duplicate"
    db.expire_all()
    assert len(db.query(TenantNotification).filter_by(tenant_id=tenant.id, kind="BILLING").all()) == len(rows)


def test_failed_webhook_writes_payment_failed_notice(db):
    from tests.test_billing_gateways import settings, stripe_signature
    from app.services import billing
    tenant = _tenant(db, "failnote", "TRADER")
    payload = {
        "id": "evt_fail_note_1",
        "type": "invoice.payment_failed",
        "data": {"object": {"id": "in_fail_note", "customer": "cus_note", "subscription": "sub_note", "metadata": {"tenant_id": tenant.id, "plan_code": "TRADER"}}},
    }
    raw = json.dumps(payload).encode()
    result = billing.record_webhook(db, settings(), "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "applied"
    db.expire_all()
    rows = db.query(TenantNotification).filter_by(tenant_id=tenant.id, kind="BILLING").all()
    assert any("Payment failed" in row.title for row in rows)


def test_trial_end_and_dunning_write_notices(db):
    from datetime import UTC, datetime, timedelta
    from tests.test_billing_gateways import settings
    from app.services import billing
    from app.services.plans import apply_plan
    from app.models import Subscription
    tenant = _tenant(db, "trialnote", "DESK")
    tid = tenant.id
    sub = Subscription(tenant_id=tid, plan_code="DESK", status="TRIALING", trial_ends_at=datetime.now(UTC) - timedelta(minutes=1), provider="internal", seats=1)
    db.add(sub)
    db.commit()
    result = billing.run_maintenance(db, settings(), now=datetime.now(UTC))
    assert result["trials_ended"] == 1
    db.expire_all()
    rows = db.query(TenantNotification).filter_by(tenant_id=tid, kind="BILLING").all()
    assert any("Trial ended" in row.title for row in rows)

    other = _tenant(db, "dunnote", "DESK")
    oid = other.id
    apply_plan(db, oid, "DESK", status="ACTIVE")
    sub2 = db.get(Subscription, oid)
    sub2.status = "PAST_DUE"
    sub2.updated_at = datetime.now(UTC) - timedelta(days=30)
    db.add(sub2)
    db.commit()
    result2 = billing.run_maintenance(db, settings(), now=datetime.now(UTC))
    assert result2["dunning_read_only"] >= 1
    db.expire_all()
    rows2 = db.query(TenantNotification).filter_by(tenant_id=oid, kind="BILLING").all()
    assert any("read-only" in row.title for row in rows2)


def test_privacy_export_result_writes_notice(db):
    from app.models import TenantPrivacyRequest
    from app.services.privacy import PrivacyService
    from app.services.tenancy import TenantScope
    tenant = _tenant(db, "privnote", "PAPER")
    user = _user(db, tenant, "privnote@example.com")
    req = TenantPrivacyRequest(tenant_id=tenant.id, requested_by_user_id=user.id, request_type="EXPORT", status="PENDING")
    db.add(req)
    db.commit()
    scope = TenantScope(tenant_id=tenant.id, actor_user_id=user.id, actor_public_id=user.public_id, session_id=1, role="OWNER")
    state = PrivacyService().process_pending(db, scope)
    assert state and state[0]["status"] == "COMPLETED"
    db.expire_all()
    rows = db.query(TenantNotification).filter_by(tenant_id=tenant.id, kind="PRIVACY").all()
    assert any("export" in row.title.lower() for row in rows)


def test_downgraded_owner_can_list_and_revoke_but_not_create(db):
    # A downgrade must not lock the owner out of their own keys. They can
    # list and revoke by sign-in at once (a leaked key stays killable), but
    # creating a new key stays refused until a plan with api.access returns.
    from app.services.plans import apply_plan

    app, client, session_headers, tenant_id = _signed_client(db, email="downgrademanage@example.com")
    created = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Script"})
    assert created.status_code == 200, created.text
    raw_key = created.json()["key"]
    key_id = created.json()["id"]
    key_headers = {"Authorization": f"Bearer {raw_key}"}
    assert client.get("/api/me", headers=key_headers).status_code == 200

    apply_plan(db, tenant_id, "PAPER", status="ACTIVE", source="TEST")
    db.commit()

    # The refused downgraded attempt must not move the last-use stamp.
    db.expire_all()
    stamp = db.query(PersonalApiKey).one().last_used_at
    assert stamp is not None
    assert client.get("/api/me", headers=key_headers).status_code == 402
    db.expire_all()
    assert db.query(PersonalApiKey).one().last_used_at == stamp

    # List by sign-in still works and shows the key.
    listed = client.get("/api/me/api-keys", headers=session_headers)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["keys"]] == [key_id]

    # Create stays refused on Paper.
    blocked = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Nope"})
    assert blocked.status_code == 402, blocked.text
    assert blocked.json()["feature"] == "api.access"

    # Revoke by sign-in works at once on Paper.
    revoked = client.post(f"/api/me/api-keys/{key_id}/revoke", headers=session_headers)
    assert revoked.status_code == 200, revoked.text
    db.expire_all()
    assert db.query(PersonalApiKey).one().status == "REVOKED"

    # Restoring Desk does not revive a revoked key.
    apply_plan(db, tenant_id, "DESK", status="ACTIVE", source="TEST")
    db.commit()
    assert client.get("/api/me", headers=key_headers).status_code == 401


def test_key_login_stamps_last_used_only_after_success(db):
    from app.services.plans import apply_plan

    app, client, session_headers, tenant_id = _signed_client(db, email="lastused@example.com")
    created = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Script"})
    assert created.status_code == 200, created.text
    raw_key = created.json()["key"]
    key_headers = {"Authorization": f"Bearer {raw_key}"}
    assert client.get("/api/me", headers=key_headers).status_code == 200
    db.expire_all()
    assert db.query(PersonalApiKey).one().last_used_at is not None

    # A refused attempt after a downgrade must not move the stamp.
    stamp = db.query(PersonalApiKey).one().last_used_at
    apply_plan(db, tenant_id, "PAPER", status="ACTIVE", source="TEST")
    db.commit()
    assert client.get("/api/me", headers=key_headers).status_code == 402
    db.expire_all()
    assert db.query(PersonalApiKey).one().last_used_at == stamp
