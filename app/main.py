import html
import os
import secrets

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from googleapiclient.errors import HttpError

from app.docs import add_tab

# Reads .env into environment variables when running locally.
# On Cloud Run there is no .env file, so this does nothing and the real
# environment variables are used instead.
load_dotenv()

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


def page(body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Recipe Book</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 32rem; margin: 2rem auto; padding: 0 1rem; }}
    button {{ font-size: 1.1rem; padding: 0.8rem 1.2rem; width: 100%; }}
  </style>
</head>
<body>
  <h1>Recipe Book</h1>
  {body}
</body>
</html>""")


@app.get("/")
def home() -> HTMLResponse:
    return page("""
  <form method="post" action="/test-tab">
    <button type="submit">Add "Test" tab</button>
  </form>""")


@app.post("/test-tab")
def test_tab() -> HTMLResponse:
    try:
        tab_id = add_tab("Test")
    except HttpError as e:
        # Show Google's status code only; the full error goes to the server log.
        print(f"Docs API error: {e}")
        return page(f'<p>Google Docs error ({e.status_code}). Check the server log.</p><p><a href="/">Back</a></p>')
    return page(f'<p>Created tab "Test" (id {html.escape(tab_id)}).</p><p><a href="/">Back</a></p>')
