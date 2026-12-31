import os
import secrets

from dotenv import load_dotenv

# Read .env into environment variables before anything else imports settings.
# On Cloud Run there's no .env file, so this does nothing and the real
# environment variables are used instead.
load_dotenv()

import json  # noqa: E402

import anthropic  # noqa: E402
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, status  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402

from googleapiclient.errors import HttpError  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app import edit, render  # noqa: E402
from app.books import books, doc_id_for  # noqa: E402
from app.extract import ExtractionError, extract_from_page, extract_from_photo, extract_from_text  # noqa: E402
from app.fetch import FetchError, fetch_page  # noqa: E402
from app.recipe import Recipe  # noqa: E402
from app.search import SearchError, find_recipes  # noqa: E402
from app.validate import page_text, required, validate  # noqa: E402
from app.write_doc import CATEGORIES, WriteError, write_recipe  # noqa: E402

APP_PASSWORD = os.environ.get("APP_PASSWORD")
if not APP_PASSWORD:
    # Fail closed: never run the site without a password.
    raise RuntimeError("APP_PASSWORD is not set")
if not books():
    raise RuntimeError("No recipe books configured: set BOOKS (or DOC_ID)")

MAX_TEXT_CHARS = 100_000
# The API takes images up to 10 MB after base64 (which adds a third). The page
# shrinks photos before upload, so this is only hit if that didn't work.
MAX_PHOTO_BYTES = 7 * 1024 * 1024

basic_auth = HTTPBasic()


def require_password(credentials: HTTPBasicCredentials = Depends(basic_auth)) -> None:
    # The username is ignored; only the password matters.
    # compare_digest takes the same time whether the guess is close or not,
    # so an attacker can't learn the password from response timing.
    ok = secrets.compare_digest(
        credentials.password.encode("utf-8"), APP_PASSWORD.encode("utf-8")
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong password",
            headers={"WWW-Authenticate": "Basic"},
        )


# Every route in the app requires the password.
app = FastAPI(dependencies=[Depends(require_password)])


class UserError(Exception):
    """Something to show on the home page."""


def _call_claude(fn, *args) -> Recipe:
    try:
        return fn(*args)
    except ExtractionError as e:
        raise UserError(str(e))
    except anthropic.APIConnectionError:
        raise UserError("Couldn't reach Claude. Try again in a minute.")
    except anthropic.APIStatusError as e:
        print(f"Claude API error: {e}")  # full detail stays in the server log
        raise UserError(f"Claude API error ({e.status_code}). Check the server log.")


def _review(recipe: Recipe, source: str, source_text: str | None, image_url: str | None = None) -> HTMLResponse:
    warnings = [p.message for p in validate(recipe, source, source_text) if not p.blocking]
    return render.review(render.Review(original=recipe, current=recipe, source=source,
                                       image_url=image_url, warnings=warnings), CATEGORIES)


@app.get("/")
def home() -> HTMLResponse:
    return render.home()


@app.post("/extract")
def extract(url: str = Form(...)) -> HTMLResponse:
    try:
        page = fetch_page(url)
    except FetchError as e:
        return render.home(url=url, open_alt=True, error=(
            f"Couldn't download that page: {e} If the site blocks downloads, "
            "paste the text or upload a screenshot below instead."))
    try:
        recipe = _call_claude(extract_from_page, page)
    except UserError as e:
        return render.home(url=url, error=str(e))
    return _review(recipe, page.url, page_text(page), page.image_url)


@app.post("/extract-text")
def extract_text(text: str = Form(...), source: str = Form(...)) -> HTMLResponse:
    if len(text) > MAX_TEXT_CHARS:
        return render.home(text=text[:MAX_TEXT_CHARS], source=source,
                           error="That's too much text. Paste just the recipe.")
    try:
        recipe = _call_claude(extract_from_text, text)
    except UserError as e:
        return render.home(text=text, source=source, error=str(e))
    return _review(recipe, source.strip(), text)


def _image_type(data: bytes) -> str | None:
    """Check the file's first bytes rather than trusting its name or claimed type."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@app.post("/extract-photo")
def extract_photo(photo: UploadFile = File(...), source: str = Form(...)) -> HTMLResponse:
    data = photo.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        return render.home(source=source, open_alt=True, error="That photo is too big (over 7 MB). Try a screenshot of it.")
    media_type = _image_type(data)
    if media_type is None:
        return render.home(source=source, open_alt=True,
                           error="That file isn't a JPEG, PNG, GIF, or WebP image. Try a screenshot of it.")
    try:
        recipe = _call_claude(extract_from_photo, data, media_type)
    except UserError as e:
        return render.home(source=source, open_alt=True, error=str(e))
    return _review(recipe, source.strip(), None)


@app.post("/search")
async def search(request: str = Form(...), book: str = Form("")) -> HTMLResponse:
    # async def because the Agent SDK is async: `await` lets the server keep
    # serving other requests while the agent works.
    request = request.strip()[:1000]
    doc_id = doc_id_for(book)
    if doc_id is None:
        return render.home(search=request, error="Pick which book to search for.")
    try:
        result = await find_recipes(request, doc_id)
    except SearchError as e:
        return render.home(search=request, error=str(e), book=book)
    return render.search_results(request, result)


@app.post("/save")
def save(
    original_json: str = Form(...),
    source: str = Form(...),
    image_url: str = Form(""),
    warnings_json: str = Form("[]"),
    category: str = Form(""),
    book: str = Form(""),
    title: str = Form(""),
    prep_time: str = Form(""),
    cook_time: str = Form(""),
    total_time: str = Form(""),
    servings_label: str = Form("Servings"),
    servings_value: str = Form(""),
    ingredients: str = Form(""),
    steps: str = Form(""),
    keep_flag: list[int] = Form([]),
    sugg: list[str] = Form([]),
) -> HTMLResponse:
    try:
        original = Recipe.model_validate_json(original_json)
        warnings = [str(w) for w in json.loads(warnings_json)]
    except (ValidationError, ValueError):
        return render.home(error="The recipe data was damaged. Get the recipe again.")

    current = edit.apply_form(original, title, prep_time, cook_time, total_time,
                              servings_label, servings_value, ingredients, steps)
    decisions = {}
    for d in sugg:  # "index:choice"
        i, _, choice = d.partition(":")
        if i.isdigit() and choice in ("accept", "reject"):
            decisions[int(i)] = choice
    state = render.Review(original=original, current=current, source=source, image_url=image_url or None,
                          warnings=warnings, keep_flags=set(keep_flag), decisions=decisions, category=category, book=book)

    def again(message: str) -> HTMLResponse:
        # Show the review page again with my edits, so nothing I typed is lost.
        state.error = message
        return render.review(state, CATEGORIES)

    doc_id = doc_id_for(book)
    if doc_id is None:
        return again("Pick which book to save to.")
    blocking = required(current, source)
    if blocking:
        return again("Can't save yet: " + " ".join(p.message for p in blocking))

    # What goes in the doc: my edits, plus only the flags I kept and the
    # suggestions I didn't decide on (they go in Notes).
    my_version = edit.is_my_version(original, current)
    to_write = current.model_copy(update={
        "flags": [f for i, f in enumerate(original.flags) if i in state.keep_flags],
        "suggestions": [s for i, s in enumerate(original.suggestions) if i not in decisions],
    })
    try:
        result = write_recipe(to_write, source, category, image_url or None, my_version, doc_id)
    except WriteError as e:
        return again(str(e))
    except HttpError as e:
        print(f"Docs API error while saving: {e}")  # full detail stays in the server log
        return again(f"Google Docs error ({e.status_code}). Nothing was saved. Check the server log.")
    tab_url = f"https://docs.google.com/document/d/{doc_id}/edit?tab={result.tab_id}"
    return render.saved(current.title, book, category, tab_url, my_version, result.notes)
