"""Tests for publishing verdicts to GitHub.

No network: httpx is intercepted with a transport stub. These cover the parts
that would silently misbehave in CI — the 140-character status limit, choosing
the right mechanism for the token at hand, and surfacing API errors instead of
pretending the gate was published.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.github_gate import (
    CONTEXT,
    MAX_DESCRIPTION,
    GitHubGate,
    GitHubGateError,
    _summarize,
)

REPO = "minhtrix/datahub-model-guardian"
SHA = "a12ad560e3e338edbde1e3a7d1dace3d9bc42097"

BLOCKED = {
    "status": "BLOCKED",
    "missing_columns": ["email"],
    "violations": ["CRITICAL: Column 'email' was removed"],
    "direct_model_names": ["customer_ltv_model"],
    "impacted_model_names": ["customer_ltv_model"],
    "impacted_features": [
        {"source_column": "email", "feature": "email_domain", "transform": "SPLIT(email,'@')[1]"}
    ],
    "agent": {"ai_report": "report", "sql_patch": "ALTER TABLE customers ..."},
}

ALLOWED = {"status": "ALLOWED", "reason": "No downstream ML models found."}


class Capture:
    """Records the request and replies with a canned response."""

    def __init__(self, status=201, body=None):
        self.status = status
        self.body = body if body is not None else {"state": "failure", "url": "https://api/x"}
        self.request = None
        self.payload = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.request = request
        self.payload = json.loads(request.content)
        return httpx.Response(self.status, json=self.body)


@pytest.fixture
def intercept(monkeypatch):
    def install(capture):
        real_init = httpx.AsyncClient.__init__

        def patched(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(capture.handler)
            real_init(self, *a, **kw)

        monkeypatch.setattr(httpx.AsyncClient, "__init__", patched)
        return capture

    return install


def run(coro):
    return asyncio.run(coro)


def test_blocked_change_posts_a_failure_status(intercept, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_APP_TOKEN", raising=False)
    cap = intercept(Capture())

    out = run(GitHubGate(REPO).publish(SHA, BLOCKED))

    assert out["mechanism"] == "commit_status"
    assert cap.payload["state"] == "failure"
    assert cap.payload["context"] == CONTEXT
    assert f"/repos/{REPO}/statuses/{SHA}" in str(cap.request.url)


def test_allowed_change_posts_success(intercept, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_APP_TOKEN", raising=False)
    cap = intercept(Capture(body={"state": "success", "url": "u"}))

    run(GitHubGate(REPO).publish(SHA, ALLOWED))
    assert cap.payload["state"] == "success"


def test_description_never_exceeds_githubs_limit():
    """GitHub rejects or truncates past 140 chars; build it short ourselves."""
    huge = {
        **BLOCKED,
        "missing_columns": [f"column_{i}" for i in range(30)],
        "impacted_features": [
            {"source_column": f"c{i}", "feature": f"feature_number_{i}", "transform": "x"}
            for i in range(30)
        ],
    }
    assert len(_summarize(huge)) <= MAX_DESCRIPTION


def test_app_token_uses_check_runs_with_full_markdown(intercept, monkeypatch):
    """A user token cannot create check runs (403), an App token can."""
    monkeypatch.setenv("GITHUB_APP_TOKEN", "app-token")
    cap = intercept(Capture(body={"conclusion": "failure", "html_url": "https://gh/x"}))

    out = run(GitHubGate(REPO).publish(SHA, BLOCKED))

    assert out["mechanism"] == "check_run"
    assert "/check-runs" in str(cap.request.url)
    summary = cap.payload["output"]["summary"]
    assert "email_domain" in summary and "SPLIT(email,'@')[1]" in summary


def test_api_failure_is_raised_not_swallowed(intercept, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_APP_TOKEN", raising=False)
    intercept(Capture(status=422, body={"message": "No commit found for SHA"}))

    with pytest.raises(GitHubGateError, match="422"):
        run(GitHubGate(REPO).publish(SHA, BLOCKED))


def test_missing_token_is_an_actionable_error(monkeypatch):
    for var in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_APP_TOKEN"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(GitHubGateError, match="GITHUB_TOKEN"):
        run(GitHubGate(REPO).publish(SHA, BLOCKED))
