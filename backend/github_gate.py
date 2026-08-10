"""
Publish a Model Guardian verdict onto a real GitHub commit, so a breaking
schema change blocks the merge button rather than a mock panel in our own UI.

Two mechanisms, picked automatically:

* **Commit Status** (default). Works with an ordinary user token that has the
  `repo` scope. Combined with a branch protection rule that marks
  `model-guardian/schema` as required, a `failure` status makes the merge
  button unavailable. This is the path judges can reproduce without installing
  anything.
* **Check Run** (when `GITHUB_APP_TOKEN` is set). Richer: the full agent report
  renders as markdown on the Checks tab. GitHub refuses check-run creation from
  user tokens — the API answers 403 "You must authenticate via a GitHub App" —
  so this only engages for a real App installation.

The token is read from the environment and never logged or persisted.
"""

import logging
import os
from typing import Any, Dict, Optional

import httpx

log = logging.getLogger(__name__)

API = "https://api.github.com"
CONTEXT = "model-guardian/schema"

# GitHub truncates commit status descriptions at 140 characters.
MAX_DESCRIPTION = 140


class GitHubGateError(RuntimeError):
    """Raised when the verdict could not be published to GitHub."""


def _token() -> Optional[str]:
    return os.environ.get("GITHUB_APP_TOKEN") or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")


def _summarize(report: Dict[str, Any]) -> str:
    """One line that fits GitHub's 140-character status description."""
    if report.get("status") != "BLOCKED":
        # An override is not the same as "nothing was wrong" — say which it was,
        # so the green check does not misrepresent an accepted risk.
        reason = report.get("reason") or "No downstream ML impact found."
        return reason[: MAX_DESCRIPTION - 1] + "…" if len(reason) > MAX_DESCRIPTION else reason

    features = report.get("impacted_features") or []
    models = report.get("direct_model_names") or report.get("impacted_model_names") or []
    columns = ", ".join(report.get("missing_columns") or [])

    if features:
        names = ", ".join(f["feature"] for f in features)
        text = f"Dropping {columns} destroys feature(s) {names}; breaks {', '.join(models)}"
    else:
        text = f"Dropping {columns} breaks {', '.join(models)}"

    return text[: MAX_DESCRIPTION - 1] + "…" if len(text) > MAX_DESCRIPTION else text


def _markdown(report: Dict[str, Any]) -> str:
    """Full report for the Checks tab (App tokens only)."""
    agent = report.get("agent", {})
    lines = ["## Model Guardian blocked this change", ""]
    for v in report.get("violations", []):
        lines.append(f"- {v}")

    features = report.get("impacted_features") or []
    if features:
        lines += ["", "### Features that stop being computable", "",
                  "| Column | Feature | Transform |", "|---|---|---|"]
        for f in features:
            lines.append(f"| `{f['source_column']}` | `{f['feature']}` | `{f['transform']}` |")

    confirmed = report.get("direct_model_names") or []
    if confirmed:
        lines += ["", f"**Models confirmed affected:** {', '.join(confirmed)}", ""]

    if agent.get("ai_report"):
        lines += ["### Analysis", "", agent["ai_report"], ""]
    if agent.get("sql_patch"):
        lines += ["### Suggested alternative", "", "```sql", agent["sql_patch"], "```"]

    return "\n".join(lines)


class GitHubGate:
    """Publishes verdicts to a GitHub repository."""

    def __init__(self, repo: str, token: Optional[str] = None, timeout: float = 15.0):
        self.repo = repo
        self.token = token or _token()
        self.timeout = timeout
        self.is_app_token = bool(os.environ.get("GITHUB_APP_TOKEN"))

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def publish(self, commit_sha: str, report: Dict[str, Any],
                      target_url: Optional[str] = None) -> Dict[str, Any]:
        """Publish the verdict for `commit_sha`.

        Returns {"mechanism": "check_run"|"commit_status", "state": str, "url": str}.
        Raises GitHubGateError with the API's own message on failure, so a CI
        operator can see why the gate did not appear.
        """
        if not self.token:
            raise GitHubGateError(
                "No GitHub token. Set GITHUB_TOKEN (repo scope) to publish verdicts."
            )

        blocked = report.get("status") == "BLOCKED"

        if self.is_app_token:
            return await self._create_check_run(commit_sha, report, blocked, target_url)
        return await self._create_commit_status(commit_sha, report, blocked, target_url)

    async def _create_commit_status(self, sha: str, report: Dict[str, Any],
                                    blocked: bool, target_url: Optional[str]) -> Dict[str, Any]:
        payload = {
            "state": "failure" if blocked else "success",
            "context": CONTEXT,
            "description": _summarize(report),
        }
        if target_url:
            payload["target_url"] = target_url

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            r = await client.post(
                f"{API}/repos/{self.repo}/statuses/{sha}",
                headers=self._headers(), json=payload,
            )
        if r.status_code >= 400:
            raise GitHubGateError(f"GitHub returned {r.status_code}: {r.text[:300]}")

        data = r.json()
        log.info(f"Published {payload['state']} status to {self.repo}@{sha[:8]}")
        return {"mechanism": "commit_status", "state": data.get("state"), "url": data.get("url")}

    async def _create_check_run(self, sha: str, report: Dict[str, Any],
                                blocked: bool, target_url: Optional[str]) -> Dict[str, Any]:
        payload = {
            "name": CONTEXT,
            "head_sha": sha,
            "status": "completed",
            "conclusion": "failure" if blocked else "success",
            "output": {
                "title": _summarize(report),
                "summary": _markdown(report) if blocked else "No downstream ML impact found.",
            },
        }
        if target_url:
            payload["details_url"] = target_url

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            r = await client.post(
                f"{API}/repos/{self.repo}/check-runs",
                headers=self._headers(), json=payload,
            )
        if r.status_code >= 400:
            raise GitHubGateError(f"GitHub returned {r.status_code}: {r.text[:300]}")

        data = r.json()
        return {"mechanism": "check_run", "state": data.get("conclusion"), "url": data.get("html_url")}
