import os
import secrets

from dotenv import load_dotenv

# Read .env into environment variables before anything else imports settings.
# On Cloud Run there's no .env file, so this does nothing and the real
# environment variables are used instead.
load_dotenv()

import anthropic  # noqa: E402
from fastapi import Depends, FastAPI, Form, HTTPException, status  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402

from app import render  # noqa: E402
from app.extract import ExtractionError, extract_recipe  # noqa: E402
from app.fetch import FetchError, fetch_page  # noqa: E402
from app.validate import validate  # noqa: E402

APP_PASSWORD = os.environ.get("APP_PASSWORD")
if not APP_PASSWORD:
    # Fail closed: never run the site without a password.
    raise RuntimeError("APP_PASSWORD is not set")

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


@app.get("/")
def home() -> HTMLResponse:
    return render.page(render.form())


@app.post("/extract")
def extract(url: str = Form(...)) -> HTMLResponse:
    try:
        page = fetch_page(url)
    except FetchError as e:
        return render.error(
            f"Couldn't download that page: {e} If the site blocks downloads, "
            "paste the text or upload a screenshot instead (coming in milestone 4).",
            url,
        )
    try:
        recipe = extract_recipe(page)
    except ExtractionError as e:
        return render.error(str(e), url)
    except anthropic.APIConnectionError:
        return render.error("Couldn't reach Claude. Try again in a minute.", url)
    except anthropic.APIStatusError as e:
        print(f"Claude API error: {e}")  # full detail stays in the server log
        return render.error(f"Claude API error ({e.status_code}). Check the server log.", url)
    return render.recipe_view(recipe, page.url, validate(recipe, page))
