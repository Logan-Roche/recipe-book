"""HTML for the site. Everything from a recipe source or from Claude is
untrusted, so every value goes through esc() before it's put in the HTML."""

import json
from dataclasses import dataclass, field
from html import escape as esc

from fastapi.responses import HTMLResponse

from app import edit
from app.books import books
from app.recipe import Recipe
from app.validate import required

CSS = """
:root {
  --bg: #ffffff; --fg: #1d1d1f; --muted: #6e6e73; --border: #d2d2d7; --field: #ffffff;
  --quote: #9a5b00; --flag-bg: #fff7e6; --sugg-bg: #eef4ff; --error-bg: #fdecea; --error: #b3261e;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #111113; --fg: #f2f2f2; --muted: #a1a1a6; --border: #3a3a3c; --field: #1c1c1e;
    --quote: #ffb454; --flag-bg: #2a2110; --sugg-bg: #142033; --error-bg: #3a1614; --error: #ff8a80;
  }
}
body { background: var(--bg); color: var(--fg); font-family: system-ui, sans-serif;
       max-width: 40rem; margin: 1.5rem auto; padding: 0 16px; line-height: 1.45; }
h1 { font-size: 1.4rem; } h2 { font-size: 1.25rem; margin-top: 1.5rem; } h3 { margin: 1rem 0 .3rem; }
input[type=url], input[type=text], textarea, select {
  width: 100%; box-sizing: border-box; font: inherit; font-size: 1rem; padding: .6rem;
  background: var(--field); color: var(--fg); border: 1px solid var(--border); border-radius: 6px; }
textarea { line-height: 1.4; resize: vertical; }
input:placeholder-shown, textarea:placeholder-shown { border-color: var(--error); }
::placeholder { color: var(--error); font-style: italic; opacity: .8; }
button { font-size: 1.05rem; padding: .7rem 1rem; width: 100%; margin-top: .5rem; }
details { border: 1px solid var(--border); border-radius: 8px; padding: .5rem .8rem; margin: .8rem 0; }
summary { cursor: pointer; font-weight: 600; }
label.field { display: block; margin-top: .5rem; font-size: .85rem; color: var(--muted); }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 .6rem; }
.recipe { font-family: "Roboto Mono", ui-monospace, monospace; font-size: .92rem; overflow-wrap: anywhere; }
.recipe input, .recipe textarea { font-family: inherit; font-size: .92rem; }
.details { color: var(--muted); font-size: .9rem; }
.missing { color: var(--error); font-style: italic; }
.quote { color: var(--quote); }
.card { border: 1px solid var(--border); border-radius: 8px; padding: .6rem .8rem; margin: .5rem 0; }
.card label, .card select { display: block; margin-top: .4rem; font-size: .9rem; }
.flag { background: var(--flag-bg); } .sugg { background: var(--sugg-bg); }
.error { background: var(--error-bg); color: var(--error); border-radius: 8px; padding: .6rem .8rem; }
.label { font-size: .75rem; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
a { color: inherit; }
"""

# Shrinks a photo in the browser before upload: Claude downscales anything
# over 2576 px on the long edge anyway, the API caps images at 10 MB, and
# phones take big photos. Also turns iPhone HEIC photos into JPEG. If the
# browser can't read the file, the original is sent and the server checks it.
PHOTO_JS = """
async function sendPhoto(form) {
  const button = form.querySelector('button');
  button.disabled = true; button.textContent = 'Reading the recipe… (about 30 seconds)';
  const input = form.querySelector('input[type=file]');
  const file = input.files[0];
  try {
    const bmp = await createImageBitmap(file);
    const ok = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'].includes(file.type);
    const long = Math.max(bmp.width, bmp.height);
    if (!ok || long > 2576 || file.size > 5e6) {
      const scale = Math.min(1, 2576 / long);
      const c = document.createElement('canvas');
      c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale);
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
      ctx.drawImage(bmp, 0, 0, c.width, c.height);
      const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.9));
      if (blob) {
        const dt = new DataTransfer();
        dt.items.add(new File([blob], 'photo.jpg', {type: 'image/jpeg'}));
        input.files = dt.files;
      }
    }
  } catch (e) { /* send the original */ }
  form.submit();
}
"""

# Accepting a suggestion for a simple field (a time, servings, the title)
# fills that box in. Anything else I change by hand, so show a hint instead.
REVIEW_JS = """
function decide(sel) {
  const accept = sel.value.endsWith(':accept');
  const target = sel.dataset.target ? document.getElementById(sel.dataset.target) : null;
  if (accept && target) target.value = sel.dataset.value;
  sel.closest('.sugg').querySelector('.hint').hidden = !(accept && !target);
}
"""

BUSY = """onsubmit="this.querySelector('button').disabled=true;
  this.querySelector('button').textContent='{label}';\""""


def page(body: str, script: str = "") -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Recipe Book</title>
  <style>{CSS}</style>
  {f"<script>{script}</script>" if script else ""}
</head>
<body>
  <h1><a href="/" style="text-decoration:none">Recipe Book</a></h1>
  {body}
</body>
</html>""")


def _source_input(value: str) -> str:
    return (f'<label class="field">Source (shown under Link: in the doc)'
            f'<input type="text" name="source" required maxlength="500" value="{esc(value)}" '
            f'placeholder="A link, or e.g. Grandma\'s card"></label>')


def _book_picker(chosen: str, label: str) -> str:
    """'Which book?' select. With one book there's nothing to pick."""
    names = list(books())
    if len(names) == 1:
        return f'<input type="hidden" name="book" value="{esc(names[0])}">'
    opts = "".join(f'<option value="{esc(n)}"{" selected" if n == chosen else ""}>{esc(n)}</option>' for n in names)
    return (f'<label class="field">{label}<select name="book" required>'
            f'<option value=""{"" if chosen in names else " selected"} disabled>Pick one</option>{opts}</select></label>')


def home(url: str = "", text: str = "", source: str = "", error: str | None = None,
         open_alt: bool = False, search: str = "", book: str = "") -> HTMLResponse:
    """The three ways in: a link, pasted text, or a photo. open_alt opens the
    other two, for when a site blocked downloading."""
    is_open = " open" if (open_alt or text) else ""
    busy = BUSY.format(label="Reading the recipe… (about 30 seconds)")
    body = f"""
<form method="post" action="/extract" {busy}>
  <input type="url" name="url" placeholder="Paste a recipe link" required value="{esc(url)}">
  <button type="submit">Get recipe</button>
</form>
{f'<p class="error">{esc(error)}</p>' if error else ""}
<details{is_open}>
  <summary>Paste the recipe text</summary>
  <form method="post" action="/extract-text" {busy}>
    <textarea name="text" rows="10" required maxlength="100000"
      placeholder="Paste the recipe here">{esc(text)}</textarea>
    {_source_input(source)}
    <button type="submit">Get recipe</button>
  </form>
</details>
<details{" open" if open_alt else ""}>
  <summary>Upload a photo or screenshot</summary>
  <form method="post" action="/extract-photo" enctype="multipart/form-data"
        onsubmit="event.preventDefault(); sendPhoto(this);">
    <input type="file" name="photo" accept="image/*" required style="margin-top:.5rem">
    {_source_input(source)}
    <button type="submit">Get recipe</button>
    <p class="details">The photo is only sent to Claude to read the recipe. It isn't kept or added to the doc.</p>
  </form>
</details>
<details{" open" if search else ""}>
  <summary>Find a recipe idea</summary>
  <form method="post" action="/search" {BUSY.format(label="Searching… (usually 1 to 3 minutes)")}>
    <textarea name="request" rows="3" required maxlength="1000"
      placeholder="e.g. a weeknight chicken dish I don't already have">{esc(search)}</textarea>
    {_book_picker(book, "For which book? (skips recipes already in it)")}
    <button type="submit">Find three recipes</button>
    <p class="details">An agent searches the web and returns three options with macros. Nothing is saved until you pick one and approve it.</p>
  </form>
</details>"""
    return page(body, PHOTO_JS)


def _q(quote: str | None) -> str:
    """A source quote: in quotation marks and a different color, per CLAUDE.md."""
    return f'<div class="quote">“{esc(quote)}”</div>' if quote else ""


def _val(value: str | None) -> str:
    return esc(value) if value else '<span class="missing">missing</span>'


def is_url(s: str) -> bool:
    return s.strip().lower().startswith(("http://", "https://"))


def _source_html(source: str) -> str:
    if is_url(source):
        return f'<a href="{esc(source.strip())}" rel="noreferrer">{esc(source)}</a>'
    return esc(source)


@dataclass
class Review:
    """Everything the review page shows. No database: it all rides along in the
    form and comes back on save, where it's checked again."""
    original: Recipe  # what Claude extracted, unchanged
    current: Recipe  # what's in the edit boxes
    source: str
    image_url: str | None = None
    warnings: list[str] = field(default_factory=list)
    keep_flags: set[int] | None = None  # None: all kept
    decisions: dict[int, str] = field(default_factory=dict)  # suggestion index -> accept / reject
    category: str = ""
    book: str = ""
    error: str | None = None


def _input(name: str, label: str, value: str | None, required: bool = False) -> str:
    return (f'<label class="field">{label}<input type="text" id="{name}" name="{name}" value="{esc(value or "")}" '
            f'placeholder="missing"{" required" if required else ""}></label>')


def _rows(text: str) -> int:
    return min(max(text.count("\n") + 3, 5), 30)


def review(r: Review, categories: list[str]) -> HTMLResponse:
    out = []
    if r.error:
        out.append(f'<p class="error">{esc(r.error)}</p>')
    blocking = required(r.current, r.source)
    if blocking:
        out.append('<div class="error"><b>Fix before saving:</b><ul>'
                   + "".join(f"<li>{esc(p.message)}</li>" for p in blocking) + "</ul></div>")
    for w in r.warnings:
        out.append(f'<div class="card flag">{esc(w)}</div>')

    out.append('<form method="post" action="/save" ' + BUSY.format(label="Saving…") + ">")
    out.append(f'<input type="hidden" name="original_json" value="{esc(r.original.model_dump_json())}">'
               f'<input type="hidden" name="source" value="{esc(r.source)}">'
               f'<input type="hidden" name="image_url" value="{esc(r.image_url or "")}">'
               f'<input type="hidden" name="warnings_json" value="{esc(json.dumps(r.warnings))}">')

    flags = r.original.flags
    if flags:
        out.append(f"<h2>Needs your attention ({len(flags)})</h2>"
                   '<p class="details">Fix these in the recipe below if you can. '
                   "Uncheck one once it's handled, or it goes in the doc's Notes.</p>")
        for i, f in enumerate(flags):
            checked = " checked" if r.keep_flags is None or i in r.keep_flags else ""
            out.append(f'<div class="card flag"><div class="label">{esc(f.problem.replace("_", " "))} · {esc(f.field)}</div>'
                       f"{esc(f.explanation)}{_q(f.quote)}"
                       f'<label><input type="checkbox" name="keep_flag" value="{i}"{checked}> Keep in Notes</label></div>')

    suggestions = r.original.suggestions
    if suggestions:
        out.append(f"<h2>Suggestions ({len(suggestions)})</h2>"
                   '<p class="details">Best guesses. Not part of the recipe unless you accept them, '
                   "and accepting one that changes the recipe makes it your version.</p>")
        for i, s in enumerate(suggestions):
            target = edit.simple_field(s.field)
            choice = r.decisions.get(i, "undecided")
            opts = "".join(f'<option value="{i}:{v}"{" selected" if v == choice else ""}>{label}</option>'
                           for v, label in (("undecided", "Not decided (goes in Notes)"),
                                            ("accept", "Accept" + (" (fills it in below)" if target else "")),
                                            ("reject", "Reject (leave it out)")))
            hint_hidden = "" if choice == "accept" and not target else " hidden"
            out.append(f'<div class="card sugg"><div class="label">Suggestion · {esc(s.field)}</div>'
                       f"<b>{esc(s.value)}</b><br>{esc(s.reason)}{_q(s.quote)}"
                       f'<select name="sugg" onchange="decide(this)" data-target="{esc(target or "")}" '
                       f'data-value="{esc(s.value)}">{opts}</select>'
                       f'<p class="details hint"{hint_hidden}>Make this change in the recipe below.</p></div>')

    c = r.current
    sy = c.servings_or_yield
    label = sy.label if sy else "Servings"
    label_opts = "".join(f'<option{" selected" if v == label else ""}>{v}</option>' for v in ("Servings", "Yield"))
    ingredients = edit.ingredients_to_text(c.ingredient_groups)
    steps = edit.steps_to_text(c.steps)

    m = r.original.macros
    macro_label = "From the recipe" if m.source == "recipe" else "Estimate"
    out.append(f"""
<h2>Recipe</h2>
<p class="details">Edit anything. Changing an ingredient, step, time, or servings makes it your version:
the doc gets a line under the title saying so. Spelling out or shortening units (tbsp, tsp) doesn't count.</p>
<div class="recipe">
  {_input("title", "Title", c.title, required=True)}
  <div class="grid">
    {_input("prep_time", "Prep time", c.prep_time)}
    {_input("cook_time", "Cook time", c.cook_time)}
    {_input("total_time", "Total time", c.total_time)}
    <div>
      <label class="field">Servings or Yield<select name="servings_label">{label_opts}</select></label>
      <input type="text" id="servings_value" name="servings_value" value="{esc(sy.value if sy else "")}"
             placeholder="missing" aria-label="Servings or yield amount" style="margin-top:.3rem">
    </div>
  </div>
  <h3>Macros <span class="label">{macro_label}</span></h3>
  <p>Calories: {_val(m.calories)} | Protein: {_val(m.protein)} | Carbs: {_val(m.carbs)} | Fat: {_val(m.fat)}
  {f"<br><span class='details'>{esc(m.basis)}</span>" if m.basis else ""}
  {f"<br><span class='details'>{esc(m.note)}</span>" if m.note else ""}
  <br><span class="details">Not editable. If you change the recipe, these are labeled as the original's numbers.</span></p>
  <hr>
  <h3>Ingredients</h3>
  <textarea name="ingredients" rows="{_rows(ingredients)}" required placeholder="missing">{esc(ingredients)}</textarea>
  <p class="details">One per line starting with "- ". A line ending in ":" is a group name.</p>
  <h3>Instructions</h3>
  <textarea name="steps" rows="{_rows(steps) + 4}" required placeholder="missing">{esc(steps)}</textarea>
  <p class="details">One step per line, as "Name: what to do". A line starting with "- " is an option for the step above.</p>
  <hr>
  <h3>Link:</h3><p>{_source_html(r.source)}</p>
</div>""")

    if r.image_url:
        out.append(f'<h3>Photo</h3><img src="{esc(r.image_url)}" alt="Recipe photo" referrerpolicy="no-referrer" '
                   'loading="lazy" style="max-width:100%;border-radius:8px">'
                   '<p class="details">Added to the doc if Google Docs can use it (PNG, JPEG, or GIF).</p>')
    else:
        out.append('<p class="details">No recipe photo, so the tab will have no photo.</p>')

    options = "".join(f'<option value="{esc(cat)}"{" selected" if cat == r.category else ""}>{esc(cat)}</option>'
                      for cat in categories)
    out.append(f"""
<h2>Save</h2>
{_book_picker(r.book, "Which book?")}
<label class="field">Category
  <select name="category" required>
    <option value=""{"" if r.category in categories else " selected"} disabled>Pick one</option>{options}
  </select>
</label>
<button type="submit">Save to recipe book</button>
<p class="details">Adds a new tab at the end of that category in that book. Flags you kept and undecided suggestions go in a Notes section.</p>
</form>""")
    return page("".join(out), REVIEW_JS)


def saved(title: str, book: str, category: str, tab_url: str, my_version: bool, notes: list[str]) -> HTMLResponse:
    body = (f'<p>Saved <b>{esc(title)}</b> to <b>{esc(category)}</b> in <b>{esc(book)}</b>'
            + (" as your version." if my_version else ".") + "</p>"
            f'<p><a href="{esc(tab_url)}" rel="noreferrer">Open the tab in Google Docs</a></p>')
    body += "".join(f'<div class="card flag">{esc(n)}</div>' for n in notes)
    return page(body + '<p><a href="/">Add another recipe</a></p>')


def search_results(request: str, result) -> HTMLResponse:
    """Three candidates from the search agent (app.search.SearchResult). Each
    "Use this recipe" button sends its link through the normal link flow."""
    busy = BUSY.format(label="Reading the recipe… (about 30 seconds)")
    out = [f'<p class="details">Results for: {esc(request)}</p>']
    out += [f'<div class="card flag">{esc(n)}</div>' for n in result.notes]
    for f in result.found:
        c, m = f.candidate, f.candidate.macros
        label = "From the recipe" if m.source == "recipe" else "Estimate"
        if f.can_download:
            action = (f'<form method="post" action="/extract" {busy}>'
                      f'<input type="hidden" name="url" value="{esc(c.url)}">'
                      '<button type="submit">Use this recipe</button></form>')
        else:
            action = ('<p class="details">This site blocks the app\'s downloader. Open the link, copy the recipe, '
                      'and use "Paste the recipe text" with the link as the source.</p>')
        out.append(f"""<div class="card">
  <h3 style="margin-top:0">{esc(c.title)}</h3>
  <p><a href="{esc(c.url)}" rel="noreferrer" target="_blank">{esc(c.url)}</a></p>
  <p>{esc(c.reason)}</p>
  <p><span class="label">Macros · {label}</span><br>
  Calories: {_val(m.calories)} | Protein: {_val(m.protein)} | Carbs: {_val(m.carbs)} | Fat: {_val(m.fat)}
  {f"<br><span class='details'>{esc(m.basis)}</span>" if m.basis else ""}</p>
  {action}
</div>""")
    if result.cost_usd is not None:
        out.append(f'<p class="details">This search cost about ${result.cost_usd:.2f}.</p>')
    out.append('<p><a href="/">Start over</a></p>')
    return page("".join(out))
