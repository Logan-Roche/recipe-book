"""Checks our code runs on Claude's output. Claude's answer is never trusted blindly."""

import json
import re
from dataclasses import dataclass

from app.fetch import Page
from app.recipe import Recipe


@dataclass
class Problem:
    blocking: bool  # True: can't be saved until fixed. False: shown as a warning.
    message: str


def _norm(s: str) -> str:
    """Collapse whitespace so line breaks in the page don't break quote matching."""
    return re.sub(r"\s+", " ", s).strip().lower()


def page_text(page: Page) -> str:
    """Everything Claude saw from a web page, for checking quotes against."""
    return page.text + " " + json.dumps(page.recipe_json_ld, ensure_ascii=False)


def required(recipe: Recipe, source: str) -> list[Problem]:
    """The parts a recipe must have before it can be saved (decided in CLAUDE.md).
    Run again on save, because the recipe comes back from the browser."""
    problems: list[Problem] = []
    if not (recipe.title or "").strip():
        problems.append(Problem(True, "Missing a title."))
    if not any(item.strip() for g in recipe.ingredient_groups for item in g.items):
        problems.append(Problem(True, "No ingredients."))
    if not any(s.text.strip() for s in recipe.steps):
        problems.append(Problem(True, "No instructions."))
    if not source.strip():
        problems.append(Problem(True, "Missing a source."))
    return problems


def validate(recipe: Recipe, source: str, source_text: str | None) -> list[Problem]:
    """source_text is what Claude read (page or pasted text). None for photos,
    where there's no text to check quotes against."""
    problems = required(recipe, source)
    if source_text is None:
        problems.append(Problem(False, "This came from a photo, so the app can't check the quotes "
                                       "automatically. Compare them with your photo."))
        return problems

    # Every quote must really be in the source. A quote that isn't is itself
    # made up, which the constitution treats as worse than a gap.
    text = _norm(source_text)
    for f in recipe.flags:
        if f.quote and _norm(f.quote) not in text:
            problems.append(Problem(False, f'The quote for the flag on "{f.field}" isn\'t in the source. Treat that flag with caution.'))
    for s in recipe.suggestions:
        if _norm(s.quote) not in text:
            problems.append(Problem(False, f'The quote for the suggestion on "{s.field}" isn\'t in the source. Treat that suggestion with caution.'))

    # Macros labeled "from the recipe" should be numbers the source actually shows.
    if recipe.macros.source == "recipe" and recipe.macros.calories:
        digits = re.search(r"\d+", recipe.macros.calories)
        if digits and digits.group() not in text:
            problems.append(Problem(False, "Macros are labeled as from the recipe, but the calorie number isn't in the source."))

    return problems
