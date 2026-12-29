"""HTML for the site's one page. Everything from a recipe page or from Claude is
untrusted, so every value goes through esc() before it's put in the HTML."""

from html import escape as esc

from fastapi.responses import HTMLResponse

from app.recipe import Recipe
from app.validate import Problem

CSS = """
:root {
  --bg: #ffffff; --fg: #1d1d1f; --muted: #6e6e73; --border: #d2d2d7;
  --quote: #9a5b00; --flag-bg: #fff7e6; --sugg-bg: #eef4ff; --error-bg: #fdecea; --error: #b3261e;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #111113; --fg: #f2f2f2; --muted: #a1a1a6; --border: #3a3a3c;
    --quote: #ffb454; --flag-bg: #2a2110; --sugg-bg: #142033; --error-bg: #3a1614; --error: #ff8a80;
  }
}
body { background: var(--bg); color: var(--fg); font-family: system-ui, sans-serif;
       max-width: 40rem; margin: 1.5rem auto; padding: 0 16px; line-height: 1.45; }
h1 { font-size: 1.4rem; } h2 { font-size: 1.25rem; margin-top: 1.5rem; } h3 { margin-bottom: .3rem; }
input[type=url] { width: 100%; box-sizing: border-box; font-size: 1rem; padding: .7rem; }
button { font-size: 1.05rem; padding: .7rem 1rem; width: 100%; margin-top: .5rem; }
.recipe { font-family: "Roboto Mono", ui-monospace, monospace; font-size: .92rem; overflow-wrap: anywhere; }
.details { color: var(--muted); }
.missing { color: var(--error); font-style: italic; }
.quote { color: var(--quote); }
.card { border: 1px solid var(--border); border-radius: 8px; padding: .6rem .8rem; margin: .5rem 0; }
.flag { background: var(--flag-bg); } .sugg { background: var(--sugg-bg); }
.error { background: var(--error-bg); color: var(--error); border-radius: 8px; padding: .6rem .8rem; }
.label { font-size: .75rem; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
a { color: inherit; }
"""

FORM = """
<form method="post" action="/extract" onsubmit="this.querySelector('button').disabled=true;
  this.querySelector('button').textContent='Reading the recipe… (about 30 seconds)';">
  <input type="url" name="url" placeholder="Paste a recipe link" required value="{url}">
  <button type="submit">Get recipe</button>
</form>
"""


def page(body: str) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Recipe Book</title>
  <style>{CSS}</style>
</head>
<body>
  <h1>Recipe Book</h1>
  {body}
</body>
</html>""")


def form(url: str = "") -> str:
    return FORM.format(url=esc(url))


def error(message: str, url: str) -> HTMLResponse:
    return page(form(url) + f'<p class="error">{esc(message)}</p>')


def _q(quote: str | None) -> str:
    """A source quote: in quotation marks and a different color, per CLAUDE.md."""
    return f'<div class="quote">“{esc(quote)}”</div>' if quote else ""


def _val(value: str | None) -> str:
    return esc(value) if value else '<span class="missing">missing</span>'


def recipe_view(recipe: Recipe, source_url: str, problems: list[Problem], image_url: str | None,
                categories: list[str]) -> HTMLResponse:
    out = [form(source_url)]

    blocking = [p for p in problems if p.blocking]
    warnings = [p for p in problems if not p.blocking]
    if blocking:
        out.append('<div class="error"><b>Can\'t be saved yet:</b><ul>'
                   + "".join(f"<li>{esc(p.message)}</li>" for p in blocking) + "</ul></div>")
    for p in warnings:
        out.append(f'<div class="card flag">{esc(p.message)}</div>')

    if recipe.flags:
        out.append(f"<h2>Needs your attention ({len(recipe.flags)})</h2>")
        for f in recipe.flags:
            out.append(f'<div class="card flag"><div class="label">{esc(f.problem.replace("_", " "))} · {esc(f.field)}</div>'
                       f"{esc(f.explanation)}{_q(f.quote)}</div>")

    if recipe.suggestions:
        out.append(f"<h2>Suggestions ({len(recipe.suggestions)})</h2>"
                   '<p class="details">Best guesses. Not part of the recipe unless you accept them.</p>')
        for s in recipe.suggestions:
            out.append(f'<div class="card sugg"><div class="label">Suggestion · {esc(s.field)}</div>'
                       f"<b>{esc(s.value)}</b><br>{esc(s.reason)}{_q(s.quote)}</div>")

    # The recipe preview, in the book's order.
    r = recipe
    sy = r.servings_or_yield
    details = (f"Prep time: {_val(r.prep_time)} | Cook time: {_val(r.cook_time)} | "
               f"Total time: {_val(r.total_time)} | "
               + (f"{esc(sy.label)}: {esc(sy.value)}" if sy else f"Servings: {_val(None)}"))
    out.append('<h2>Preview</h2><div class="recipe">')
    out.append(f"<h3>{_val(r.title)}</h3><p class='details'>{details}</p><hr>")
    out.append("<h3>Ingredients</h3><ul>")
    for g in r.ingredient_groups:
        items = "".join(f"<li>{esc(i)}</li>" for i in g.items)
        out.append(f"<li>{esc(g.name)}:<ul>{items}</ul></li>" if g.name else items)
    out.append("</ul><h3>Instructions</h3><ol>")
    for s in r.steps:
        opts = "".join(f"<li><b>{esc(o.name)}:</b> {esc(o.text)}</li>" for o in s.options)
        out.append(f"<li><b>{esc(s.name)}:</b> {esc(s.text)}" + (f"<ul>{opts}</ul>" if opts else "") + "</li>")
    out.append("</ol>")

    m = r.macros
    label = "From the recipe" if m.source == "recipe" else "Estimate"
    out.append(f'<h3>Macros <span class="label">{label}</span></h3><p>'
               f"Calories: {_val(m.calories)} | Protein: {_val(m.protein)} | Carbs: {_val(m.carbs)} | Fat: {_val(m.fat)}"
               + (f"<br><span class='details'>{esc(m.basis)}</span>" if m.basis else "")
               + (f"<br><span class='details'>{esc(m.note)}</span>" if m.note else "") + "</p>")

    out.append(f'<hr><h3>Link:</h3><ul><li><a href="{esc(source_url)}" rel="noreferrer">{esc(source_url)}</a></li></ul></div>')

    if image_url:
        out.append(f'<h3>Photo</h3><img src="{esc(image_url)}" alt="Recipe photo" referrerpolicy="no-referrer" '
                   'loading="lazy" style="max-width:100%;border-radius:8px">'
                   '<p class="details">Added to the doc if Google Docs can use it (PNG, JPEG, or GIF).</p>')
    else:
        out.append('<p class="details">No recipe photo found on the page; the tab will have no photo.</p>')

    out.append(_save_form(recipe, source_url, image_url, categories, blocked=bool(blocking)))
    return page("".join(out))


def _save_form(recipe: Recipe, source_url: str, image_url: str | None, categories: list[str], blocked: bool) -> str:
    if blocked:
        return '<p class="error">Fix the problems at the top before saving.</p>'
    options = "".join(f'<option value="{esc(c)}">{esc(c)}</option>' for c in categories)
    # No database: the recipe rides along in a hidden field and is checked again on save.
    return f"""
<h2>Save</h2>
<form method="post" action="/save" onsubmit="this.querySelector('button').disabled=true;
  this.querySelector('button').textContent='Saving…';">
  <input type="hidden" name="recipe_json" value="{esc(recipe.model_dump_json())}">
  <input type="hidden" name="source_url" value="{esc(source_url)}">
  <input type="hidden" name="image_url" value="{esc(image_url or '')}">
  <label>Category
    <select name="category" required style="width:100%;font-size:1rem;padding:.6rem;margin-top:.3rem">
      <option value="" selected disabled>Pick one</option>{options}
    </select>
  </label>
  <button type="submit">Save to recipe book</button>
  <p class="details">Adds a new tab at the end of that category. Flags and suggestions go in a Notes section.</p>
</form>"""


def saved(title: str, category: str, tab_url: str, notes: list[str]) -> HTMLResponse:
    body = (f'<p>Saved <b>{esc(title)}</b> to <b>{esc(category)}</b>.</p>'
            f'<p><a href="{esc(tab_url)}" rel="noreferrer">Open the tab in Google Docs</a></p>')
    body += "".join(f'<div class="card flag">{esc(n)}</div>' for n in notes)
    return page(body + form())
