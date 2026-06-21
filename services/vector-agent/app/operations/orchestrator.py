import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone

from git import Repo

from app.core.config import (
    CLONE_TIMEOUT_SECONDS,
    GIT_CLONE_DEPTH,
    COMMIT_SHA_SHORT_LENGTH,
    GIT_TOKEN_ENV,
    GIT_TERMINAL_PROMPT_ENV,
    GIT_ASKPASS_ENV,
)
from app.core.enums import OriginType
from app.db.repository import MongoRepository
from app.operations.scanner import RepoScanner
from app.operations.agent_runner import AgentRunner

# Disable any interactive git prompts — clone fails fast instead of hanging.
os.environ.setdefault(GIT_TERMINAL_PROMPT_ENV, "0")


def _log(level: str, event: str, **kw) -> None:
    print(json.dumps({"level": level, "event": event, **kw}, default=str), flush=True)


def _redact_url(s: str) -> str:
    return re.sub(r'https://[^@]+@', 'https://<redacted>@', s)


class Orchestrator:
    def __init__(self):
        self._repo = MongoRepository()
        self._scanner = RepoScanner()
        self._agent = AgentRunner(self._repo)

    def run(self):
        _log("info", "orchestrator_start")

        repositories = self._repo.get_whitelisted_repositories()
        if not repositories:
            _log("info", "orchestrator_no_repos")
            self._repo.close()
            return

        _log("info", "orchestrator_repos_found", count=len(repositories))

        failed = []
        for repo_info in repositories:
            success = self._process_repository(repo_info)
            if not success:
                failed.append(repo_info.get("app_name", str(repo_info["_id"])))

        self._repo.close()

        if failed:
            _log("error", "orchestrator_finished_with_errors", failed=failed)
            sys.exit(1)

        _log("info", "orchestrator_finished")

    @staticmethod
    def _inject_git_token(repo_link: str) -> str:
        token = os.getenv(GIT_TOKEN_ENV)
        if not token or not repo_link.startswith("https://"):
            return repo_link
        # Insert token into https://<host>/... → https://oauth2:<token>@<host>/...
        return repo_link.replace("https://", f"https://oauth2:{token}@", 1)

    def _process_repository(self, repo_info: dict) -> bool:
        raw_link = repo_info["repo_link"]
        app_name = repo_info["app_name"]
        repo_link = self._inject_git_token(raw_link)
        started_at = datetime.now(timezone.utc)

        _log("info", "repo_start", app=app_name)

        with tempfile.TemporaryDirectory() as temp_dir:
            try:
                git_repo = Repo.clone_from(
                    repo_link,
                    temp_dir,
                    env={GIT_TERMINAL_PROMPT_ENV: "0", GIT_ASKPASS_ENV: "echo"},
                    depth=GIT_CLONE_DEPTH,
                    kill_after_timeout=CLONE_TIMEOUT_SECONDS,
                )
                commit_sha = git_repo.head.commit.hexsha
                framework = self._scanner.detect_framework(temp_dir)

                _log("info", "repo_cloned",
                     app=app_name, commit=commit_sha[:COMMIT_SHA_SHORT_LENGTH], framework=framework.value)

                vectors = self._agent.run(
                    repo_dir=temp_dir,
                    app_name=app_name,
                    commit_sha=commit_sha,
                    framework=framework.value,
                    origin_type=OriginType.GIT,
                    whitelist_repo_id=repo_info.get("_id"),
                    project_type=repo_info.get("project_type"),
                    project_path=repo_info.get("project_path"),
                    team=repo_info.get("team"),
                    jira_project_key=repo_info.get("jira_project_key"),
                    confluence_space_key=repo_info.get("confluence_space_key"),
                )

                duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                _log("info", "repo_complete",
                     app=app_name, vectors=vectors, duration=duration)
                self._repo.mark_repo_last_run(raw_link)
                return True

            except Exception as exc:
                duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                _log("error", "repo_failed",
                     app=app_name, error=_redact_url(str(exc)), duration=duration)
                return False
