"""Google Docs access: the only place that talks to the recipe book."""

import functools
import os

import google.auth
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/documents"]


@functools.cache
def _service():
    # Built once, on first use, then reused (functools.cache remembers the
    # return value). Locally this finds the impersonated service-account
    # credentials from `gcloud auth application-default login`; on Cloud Run
    # it finds the service account attached to the service.
    creds, _project = google.auth.default(scopes=SCOPES)
    return build("docs", "v1", credentials=creds)


def add_tab(title: str) -> str:
    """Add a top-level tab at the end of the doc and return its tab ID.

    Raises googleapiclient.errors.HttpError if Google rejects the request.
    """
    response = (
        _service()
        .documents()
        .batchUpdate(
            documentId=os.environ["DOC_ID"],
            body={"requests": [{"addDocumentTab": {"tabProperties": {"title": title}}}]},
        )
        .execute()
    )
    return response["replies"][0]["addDocumentTab"]["tabProperties"]["tabId"]
