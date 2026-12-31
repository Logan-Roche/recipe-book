"""Recipe search with the Claude Agent SDK. Used only for search, never extraction.

query() starts the SDK's bundled `claude` CLI as a subprocess, gives it the
options below, and yields messages as the agent works. The last message is a
ResultMessage; with output_format set, the answer is in its structured_output.
"""

import asyncio
import tempfile
from dataclasses import dataclass, field
from typing import Literal

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
from pydantic import BaseModel, Field, ValidationError

from app.extract import MODEL
from app.fetch import FetchError, fetch_page
from app.search_prompt import SYSTEM_PROMPT
from app.search_tool import FULL_TOOL_NAME, SERVER_NAME, make_book_server, recipe_titles

MAX_TURNS = 25
MAX_BUDGET_USD = 1.50  # the SDK's own estimate; it can go a little over
TIMEOUT_S = 420  # Cloud Run's request timeout is raised to 600 s for this


class CandidateMacros(BaseModel):
    source: Literal["recipe", "estimate"] = Field(
        description="'recipe' only if the page itself lists these numbers. Otherwise 'estimate'.")
    basis: str | None = Field(description="What the numbers are per, e.g. 'per serving'.")
    calories: str | None
    protein: str | None
    carbs: str | None
    fat: str | None


class Candidate(BaseModel):
    title: str
    url: str = Field(description="The recipe page's own URL.")
    reason: str = Field(description="One or two sentences on why it fits the request.")
    macros: CandidateMacros


class SearchAnswer(BaseModel):
    candidates: list[Candidate] = Field(min_length=3, max_length=3)


class SearchError(Exception):
    """A problem worth showing to the user as-is."""


@dataclass
class Found:
    candidate: Candidate
    can_download: bool  # whether our own fetcher can open it (some sites block it)


@dataclass
class SearchResult:
    found: list[Found]
    cost_usd: float | None
    notes: list[str] = field(default_factory=list)


def _options(workdir: str, doc_id: str) -> ClaudeAgentOptions:
    return ClaudeAgentOptions(
        model=MODEL,
        system_prompt=SYSTEM_PROMPT,
        # Only these built-in tools exist for the agent. `tools` removes the
        # rest; allowed_tools alone would only pre-approve, not restrict.
        tools=["WebSearch", "WebFetch"],
        mcp_servers={SERVER_NAME: make_book_server(doc_id)},
        allowed_tools=["WebSearch", "WebFetch", FULL_TOOL_NAME],
        # Unattended: anything not pre-approved is denied, never prompted.
        permission_mode="dontAsk",
        max_turns=MAX_TURNS,  # a session has no time limit of its own
        max_budget_usd=MAX_BUDGET_USD,
        # Don't load this repo's CLAUDE.md or any settings, and no auto memory
        # (it loads even when setting_sources is empty).
        setting_sources=[],
        env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"},
        output_format={"type": "json_schema", "schema": SearchAnswer.model_json_schema()},
        cwd=workdir,  # an empty folder; the agent has no file tools anyway
    )


async def _run_agent(request: str, doc_id: str) -> ResultMessage:
    result: ResultMessage | None = None
    with tempfile.TemporaryDirectory() as workdir:
        try:
            async for message in query(prompt=f"<request>{request}</request>", options=_options(workdir, doc_id)):
                if isinstance(message, ResultMessage):
                    result = message
        except Exception as e:
            # A single query() raises after yielding an error result, so keep
            # the result if we got one and report from it below.
            print(f"Agent SDK error: {e!r}")
            if result is None:
                raise SearchError("The search agent failed to run. Check the server log.")
    if result is None:
        raise SearchError("The search agent stopped without an answer.")
    return result


def _check_download(url: str) -> bool:
    try:
        fetch_page(url)
        return True
    except FetchError:
        return False


async def find_recipes(request: str, doc_id: str) -> SearchResult:
    try:
        result = await asyncio.wait_for(_run_agent(request, doc_id), TIMEOUT_S)
    except TimeoutError:
        raise SearchError("The search took too long. Try a narrower description.")

    print(f"Search: {result.subtype}, {result.num_turns} turns, ${result.total_cost_usd}, {result.duration_ms} ms")
    if result.subtype == "error_max_turns":
        raise SearchError("The search ran out of steps before finishing. Try a narrower description.")
    if result.subtype == "error_max_budget_usd":
        raise SearchError(f"The search hit its ${MAX_BUDGET_USD:.2f} cost limit. Try a narrower description.")
    # "success" alone doesn't mean there's an answer (docs): also check is_error.
    if result.is_error or result.subtype != "success" or not result.structured_output:
        raise SearchError(f"The search didn't finish ({result.subtype}). Try again.")

    # Never trust the answer blindly: check its shape and every link.
    try:
        answer = SearchAnswer.model_validate(result.structured_output)
    except ValidationError as e:
        print(f"Bad search answer: {e}")
        raise SearchError("The search answer wasn't in the expected shape. Try again.")
    notes = []
    for c in answer.candidates:
        if not c.url.lower().startswith(("http://", "https://")):
            raise SearchError("The search returned a link that isn't a web address. Try again.")

    # Check against the cookbook ourselves too, in case the agent missed one.
    try:
        have = {t.strip().lower() for titles in (await asyncio.to_thread(recipe_titles, doc_id)).values() for t in titles}
        for c in answer.candidates:
            if c.title.strip().lower() in have:
                notes.append(f'"{c.title}" looks like it\'s already in your cookbook.')
    except Exception as e:
        print(f"Couldn't double-check titles: {e!r}")

    # Some sites block our downloader (e.g. Cloudflare checks). Find out now,
    # so the card can say to paste the text instead.
    ok = await asyncio.gather(*(asyncio.to_thread(_check_download, c.url) for c in answer.candidates))
    return SearchResult(found=[Found(c, d) for c, d in zip(answer.candidates, ok)],
                        cost_usd=result.total_cost_usd, notes=notes)
