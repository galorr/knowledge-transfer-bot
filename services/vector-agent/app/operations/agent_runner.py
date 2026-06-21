import glob
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone

import anthropic
from bson import ObjectId

from app.core.config import (
    ANTHROPIC_MODEL,
    ANTHROPIC_API_KEY_ENV,
    ANTHROPIC_BASE_URL,
    AGENT_API_RETRIES,
    AGENT_MAX_TURNS,
    AGENT_MAX_VECTORS,
    AGENT_TIMEOUT_SECONDS,
    AGENT_MAX_TOKENS,
    BASH_TIMEOUT_SECONDS,
    CHECKPOINT_INTERVAL_VECTORS,
    COMMIT_SHA_SHORT_LENGTH,
    KT_DIR_ENV,
    KT_OUT_DIR_ENV,
    KT_SKILL_MD_ENV,
    KT_OUT_DIR_DEFAULT,
    SKILL_MD_PATH,
    load_skill_prompt,
)
from app.core.constants import (
    BASH_TOOL,
    READ_TOOL,
    GLOB_TOOL,
    TOOL_NAME_BASH,
    TOOL_NAME_READ,
    TOOL_NAME_GLOB,
    RUN_STATUS_RUNNING,
    RUN_STATUS_COMPLETED,
    RUN_STATUS_FAILED,
    RUN_STATUS_CAPPED,
    CAP_REASON_TIMEOUT,
    CAP_REASON_MAX_TURNS,
    CAP_REASON_MAX_VECTORS,
    F_APP_NAME,
    F_COMMIT_SHA,
    F_ORIGIN_TYPE,
    F_STATUS,
    F_STARTED_AT,
    F_TURNS,
    F_VECTORS_INSERTED,
    F_LAST_FILE,
    F_CAP_REASON,
    F_ERRORS,
    F_DURATION_SECONDS,
    F_WHITELIST_REPO_ID,
)
from app.core.enums import OriginType
from app.db.repository import MongoRepository

# Pattern emitted by embed_and_upsert.sh: "RESULT <app>: N upserted / M up-to-date / P failed"
_RESULT_RE = re.compile(r"RESULT\s+\S+:\s+(\d+)\s+upserted")

_SYSTEM_PROMPT_SUFFIX = """
## Runtime environment set by the orchestrator

The following shell environment variables are already exported and available to every
Bash command you run. Do NOT override them.

- KT_DIR={kt_dir}       # root of the kt-coworker tooling (embed_and_upsert.sh lives here)
- KT_OUT_DIR={kt_out_dir}   # staging directory for chunks.json files
- KT_SKILL_MD={kt_skill_md} # path to this SKILL.md — pass as SKILL_MD in subagent prompts

The repository has already been cloned. Your working directory IS the repo:
- REPO_DIR (cwd): {repo_dir}
- App name: {app_name}
- Commit SHA: {commit_sha}
- Detected framework: {framework}
{optional_fields}
Fields listed as "not provided" should be skipped gracefully — do not guess values.
"""


def _build_optional_fields(
    project_path: str | None,
    team: str | None,
    jira_project_key: str | None,
    confluence_space_key: str | None,
) -> str:
    lines = []
    if project_path:
        lines.append(f"- Project path (monorepo sub-root): {project_path}")
    if team:
        lines.append(f"- Owning team: {team}")
    if jira_project_key:
        lines.append(f"- Jira project key: {jira_project_key}")
    if confluence_space_key:
        lines.append(f"- Confluence space key: {confluence_space_key}")
    return "\n".join(lines) if lines else "- No additional metadata provided."

_RETRYABLE = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,
    anthropic.InternalServerError,
)


def _log(level: str, app: str, event: str, **kw) -> None:
    print(json.dumps({"level": level, "app": app, "event": event, **kw}, default=str), flush=True)


class AgentRunner:
    def __init__(self, repository: MongoRepository):
        self._repository = repository
        self._client = anthropic.Anthropic(
            api_key=os.getenv(ANTHROPIC_API_KEY_ENV),
            base_url=ANTHROPIC_BASE_URL,
        )

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        repo_dir: str,
        app_name: str,
        commit_sha: str,
        framework: str,
        origin_type: OriginType = OriginType.GIT,
        whitelist_repo_id: ObjectId | None = None,
        project_type: str | None = None,
        project_path: str | None = None,
        team: str | None = None,
        jira_project_key: str | None = None,
        confluence_space_key: str | None = None,
    ) -> int:
        started_at = datetime.now(timezone.utc)

        agent_run_id = self._repository.upsert_run_checkpoint(app_name, commit_sha, {
            F_STATUS: RUN_STATUS_RUNNING,
            F_ORIGIN_TYPE: origin_type.value,
            F_STARTED_AT: started_at,
            F_TURNS: 0,
            F_VECTORS_INSERTED: 0,
            F_LAST_FILE: None,
            F_CAP_REASON: None,
            F_ERRORS: [],
            F_WHITELIST_REPO_ID: whitelist_repo_id,
        })
        _log("info", app_name, "run_start", commit=commit_sha[:COMMIT_SHA_SHORT_LENGTH], framework=framework,
             origin_type=origin_type.value,
             timeout=AGENT_TIMEOUT_SECONDS, max_turns=AGENT_MAX_TURNS, max_vectors=AGENT_MAX_VECTORS)

        try:
            vectors = self._run_loop(
                repo_dir, app_name, commit_sha, framework, started_at,
                origin_type=origin_type,
                agent_run_id=agent_run_id,
                whitelist_repo_id=whitelist_repo_id,
                project_type=project_type,
                project_path=project_path,
                team=team,
                jira_project_key=jira_project_key,
                confluence_space_key=confluence_space_key,
            )
        except Exception as exc:
            duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
            _log("error", app_name, "run_failed", error=str(exc), duration=duration)
            self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                F_STATUS: RUN_STATUS_FAILED,
                F_DURATION_SECONDS: duration,
            })
            self._repository.append_run_error(app_name, commit_sha, str(exc))
            raise

        return vectors

    # ------------------------------------------------------------------
    # Internal loop
    # ------------------------------------------------------------------

    def _run_loop(
        self,
        repo_dir: str,
        app_name: str,
        commit_sha: str,
        framework: str,
        started_at: datetime,
        origin_type: OriginType = OriginType.GIT,
        agent_run_id: ObjectId | None = None,
        whitelist_repo_id: ObjectId | None = None,
        project_type: str | None = None,
        project_path: str | None = None,
        team: str | None = None,
        jira_project_key: str | None = None,
        confluence_space_key: str | None = None,
    ) -> int:
        kt_dir = os.getenv(KT_DIR_ENV) or ""
        if not kt_dir:
            _log("warn", app_name, "kt_dir_not_set",
                 hint=f"embed_and_upsert.sh will fail; export {KT_DIR_ENV}=<path>")
        kt_out_dir = os.getenv(KT_OUT_DIR_ENV, KT_OUT_DIR_DEFAULT)
        kt_skill_md = os.getenv(KT_SKILL_MD_ENV, str(SKILL_MD_PATH))

        system_prompt = load_skill_prompt() + _SYSTEM_PROMPT_SUFFIX.format(
            kt_dir=kt_dir,
            kt_out_dir=kt_out_dir,
            kt_skill_md=kt_skill_md,
            repo_dir=repo_dir,
            app_name=app_name,
            commit_sha=commit_sha,
            framework=framework,
            optional_fields=_build_optional_fields(
                project_path=project_path,
                team=team,
                jira_project_key=jira_project_key,
                confluence_space_key=confluence_space_key,
            ),
        )

        # Scope argument: use project_path if provided (monorepo), else whole-repo run.
        scope_arg = project_path if project_path else ""
        messages = [{
            "role": "user",
            "content": (
                f"Vectorize '{app_name}'"
                + (f" — scope: {scope_arg}" if scope_arg else "")
                + f" (commit {commit_sha[:COMMIT_SHA_SHORT_LENGTH]}, framework {framework})."
            ),
        }]

        vectors_inserted = 0
        _last_checkpoint = 0
        turn = 0
        timed_out = False

        def _on_timeout():
            nonlocal timed_out
            timed_out = True

        timer = threading.Timer(AGENT_TIMEOUT_SECONDS, _on_timeout)
        timer.start()

        try:
            while True:
                # --- guard checks ---
                if timed_out:
                    duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                    _log("warn", app_name, "timeout",
                         turns=turn, vectors=vectors_inserted, duration=duration)
                    self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                        F_STATUS: RUN_STATUS_CAPPED,
                        F_CAP_REASON: CAP_REASON_TIMEOUT,
                        F_TURNS: turn,
                        F_VECTORS_INSERTED: vectors_inserted,
                        F_DURATION_SECONDS: duration,
                    })
                    break

                if turn >= AGENT_MAX_TURNS:
                    duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                    _log("warn", app_name, "max_turns_reached",
                         turns=turn, vectors=vectors_inserted, duration=duration)
                    self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                        F_STATUS: RUN_STATUS_CAPPED,
                        F_CAP_REASON: CAP_REASON_MAX_TURNS,
                        F_TURNS: turn,
                        F_VECTORS_INSERTED: vectors_inserted,
                        F_DURATION_SECONDS: duration,
                    })
                    break

                if vectors_inserted >= AGENT_MAX_VECTORS:
                    duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                    _log("warn", app_name, "max_vectors_reached",
                         turns=turn, vectors=vectors_inserted, duration=duration)
                    self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                        F_STATUS: RUN_STATUS_CAPPED,
                        F_CAP_REASON: CAP_REASON_MAX_VECTORS,
                        F_TURNS: turn,
                        F_VECTORS_INSERTED: vectors_inserted,
                        F_DURATION_SECONDS: duration,
                    })
                    break

                _log("debug", app_name, "turn_start", turn=turn, vectors=vectors_inserted)

                response = self._call_with_retry(
                    app_name=app_name,
                    model=ANTHROPIC_MODEL,
                    max_tokens=AGENT_MAX_TOKENS,
                    system=system_prompt,
                    tools=[BASH_TOOL, READ_TOOL, GLOB_TOOL],
                    messages=messages,
                )
                turn += 1

                messages.append({"role": "assistant", "content": response.content})

                if response.stop_reason == "end_turn":
                    duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                    _log("info", app_name, "run_complete",
                         turns=turn, vectors=vectors_inserted, duration=duration)
                    self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                        F_STATUS: RUN_STATUS_COMPLETED,
                        F_TURNS: turn,
                        F_VECTORS_INSERTED: vectors_inserted,
                        F_DURATION_SECONDS: duration,
                    })
                    break

                if response.stop_reason != "tool_use":
                    duration = round((datetime.now(timezone.utc) - started_at).total_seconds(), 1)
                    _log("warn", app_name, "unexpected_stop_reason",
                         stop_reason=response.stop_reason, turn=turn)
                    self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                        F_STATUS: RUN_STATUS_FAILED,
                        F_TURNS: turn,
                        F_VECTORS_INSERTED: vectors_inserted,
                        F_DURATION_SECONDS: duration,
                    })
                    break

                # --- process tool calls ---
                tool_results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue

                    if block.name in (TOOL_NAME_BASH, TOOL_NAME_BASH.lower()):
                        result = self._handle_bash(block.input, repo_dir)
                        # Count upserted chunks from embed_and_upsert.sh RESULT lines.
                        output = result.get("output", "")
                        for m in _RESULT_RE.finditer(output):
                            vectors_inserted += int(m.group(1))
                        if vectors_inserted - _last_checkpoint >= CHECKPOINT_INTERVAL_VECTORS:
                            self._repository.upsert_run_checkpoint(app_name, commit_sha, {
                                F_STATUS: RUN_STATUS_RUNNING,
                                F_TURNS: turn,
                                F_VECTORS_INSERTED: vectors_inserted,
                                F_LAST_FILE: None,
                            })
                            _last_checkpoint = vectors_inserted
                    elif block.name in (TOOL_NAME_READ, TOOL_NAME_READ.lower()):
                        result = self._handle_read(block.input, repo_dir)
                    elif block.name in (TOOL_NAME_GLOB, TOOL_NAME_GLOB.lower()):
                        result = self._handle_glob(block.input, repo_dir)
                    else:
                        result = {"error": f"Unknown tool: {block.name}"}
                        _log("warn", app_name, "unknown_tool", tool=block.name, turn=turn)

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(result),
                    })

                tool_names = [
                    b.name for b in response.content if b.type == "tool_use"
                ]
                _log("info", app_name, "turn_complete",
                     turn=turn, vectors=vectors_inserted,
                     tool_calls=len(tool_results), tools=tool_names)
                messages.append({"role": "user", "content": tool_results})

        finally:
            timer.cancel()

        return vectors_inserted

    # ------------------------------------------------------------------
    # Retry wrapper
    # ------------------------------------------------------------------

    def _call_with_retry(self, app_name: str, **kwargs) -> anthropic.types.Message:
        for attempt in range(AGENT_API_RETRIES):
            try:
                with self._client.messages.stream(**kwargs) as stream:
                    return stream.get_final_message()
            except _RETRYABLE as exc:
                if attempt == AGENT_API_RETRIES - 1:
                    raise
                delay = 2 ** (attempt + 1)
                _log("warn", app_name, "api_retry",
                     attempt=attempt + 1, delay_seconds=delay,
                     error_type=type(exc).__name__, error=str(exc))
                time.sleep(delay)

    # ------------------------------------------------------------------
    # Filesystem tool handlers
    # ------------------------------------------------------------------

    @staticmethod
    def _handle_bash(inputs: dict, repo_dir: str) -> dict:
        command = inputs.get("command", "")
        if not command:
            return {"error": "command is required"}
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=repo_dir,
                capture_output=True,
                text=True,
                timeout=BASH_TIMEOUT_SECONDS,
            )
            output = proc.stdout + proc.stderr
            return {"output": output, "exit_code": proc.returncode}
        except subprocess.TimeoutExpired:
            return {"error": f"command timed out after {BASH_TIMEOUT_SECONDS}s"}
        except Exception as exc:
            return {"error": str(exc)}

    @staticmethod
    def _handle_read(inputs: dict, repo_dir: str) -> dict:
        file_path = inputs.get("file_path", "")
        if not file_path:
            return {"error": "file_path is required"}
        path = file_path if os.path.isabs(file_path) else os.path.join(repo_dir, file_path)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return {"content": f.read()}
        except FileNotFoundError:
            return {"error": f"File not found: {file_path}"}
        except Exception as exc:
            return {"error": str(exc)}

    @staticmethod
    def _handle_glob(inputs: dict, repo_dir: str) -> dict:
        pattern = inputs.get("pattern", "")
        if not pattern:
            return {"error": "pattern is required"}
        full_pattern = pattern if os.path.isabs(pattern) else os.path.join(repo_dir, pattern)
        try:
            matches = glob.glob(full_pattern, recursive=True)
            rel_matches = [os.path.relpath(m, repo_dir) for m in matches]
            return {"files": rel_matches}
        except Exception as exc:
            return {"error": str(exc)}
