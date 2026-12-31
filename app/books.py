"""Which recipe books the app can save to.

Set in the environment, never in the repo (doc IDs stay private):

  BOOKS=Name One=<doc id>;Name Two=<doc id>

Each name is what the "Which book?" picker shows. If BOOKS isn't set, the
older single DOC_ID setting is used as one book called "Recipe Book".
"""

import os
from functools import cache


@cache
def books() -> dict[str, str]:
    """Book name -> Google Doc ID, in the order given."""
    raw = os.environ.get("BOOKS", "").strip()
    if not raw:
        doc_id = os.environ.get("DOC_ID", "").strip()
        return {"Recipe Book": doc_id} if doc_id else {}
    out = {}
    for entry in raw.split(";"):
        name, sep, doc_id = entry.partition("=")
        if sep and name.strip() and doc_id.strip():
            out[name.strip()] = doc_id.strip()
    return out


def doc_id_for(name: str) -> str | None:
    return books().get(name)
