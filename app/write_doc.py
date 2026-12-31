"""Turn a Recipe into a formatted tab in the Google Doc.

How it builds a tab:
1. Create an empty sub-tab under the chosen category (at the end).
2. One batchUpdate inserts all the text at once, then styles it. Bullets go
   last and bottom-up, because creating bullets deletes the leading tab
   characters that set nesting, which shifts everything after them.
3. With a photo: step 2 leaves an empty paragraph where the ingredients go and
   puts a 1x2 table there. We read the tab back to find the table's cells,
   then a second batchUpdate fills them: ingredients left, photo right, no
   borders. (The API can't make floating images like the hand-made tabs.)
If anything fails after the tab exists, the tab is deleted so no half-written
recipe is left behind.
"""

import re
from dataclasses import dataclass, field

from googleapiclient.errors import HttpError

from app import tidy
from app.docs import _service
from app.fetch import check_image
from app.recipe import Recipe

CATEGORIES = ["Breakfast", "Lunch", "Dinner"]
FONT = "Roboto Mono"
TITLE_SIZE = 13  # matches the hand-made tabs
QUOTE_COLOR = {"red": 0.6, "green": 0.36, "blue": 0.0}  # amber, same as the preview
RULE_COLOR = {"red": 0.6, "green": 0.6, "blue": 0.6}
PHOTO_WIDTH_PT = 210
INGREDIENT_COL_PT = 258  # page text width is about 468 pt
BULLETS = "BULLET_DISC_CIRCLE_SQUARE"
NUMBERS = "NUMBERED_DECIMAL_ALPHA_ROMAN"


class WriteError(Exception):
    """A problem worth showing to the user as-is."""


@dataclass
class Result:
    tab_id: str
    notes: list[str] = field(default_factory=list)  # things to tell the user, e.g. why no photo


@dataclass
class _Para:
    text: str  # without the trailing newline; leading "\t" sets list nesting
    kind: str  # title, details, rule, plain, list
    preset: str | None = None  # bullet preset for list paragraphs
    spans: list[tuple[int, int, str, object]] = field(default_factory=list)  # (start, end, style, value) within text

    def __post_init__(self) -> None:
        self.text = _flat(self.text)


# Any line break inside a paragraph's text would start a new paragraph in the
# doc (and a new numbered step), so turn them into spaces.
_BREAKS = re.compile(r"\s*[\r\n\v\f\u2028\u2029]+\s*")


def _flat(s: str) -> str:
    return _BREAKS.sub(" ", s)


class _Builder:
    """Collects paragraphs, then computes every index from one inserted string."""

    def __init__(self) -> None:
        self.paras: list[_Para] = []

    def add(self, text: str, kind: str = "plain", preset: str | None = None) -> _Para:
        p = _Para(text, kind, preset)
        self.paras.append(p)
        return p

    def text(self) -> str:
        return "".join(p.text + "\n" for p in self.paras)

    def requests(self, start: int) -> list[dict]:
        """Styling requests for this text inserted at `start`."""
        reqs: list[dict] = []
        total = len(self.text())
        reqs.append(_text_style(start, start + total, {"weightedFontFamily": {"fontFamily": FONT}}, "weightedFontFamily"))
        pos = start
        runs: list[tuple[int, int, str]] = []  # contiguous list paragraphs with the same preset
        for p in self.paras:
            end = pos + len(p.text) + 1
            if p.kind == "title":
                reqs.append({"updateParagraphStyle": {"range": {"startIndex": pos, "endIndex": end},
                             "paragraphStyle": {"namedStyleType": "HEADING_3"}, "fields": "namedStyleType"}})
                reqs.append(_text_style(pos, end, {"fontSize": {"magnitude": TITLE_SIZE, "unit": "PT"},
                                                   "weightedFontFamily": {"fontFamily": FONT}},
                                        "fontSize,weightedFontFamily"))
            elif p.kind == "rule":
                border = {"color": {"color": {"rgbColor": RULE_COLOR}}, "width": {"magnitude": 1, "unit": "PT"},
                          "padding": {"magnitude": 1, "unit": "PT"}, "dashStyle": "SOLID"}
                reqs.append({"updateParagraphStyle": {"range": {"startIndex": pos, "endIndex": end},
                             "paragraphStyle": {"borderBottom": border}, "fields": "borderBottom"}})
            for s, e, style, value in p.spans:
                if style == "link":
                    reqs.append(_text_style(pos + s, pos + e, {"link": {"url": value}}, "link"))
                elif style == "italic":
                    reqs.append(_text_style(pos + s, pos + e, {"italic": True}, "italic"))
                elif style == "quote":
                    reqs.append(_text_style(pos + s, pos + e, {"foregroundColor": {"color": {"rgbColor": QUOTE_COLOR}}},
                                            "foregroundColor"))
            if p.kind == "list":
                if runs and runs[-1][1] == pos and runs[-1][2] == p.preset:
                    runs[-1] = (runs[-1][0], end, p.preset)
                else:
                    runs.append((pos, end, p.preset))
            pos = end
        # Bullets last, bottom-up: each one deletes leading tabs, shifting only later text.
        for s, e, preset in reversed(runs):
            reqs.append({"createParagraphBullets": {"range": {"startIndex": s, "endIndex": e}, "bulletPreset": preset}})
        return reqs


def _text_style(start: int, end: int, style: dict, fields: str) -> dict:
    return {"updateTextStyle": {"range": {"startIndex": start, "endIndex": end}, "textStyle": style, "fields": fields}}


def _with_tab(reqs: list[dict], tab_id: str) -> list[dict]:
    """Every range and location must name the tab, or it lands in the first tab."""
    for r in reqs:
        body = next(iter(r.values()))
        for key in ("range", "location", "endOfSegmentLocation", "tableStartLocation"):
            if key in body:
                body[key]["tabId"] = tab_id
        if "tableRange" in body:
            body["tableRange"]["tableCellLocation"]["tableStartLocation"]["tabId"] = tab_id
    return reqs


def _quote(p: _Para, quote: str | None) -> None:
    """Append a source quote in quotation marks, styled in the quote color."""
    if quote:
        p.text += " "
        start = len(p.text)
        p.text += f"“{_flat(quote).strip()}”"
        p.spans.append((start, len(p.text), "quote", None))


def _ingredients(b: _Builder, recipe: Recipe) -> None:
    b.add("Ingredients")
    for g in recipe.ingredient_groups:
        if g.name:
            name = g.name.strip()
            b.add(name if name.endswith(":") else name + ":", "list", BULLETS)
        for item in g.items:
            b.add(("\t" if g.name else "") + tidy.ingredient(item), "list", BULLETS)


MY_VERSION_LINE = "My version · changed from the original (see Link)"


def _head(b: _Builder, recipe: Recipe, my_version: bool) -> None:
    b.add(recipe.title or "", "title")
    if my_version:
        p = b.add(MY_VERSION_LINE)
        p.spans.append((0, len(MY_VERSION_LINE), "italic", None))
    details = []
    for label, value in (("Prep time", recipe.prep_time), ("Cook time", recipe.cook_time),
                         ("Total time", recipe.total_time)):
        if value:  # decision: leave missing items out of the doc
            details.append(f"{label}: {value}")
    if recipe.servings_or_yield:
        details.append(f"{recipe.servings_or_yield.label}: {recipe.servings_or_yield.value}")
    if details:
        b.add(" | ".join(details))
    m = recipe.macros
    parts = [f"{label}: {v}" for label, v in (("Calories", m.calories), ("Protein", m.protein),
                                               ("Carbs", m.carbs), ("Fat", m.fat)) if v]
    if parts:
        if my_version:  # decision: keep the original's numbers, labeled as such
            label = ("from the original recipe, before my changes" if m.source == "recipe"
                     else "estimate for the original recipe, before my changes")
        else:
            label = "from the recipe" if m.source == "recipe" else "estimate"
        basis = f", {m.basis}" if m.basis else ""
        b.add(f"Macros ({label}{basis}): " + " | ".join(parts))
    b.add("", "rule")


def _named(name: str, text: str) -> str:
    return f"{name.strip()}: {tidy.text(text)}" if name.strip() else tidy.text(text)


def _tail(b: _Builder, recipe: Recipe, source: str) -> None:
    b.add("Instructions")
    for s in recipe.steps:
        b.add(_named(s.name, s.text), "list", NUMBERS)
        for o in s.options:
            b.add("\t" + _named(o.name, o.text), "list", NUMBERS)
    b.add("", "rule")
    b.add("Link:")
    source = source.strip()
    link = b.add(source, "list", BULLETS)
    if source.lower().startswith(("http://", "https://")):  # e.g. "Grandma's card" is plain text
        link.spans.append((0, len(source), "link", source))

    notes = []
    for f in recipe.flags:
        p = _Para(f"{f.problem.replace('_', ' ').capitalize()} ({f.field.replace('_', ' ')}): {f.explanation}", "list", BULLETS)
        _quote(p, f.quote)
        notes.append(p)
    for s in recipe.suggestions:
        p = _Para(f"Suggestion ({s.field.replace('_', ' ')}): {s.value.rstrip('.')}. {s.reason}", "list", BULLETS)
        _quote(p, s.quote)
        notes.append(p)
    if recipe.macros.source == "estimate" and recipe.macros.note:
        notes.append(_Para(f"Macros are an estimate: {recipe.macros.note}", "list", BULLETS))
    if notes:
        b.add("Notes:")
        b.paras.extend(notes)


def _tab_titles(tabs: list[dict]) -> list[str]:
    out = []
    for t in tabs:
        out.append(t["tabProperties"]["title"])
        out += _tab_titles(t.get("childTabs", []))
    return out


def _find_table(doc_tab: dict) -> dict:
    for el in doc_tab["body"]["content"]:
        if "table" in el:
            return el
    raise WriteError("Couldn't find the ingredients table after creating it.")


def write_recipe(recipe: Recipe, source: str, category: str, image_url: str | None,
                 my_version: bool, doc_id: str) -> Result:
    if category not in CATEGORIES:
        raise WriteError("Pick a category.")
    if not recipe.title:
        raise WriteError("A recipe needs a title before it can be saved.")
    docs = _service().documents()

    # includeTabsContent must be true for `tabs` to be filled in; the field mask
    # keeps the response to just the tab names.
    doc = docs.get(documentId=doc_id, includeTabsContent=True,
                   fields="tabs(tabProperties(tabId,title),childTabs(tabProperties(title),childTabs(tabProperties(title))))").execute()
    parent = next((t for t in doc["tabs"] if t["tabProperties"]["title"] == category), None)
    if parent is None:
        raise WriteError(f'There\'s no "{category}" tab in the doc.')
    if recipe.title in _tab_titles(doc["tabs"]):
        raise WriteError(f'A tab named "{recipe.title}" already exists. Google Docs needs unique tab names.')

    result = Result(tab_id="")
    photo_problem = check_image(image_url) if image_url else None
    use_photo = bool(image_url) and photo_problem is None
    if photo_problem:
        result.notes.append(f"Saved without a photo: {photo_problem}.")

    reply = docs.batchUpdate(documentId=doc_id, body={"requests": [{"addDocumentTab": {"tabProperties": {
        "title": recipe.title, "parentTabId": parent["tabProperties"]["tabId"]}}}]}).execute()
    tab_id = reply["replies"][0]["addDocumentTab"]["tabProperties"]["tabId"]
    result.tab_id = tab_id

    try:
        # Step 2: everything except (with a photo) the ingredients.
        b = _Builder()
        _head(b, recipe, my_version)
        if not use_photo:
            _ingredients(b, recipe)
        table_at = len(b.text())  # start of the "Instructions" paragraph; the table goes right before it
        _tail(b, recipe, source)
        # The new tab already ends with one empty paragraph, so drop our last
        # newline and let the tab's own newline end the last paragraph.
        reqs = [{"insertText": {"location": {"index": 1}, "text": b.text()[:-1]}}] + b.requests(1)
        if use_photo:
            reqs.append({"insertTable": {"location": {"index": 1 + table_at}, "rows": 1, "columns": 2}})
        docs.batchUpdate(documentId=doc_id, body={"requests": _with_tab(reqs, tab_id)}).execute()

        if use_photo:
            try:
                _fill_table(docs, doc_id, tab_id, recipe, image_url)
            except HttpError as e:
                # Usually Google couldn't fetch or read the photo. Retry without it.
                print(f"Photo insert failed, retrying without it: {e}")
                _fill_table(docs, doc_id, tab_id, recipe, None)
                result.notes.append("Saved without a photo: Google Docs couldn't load the recipe photo.")
    except Exception:
        try:
            docs.batchUpdate(documentId=doc_id, body={"requests": [{"deleteTab": {"tabId": tab_id}}]}).execute()
        except HttpError as cleanup_error:
            print(f"Couldn't delete half-written tab {tab_id}: {cleanup_error}")
        raise
    return result


def _fill_table(docs, doc_id: str, tab_id: str, recipe: Recipe, image_url: str | None) -> None:
    doc = docs.get(documentId=doc_id, includeTabsContent=True).execute()
    tab = _find_tab(doc["tabs"], tab_id)
    table_el = _find_table(tab["documentTab"])
    cells = table_el["table"]["tableRows"][0]["tableCells"]
    left = cells[0]["content"][0]["startIndex"]
    right = cells[1]["content"][0]["startIndex"]
    table_start = {"index": table_el["startIndex"]}

    no_border = {"width": {"magnitude": 0, "unit": "PT"}, "dashStyle": "SOLID",
                 "color": {"color": {"rgbColor": {"red": 1, "green": 1, "blue": 1}}}}
    reqs: list[dict] = [
        {"updateTableCellStyle": {"tableStartLocation": dict(table_start),
                                  "tableCellStyle": {k: no_border for k in ("borderLeft", "borderRight", "borderTop", "borderBottom")},
                                  "fields": "borderLeft,borderRight,borderTop,borderBottom"}},
        {"updateTableColumnProperties": {"tableStartLocation": dict(table_start), "columnIndices": [0],
                                         "tableColumnProperties": {"widthType": "FIXED_WIDTH",
                                                                   "width": {"magnitude": INGREDIENT_COL_PT, "unit": "PT"}},
                                         "fields": "width,widthType"}},
    ]
    if image_url:  # right cell first: it's later in the doc, so filling the left cell after won't shift it
        reqs.append({"insertInlineImage": {"location": {"index": right}, "uri": image_url,
                                           "objectSize": {"width": {"magnitude": PHOTO_WIDTH_PT, "unit": "PT"}}}})
    b = _Builder()
    _ingredients(b, recipe)
    text = b.text().rstrip("\n")  # the cell already ends with its own newline
    reqs.append({"insertText": {"location": {"index": left}, "text": text}})
    reqs += b.requests(left)
    docs.batchUpdate(documentId=doc_id, body={"requests": _with_tab(reqs, tab_id)}).execute()


def _find_tab(tabs: list[dict], tab_id: str) -> dict:
    for t in tabs:
        if t["tabProperties"]["tabId"] == tab_id:
            return t
        found = _find_tab(t.get("childTabs", []), tab_id)
        if found:
            return found
    return None
