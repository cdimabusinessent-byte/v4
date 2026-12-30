"""Focused tests for member invite email delivery."""
from __future__ import annotations

import os
import smtplib

import pytest

from tests.test_members import make_db, owner_client, invite


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=15):
        self.host = host
        self.port = port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self):
        return None

    def login(self, username, password):
        return None

    def send_message(self, message):
        FakeSMTP.sent.append(message)


def test_invite_email_not_sent_without_smtp(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    body = invite(client, headers, "newmember@example.com", "TRADER")
    assert body["email_sent"] is False


def test_invite_email_sent_with_smtp(monkeypatch):
    FakeSMTP.sent = []
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_FROM", "no-reply@example.com")
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    body = invite(client, headers, "newmember2@example.com", "TRADER")
    assert body["email_sent"] is True
    assert len(FakeSMTP.sent) == 1
    assert "newmember2@example.com" in FakeSMTP.sent[0]["To"]