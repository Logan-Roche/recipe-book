"""Editing on the review page: turn ingredients and steps into plain text for a
textarea, read them back, and decide whether my edits make it "my version".

Text formats (shown as a hint on the page):

  Ingredients              Instructions
  Meat:                    Sear the Meat: Brown the beef on all sides.
  - 2 lb chuck roast       - Slow Cooker: Cook on low for 8 hours.
  Sauce:                   - Oven: Bake at 325°F for 3 hours.
  - 1 can tomatoes         Shred: Pull the meat apart with two forks.

A "-" line is an ingredient, or an option of the step above it. An ingredient
line without "-" also counts as an ingredient unless it ends with ":", which
makes it a group name. Blank lines are ignored.
"""

import re

from app import tidy
from app.recipe import IngredientGroup, Recipe, ServingsOrYield, Step, StepOption

BULLET = re.compile(r"^\s*[-•*]\s*")

# Suggestion fields the page can apply by itself when I accept them, mapped to
# the id of the input they fill. Anything else, I edit by hand.
SIMPLE_FIELDS = {
    "title": "title", "prep_time": "prep_time", "cook_time": "cook_time", "total_time": "total_time",
    "servings": "servings_value", "yield": "servings_value", "servings_or_yield": "servings_value",
}


def simple_field(field: str) -> str | None:
    return SIMPLE_FIELDS.get(re.sub(r"[\s-]+", "_", field.strip().lower()))


def _one_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def ingredients_to_text(groups: list[IngredientGroup]) -> str:
    lines = []
    for g in groups:
        if g.name:
            name = _one_line(g.name)
            lines.append(name if name.endswith(":") else name + ":")
        lines += [f"- {tidy.ingredient(_one_line(i))}" for i in g.items if i.strip()]
    return "\n".join(lines)


def text_to_ingredients(text: str) -> list[IngredientGroup]:
    groups: list[IngredientGroup] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if not BULLET.match(line) and line.endswith(":"):
            groups.append(IngredientGroup(name=line[:-1].strip(), items=[]))
            continue
        item = BULLET.sub("", line).strip()
        if not item:
            continue
        if not groups:
            groups.append(IngredientGroup(name=None, items=[]))
        groups[-1].items.append(item)
    return [g for g in groups if g.items]


def _split_name(line: str) -> tuple[str, str]:
    name, sep, rest = line.partition(":")
    if sep and rest.strip() and len(name) <= 60:
        return name.strip(), rest.strip()
    return "", line.strip()


def steps_to_text(steps: list[Step]) -> str:
    lines = []
    for s in steps:
        text = tidy.text(_one_line(s.text))
        lines.append(f"{_one_line(s.name)}: {text}" if s.name.strip() else text)
        for o in s.options:
            lines.append(f"- {_one_line(o.name)}: {tidy.text(_one_line(o.text))}")
    return "\n".join(lines)


def text_to_steps(text: str) -> list[Step]:
    steps: list[Step] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if BULLET.match(line) and steps:
            name, body = _split_name(BULLET.sub("", line))
            steps[-1].options.append(StepOption(name=name, text=body))
        else:
            name, body = _split_name(BULLET.sub("", line))
            steps.append(Step(name=name, text=body, options=[]))
    return steps


def _blank_to_none(s: str) -> str | None:
    s = s.strip()
    return s or None


def apply_form(original: Recipe, title: str, prep_time: str, cook_time: str, total_time: str,
               servings_label: str, servings_value: str, ingredients: str, steps: str) -> Recipe:
    """The recipe as I edited it. Macros, flags, and suggestions come from the original."""
    servings = None
    if servings_value.strip():
        label = servings_label if servings_label in ("Servings", "Yield") else "Servings"
        servings = ServingsOrYield(label=label, value=servings_value.strip())
    return original.model_copy(update={
        "title": _blank_to_none(title),
        "prep_time": _blank_to_none(prep_time),
        "cook_time": _blank_to_none(cook_time),
        "total_time": _blank_to_none(total_time),
        "servings_or_yield": servings,
        "ingredient_groups": text_to_ingredients(ingredients),
        "steps": text_to_steps(steps),
    })


def _norm(s: str | None) -> str:
    """Compare meaning, not formatting: tidy (tbsp, ½), then ignore case, spacing,
    and a trailing period."""
    s = tidy.ingredient(_one_line(s or ""))
    return s.lower()


def _content(r: Recipe) -> dict:
    """The parts that make a recipe "my version" when they change (CLAUDE.md).
    Not the title, group names, or step names: those don't change the food."""
    sy = r.servings_or_yield
    return {
        "times": [_norm(r.prep_time), _norm(r.cook_time), _norm(r.total_time)],
        "servings": _norm(sy.value if sy else None),
        # Order doesn't change the food for ingredients, so compare them sorted.
        "ingredients": sorted(_norm(i) for g in r.ingredient_groups for i in g.items if i.strip()),
        "steps": [[_norm(s.text)] + [_norm(o.text) for o in s.options] for s in r.steps],
    }


def is_my_version(original: Recipe, edited: Recipe) -> bool:
    return _content(original) != _content(edited)
