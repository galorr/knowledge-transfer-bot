from typing import Optional

from fastmcp import FastMCP

from app.core.config import MAX_TOP_K
from app.db.repository import VectorSearchRepository
from app.handover.repository import HandoverRepository

_repo = VectorSearchRepository()
_handover_repo = HandoverRepository()

mcp = FastMCP(
    name="knowledge-transfer",
    instructions=(
        "Search and retrieve knowledge about code repositories. "
        "Use search_codebase to find relevant files by natural-language description, "
        "get_app_context for full metadata about a specific app, "
        "list_apps to discover which repositories are available, "
        "save_handover to persist a session context handover note, "
        "get_handover to retrieve the latest handover for a namespace, "
        "and list_handovers to browse all handovers for a namespace."
    ),
)


@mcp.tool
def search_codebase(
    query: str,
    app_name: Optional[str] = None,
    top_k: int = 10,
    framework: Optional[str] = None,
) -> list[dict]:
    """
    Search repositories by natural-language description.

    Args:
        query:      Natural-language description or question about what you are looking for.
        app_name:   Restrict search to one application (recommended to bound memory usage).
        top_k:      Number of results to return (default 10, max 50).
        framework:  Optional filter: 'Angular', 'NestJS', 'Python', etc.

    Returns:
        Ranked list of dicts with file_path, app_name, framework, commit_sha,
        last_updated, chunk_index, chunk_text, questions,
        chunk_summary, summary, feature_flags, jira_context, github_context,
        confluence_context, datadog_context, nx_graph_context.
    """
    top_k = min(top_k, MAX_TOP_K)
    return _repo.search(query=query, app_name=app_name, top_k=top_k, framework=framework)


@mcp.tool
def get_app_context(app_name: str) -> dict:
    """
    Retrieve aggregated metadata for an application.

    Collects all context for the given app: GitHub PRs, commits, README summaries,
    Jira tickets, Confluence pages, feature flags, Datadog APM data, and Nx dependency
    graph summaries.

    Args:
        app_name: Exact application name (e.g. 'my-app').

    Returns:
        Dict with app_name, frameworks, commit_shas, last_updated,
        file_summaries (list of {file_path, summary, content, last_updated} — one per file),
        github_context, jira_context, confluence_context, feature_flags,
        datadog_context, nx_graph_context.
        Returns an empty dict if the app is not found.
    """
    return _repo.get_app_context(app_name=app_name)


@mcp.tool
def list_apps() -> list[dict]:
    """
    List all available applications with their metadata.

    Returns:
        List of dicts with app_name, project_type, team, repo_link,
        last_updated, frameworks.
    """
    return _repo.list_apps()


@mcp.tool
def save_handover(
    text: str,
    namespace: str,
    session: str,
    agent: str = "claude",
    meta: Optional[dict] = None,
) -> str:
    """
    Store a structured context handover note so a fresh session can resume with full context.

    The handover should follow this format:
      ## State — current branch, what's done, what's verified
      ## Key Files — bullet list of important files and why they matter
      ## Decisions — choices made and their rationale
      ## Next Steps — ordered, concrete next actions
      ## Open Questions — anything ambiguous or needing human input

    Args:
        text:      Full handover markdown (keep under ~400 words).
        namespace: Repo or project name (e.g. 'my-app').
        session:   Session identifier to group related handovers (e.g. 'auth-refactor').
        agent:     Name of the agent writing this handover (default: 'claude').
        meta:      Optional arbitrary metadata (e.g. {'ticket': 'PROJ-123'}).

    Returns:
        The stored document's ID string.
    """
    return _handover_repo.save_handover(
        text=text,
        namespace=namespace,
        session=session,
        agent=agent,
        meta=meta,
    )


@mcp.tool
def get_handover(
    namespace: str,
    session: Optional[str] = None,
) -> dict:
    """
    Retrieve the most recent context handover for a namespace (and optionally a session).

    Use this at the start of a fresh session to load prior context without replaying
    the full chat history.

    Args:
        namespace: Repo or project name (e.g. 'my-app').
        session:   Optional session filter. If omitted, returns the latest across all sessions.

    Returns:
        Dict with text, session, agent, ts, meta — or an empty dict if not found.
    """
    result = _handover_repo.get_latest_handover(namespace=namespace, session=session)
    return result or {}


@mcp.tool
def list_handovers(namespace: str) -> list[dict]:
    """
    List all context handover summaries for a namespace, newest first.

    Args:
        namespace: Repo or project name (e.g. 'my-app').

    Returns:
        List of dicts with session, agent, ts, and a 200-char text preview.
    """
    return _handover_repo.list_handovers(namespace=namespace)


if __name__ == "__main__":
    try:
        mcp.run()
    except KeyboardInterrupt:
        pass
    finally:
        _repo.close()
        _handover_repo.close()
