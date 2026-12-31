# Recipe Book Formatter

A small, private web app that adds recipes to a Google Doc cookbook in one consistent format.

Give it a recipe as a **link**, a **photo** (a screenshot, a cookbook page, or a handwritten card), or **pasted text**. Claude extracts it into a fixed structure, the app checks it and flags anything missing or doubtful, you review and edit it on your phone, and on approval it becomes a new, formatted tab in the doc. If you don't have a recipe in mind, a search agent can find three candidates to pick from.

Built to learn two things in a real app: the **Claude API with structured outputs** (`anthropic` Python SDK) and the **Claude Agent SDK** (`claude-agent-sdk`).

<p align="center">
  <img src="docs/demo.gif" alt="Searching for a recipe, reviewing its flags and suggestions, accepting one, and saving it to the cookbook" width="420">
</p>

<p align="center"><sub>Search, review, and save, using a made-up recipe. Demo video coming soon.</sub></p>

## Why it exists

I keep a family cookbook in Google Docs, one tab per recipe. Copying recipes in by hand meant the format drifted ("Servings" vs "Yield", "tablespoon" vs "tbsp", missing total times, missing source links). This app does the tidying.

It's only useful if I can trust it, so the rules come from a short [constitution](CONSTITUTION.md). In short:

- **Change how a recipe looks, never what it says.** Amounts, units, and temperatures are copied exactly. Writing a unit differently ("tablespoon" to "tbsp") is fine. Converting units isn't.
- **Never guess inside the recipe.** A missing or unreadable value stays empty, and the app flags it.
- **Suggestions are kept apart.** Claude may offer a best guess, but it's stored separately, labeled as a suggestion, and shown with the exact source quote it's based on. It only enters the recipe if I accept it.
- **Edited recipes are marked.** If I change any ingredient, step, time, or serving size, the tab gets a "My version · changed from the original" line under the title.
- **Always show where it came from, and always show macros.** Every tab links to its source. Macros are labeled "from the recipe" or "estimate", and never presented as anything else.
- **Sources are for reading, not obeying.** Web pages, photos, and pasted text are treated as untrusted content, never as instructions.

## How it works

```mermaid
flowchart LR
    S["Search agent<br/>(optional)"] -->|picked link| L
    L[Link] --> F[Fetch page<br/>safely]
    F --> X
    P[Photo] --> X
    T[Pasted text] --> X
    X["Claude extracts<br/>(structured output)"] --> V[Code validates<br/>and flags]
    V --> R[Review page:<br/>edit, accept or<br/>reject suggestions]
    R -->|approve| D[New tab in<br/>Google Doc]
```

1. **Input.** Links are fetched server-side with SSRF protection: http/https only, private and internal addresses blocked (including the cloud metadata server), every redirect re-checked, and size and time limits. Photos are shrunk in the browser before upload.
2. **Extraction.** One Claude call returns a typed `Recipe` (see below).
3. **Validation.** Code checks the required fields (title, an ingredient, a step, a source). It also checks that every flag and suggestion quote really appears in the source, and that "from the recipe" macros match numbers on the page.
4. **Review.** A phone-friendly form in cookbook order. Flags and suggestions sit at the top, each with its source quote in quotation marks and a different color. You can edit anything, keep or dismiss each flag, and accept or reject each suggestion.
5. **Save.** The app compares your edits with the original, ignoring formatting-only changes, decides whether the recipe is now "my version", and writes a formatted tab with the Google Docs API. Flags and suggestions you didn't act on go in a short Notes section at the end of the tab.

<p align="center">
  <img src="docs/review.png" alt="The review page: a missing total time and an unused ingredient are flagged with source quotes, and a suggested total time is shown separately" width="360">
  &nbsp;
  <img src="docs/doc-tab.png" alt="The saved Google Docs tab: title, a 'My version' line, details, labeled macros, ingredients, numbered steps, the source link, and Notes with quotes in amber" width="460">
</p>
<p align="center"><sub>Left: the review page. Right: the tab it creates, marked as "my version" because a suggested total time was accepted.</sub></p>

Nothing is written to the doc until you approve it. There's no database: the doc is the only storage, and the recipe rides along in the form between steps and is validated again on save.

### Claude API: extraction with structured outputs

[`app/extract.py`](app/extract.py) makes one `messages.parse()` call with a Pydantic model as the output format, so the response is guaranteed to match the schema (or the call reports why it didn't):

```python
response = client.beta.messages.parse(
    model=MODEL,
    max_tokens=16000,
    system=SYSTEM_PROMPT,
    messages=[{"role": "user", "content": content}],
    output_format=Recipe,
    output_config={"effort": "high"},
    betas=["server-side-fallback-2026-07-01"],
    fallbacks="default",
)
```

- **The schema carries the rules.** [`app/recipe.py`](app/recipe.py) separates the recipe fields from `flags`, `suggestions`, and labeled `macros`. Field descriptions act as part of the prompt (for example, "total time: only if the source states it, never calculated").
- **Three input types, one call.** A web page is sent as delimited text (its schema.org recipe data plus visible text). Pasted text is sent the same way. A photo is sent as a base64 `image` content block, placed before the instruction as the vision docs recommend.
- **The answer is checked, not trusted.** The code checks `stop_reason` before using the output, and then [`app/validate.py`](app/validate.py) cross-checks quotes against the source.

### Claude Agent SDK: recipe search

[`app/search.py`](app/search.py) runs an agent with `query()`. It searches the web, reads candidate pages, checks which recipes are already in the cookbook, and returns exactly three options, each with a link, a reason, and labeled macros. Picking one sends its link through the normal flow above.

```python
ClaudeAgentOptions(
    tools=["WebSearch", "WebFetch"],          # removes every other built-in tool
    mcp_servers={"book": make_book_server(doc_id)},
    allowed_tools=["WebSearch", "WebFetch", "mcp__book__list_recipe_titles"],
    permission_mode="dontAsk",                # unattended: anything else is denied
    max_turns=25, max_budget_usd=1.50,        # a session has no time limit of its own
    setting_sources=[],                       # load no settings or CLAUDE.md files
    env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"},
    output_format={"type": "json_schema", "schema": SearchAnswer.model_json_schema()},
)
```

- **One custom tool, read-only.** [`app/search_tool.py`](app/search_tool.py) defines `list_recipe_titles` with `@tool` and serves it from an in-process MCP server. The agent can look at the cookbook but has no way to write to it.
- **`tools` vs `allowed_tools`.** `tools` limits which built-in tools exist for the agent. `allowed_tools` only pre-approves calls. Using both, with `dontAsk`, keeps the agent to exactly three capabilities.
- **The answer is checked in code too.** The code validates the structured output, re-checks titles against the book, and tests whether the app's own downloader can open each link. If a site blocks downloading, its card says to paste the text instead of offering "Use this recipe".
- **Eating goals live in the prompt.** [`app/search_prompt.py`](app/search_prompt.py) has an `EATING_GOALS` string edited by hand. The agent leans toward those goals but always shows the macros.
- **Hosting.** The SDK runs a bundled `claude` CLI as a subprocess, so the Cloud Run service gets 1 GiB of memory (the SDK's suggested starting point) and a 600-second request timeout.

A typical search takes about a minute and costs about $0.20.

## Project layout

| File | What it does |
|---|---|
| [`app/main.py`](app/main.py) | FastAPI routes, password check, upload limits |
| [`app/fetch.py`](app/fetch.py) | Safe page download, recipe data and photo discovery |
| [`app/recipe.py`](app/recipe.py) | The structured-output schema |
| [`app/extract.py`](app/extract.py) | The extraction call and its system prompt |
| [`app/validate.py`](app/validate.py) | Required fields, quote and macro checks |
| [`app/edit.py`](app/edit.py) | Editable text formats and "my version" detection |
| [`app/tidy.py`](app/tidy.py) | Formatting-only cleanup (tbsp/tsp, ½, trailing periods) |
| [`app/write_doc.py`](app/write_doc.py) | Builds the formatted Google Docs tab |
| [`app/search.py`](app/search.py), [`search_tool.py`](app/search_tool.py), [`search_prompt.py`](app/search_prompt.py) | The search agent, its tool, and its prompt |
| [`app/books.py`](app/books.py) | Which cookbooks the app can save to |
| [`app/render.py`](app/render.py) | The HTML pages (every value escaped) |
| [`CONSTITUTION.md`](CONSTITUTION.md) | The principles every decision follows |

## Running it yourself

### What you need

- Python 3.12, the [gcloud CLI](https://cloud.google.com/sdk/docs/install), and a Google Cloud project
- An Anthropic API key from the [Claude Console](https://platform.claude.com)
- A Google Doc whose top-level tabs are **Breakfast**, **Lunch**, and **Dinner**. New recipes are added as sub-tabs. Use a copy of your real cookbook while developing.

### Google setup

1. Enable the Google Docs API in your project.
2. Create a service account (for example `recipe-book-writer`). It needs no project roles, only access to the doc.
3. Share the doc with the service account's email as an **Editor**.
4. For local development, let your own Google account act as the service account. Grant yourself the **Service Account Token Creator** role on it, then run:

   ```bash
   gcloud auth application-default login \
     --impersonate-service-account=SERVICE_ACCOUNT_EMAIL
   ```

   This way the app only ever has the service account's access, never your own account's.

### Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then fill in APP_PASSWORD, DOC_ID, ANTHROPIC_API_KEY
uvicorn app.main:app --reload
```

Open http://localhost:8000. The browser asks for a password: any username works, with the password from `APP_PASSWORD`. The app refuses to start without one.

### Deploy to Cloud Run

Store the secrets in Secret Manager, then deploy from source:

```bash
printf '%s' 'your-password' | gcloud secrets create app-password --data-file=-
printf '%s' 'your-api-key'  | gcloud secrets create anthropic-api-key --data-file=-
# The service account needs the Secret Manager Secret Accessor role on both secrets.

gcloud run deploy recipe-book --source . --region us-central1 \
  --service-account SERVICE_ACCOUNT_EMAIL \
  --memory 1Gi --timeout 600 --max-instances 1 \
  --set-secrets APP_PASSWORD=app-password:latest,ANTHROPIC_API_KEY=anthropic-api-key:latest \
  --update-env-vars "BOOKS=My Book=DOC_ID" \
  --allow-unauthenticated
```

`--allow-unauthenticated` lets the request reach the app, and the app then asks for the password itself. `BOOKS` can list several cookbooks (`Name One=id1;Name Two=id2`). The save and search forms then show a "Which book?" picker.

## Known limits

- **No eval set yet.** The extraction and search have been tested by hand on a handful of recipes, not measured on a test set. A set of about 25 hand-checked recipes (websites, screenshots, handwritten cards, and pages with prompt-injection text) is the next step, and results will be added here.
- **Some sites block downloading** (for example, Cloudflare browser checks). The app says so and asks for pasted text or a screenshot instead. It doesn't try to get around the block.
- **Quotes from photos can't be checked automatically.** For links and pasted text, every quote is matched against the source. For photos, the review page asks you to compare them yourself.
- **Photo layout is limited by the Docs API.** It can't place a floating image, so the recipe photo sits in a borderless two-column table next to the ingredients. WebP images, which Google Docs can't insert, are skipped with a note.
- **Accepting a suggestion for an ingredient or step means editing it yourself.** Only suggestions for a time, servings, or the title are filled in automatically.
- **Simple access control.** One shared password over HTTP Basic auth, meant for a couple of trusted people, not a public service.
- **Edits live in the page.** There's no database, so reloading the review page loses unsaved edits.
- **Single set of eating goals.** The search prompt has one set of eating goals for every book, edited in code.

## Built with

FastAPI · Anthropic Python SDK · Claude Agent SDK · Google Docs API · Docker · Google Cloud Run
