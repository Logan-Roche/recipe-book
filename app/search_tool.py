"""The search agent's one custom tool: list the recipe titles already in the
cookbook, so it doesn't suggest something I have.

Read-only on purpose. The agent can't write to the doc; my pick goes through
the normal link flow (fetch, extract, review, approve).

How the Agent SDK pieces fit:
- @tool(name, description, input_schema) wraps the async function below it
  (a decorator, like a higher-order function in JS). The description is what
  Claude reads to decide when to call it.
- The handler gets the arguments as a dict and returns
  {"content": [{"type": "text", "text": ...}]}, which Claude sees as the result.
- create_sdk_mcp_server() bundles tools into an in-process MCP server. Its key
  in ClaudeAgentOptions.mcp_servers ("book") makes the full tool name
  mcp__book__list_recipe_titles.
- There's more than one book, so the server is built per search with the
  chosen book's doc ID baked in (a closure, same idea as in JS).
"""

import asyncio
from typing import Any

from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool
from googleapiclient.errors import HttpError

from app.docs import _service

SERVER_NAME = "book"
TOOL_NAME = "list_recipe_titles"
FULL_TOOL_NAME = f"mcp__{SERVER_NAME}__{TOOL_NAME}"


def recipe_titles(doc_id: str) -> dict[str, list[str]]:
    """Category -> recipe titles. Top-level tabs are categories and their
    sub-tabs are recipes (CLAUDE.md). Blocking call: run it in a thread."""
    doc = _service().documents().get(
        documentId=doc_id, includeTabsContent=True,
        fields="tabs(tabProperties(title),childTabs(tabProperties(title),childTabs(tabProperties(title))))",
    ).execute()

    def titles(tabs: list[dict]) -> list[str]:
        out = []
        for t in tabs:
            out.append(t["tabProperties"]["title"])
            out += titles(t.get("childTabs", []))
        return out

    return {t["tabProperties"]["title"]: titles(t.get("childTabs", [])) for t in doc.get("tabs", [])}


def make_book_server(doc_id: str):
    """An in-process MCP server whose one tool reads this book's titles."""

    @tool(
        TOOL_NAME,
        "List the titles of the recipes already in my cookbook, grouped by category. "
        "Call it before suggesting recipes, so you don't suggest one I already have.",
        {"type": "object", "properties": {}},  # takes no arguments
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def list_recipe_titles(args: dict[str, Any]) -> dict[str, Any]:
        try:
            # The Google client is blocking, so run it off the event loop.
            by_category = await asyncio.to_thread(recipe_titles, doc_id)
        except HttpError as e:
            # Tell Claude plainly instead of letting a raw exception through.
            return {"content": [{"type": "text", "text": f"Couldn't read the cookbook (Google Docs error {e.status_code})."}],
                    "is_error": True}
        lines = []
        for category, titles in by_category.items():
            lines.append(f"{category}:")
            lines += [f"- {t}" for t in titles] or ["- (none yet)"]
        return {"content": [{"type": "text", "text": "\n".join(lines) or "The cookbook is empty."}]}

    return create_sdk_mcp_server(name=SERVER_NAME, version="1.0.0", tools=[list_recipe_titles])
