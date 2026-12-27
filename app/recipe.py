"""The recipe structure Claude fills in (via structured outputs).

Field descriptions below are sent to Claude as part of the schema, so they
work like part of the prompt. Edit them alongside your system prompt.

Rules this structure encodes (see CLAUDE.md and CONSTITUTION.md):
- Recipe fields hold only what the source says. Missing -> None, plus a Flag.
- Best guesses go in `suggestions`, never in recipe fields, each with the
  exact source quote it's based on.
- Macros are always present and say whether they came from the recipe or are
  an estimate.
- Every field is required but may be None, because the API docs warn that
  Claude may skip optional fields even when the page has the value.
- The source link isn't here: the app knows the URL it fetched and adds it
  itself, so Claude can't mistype it.
"""

from typing import Literal

from pydantic import BaseModel, Field


class ServingsOrYield(BaseModel):
    label: Literal["Servings", "Yield"] = Field(
        description="Whichever word the source uses. Use 'Servings' if it says something like 'Serves' or 'Makes'."
    )
    value: str = Field(description="Exactly as the source writes it, e.g. '4 people' or '2 loaves'.")


class IngredientGroup(BaseModel):
    name: str | None = Field(
        description="Group heading such as 'Sauce' or 'Spices'. None if the source doesn't group ingredients."
    )
    items: list[str] = Field(
        description="Each ingredient exactly as written in the source, including amount and unit, e.g. '1 ½ cups beef broth'."
    )


class StepOption(BaseModel):
    name: str = Field(description="Short name of the option, e.g. 'Slow Cooker Option'.")
    text: str = Field(description="The option's instructions, as the source says them.")


class Step(BaseModel):
    name: str = Field(description="A short name for the step, e.g. 'Sear the Meat'. Describe the step; add nothing new.")
    text: str = Field(description="The step's instructions, as the source says them.")
    options: list[StepOption] = Field(
        description="Alternative ways to do this step, such as slow cooker vs oven. Empty if none."
    )


class Macros(BaseModel):
    source: Literal["recipe", "estimate"] = Field(
        description="'recipe' only if the source itself lists these numbers. Otherwise 'estimate'."
    )
    basis: str | None = Field(description="What the numbers are per, e.g. 'per serving'. None if unknown.")
    calories: str | None
    protein: str | None
    carbs: str | None
    fat: str | None
    note: str | None = Field(
        description="For estimates: anything that makes the estimate less reliable, such as missing amounts."
    )


class Flag(BaseModel):
    field: str = Field(description="Which part of the recipe, e.g. 'cook_time' or 'ingredient: beef broth'.")
    problem: Literal["missing", "unreadable", "looks_wrong"]
    quote: str | None = Field(
        description="The exact text from the source this flag is about, copied character for character. None only if there is nothing to quote."
    )
    explanation: str


class Suggestion(BaseModel):
    field: str = Field(description="Which part of the recipe this would fill or fix.")
    value: str = Field(description="The suggested value. This is a guess and is never copied into the recipe fields.")
    quote: str = Field(description="The exact text from the source this guess is based on, copied character for character.")
    reason: str


class Recipe(BaseModel):
    title: str | None
    prep_time: str | None = Field(description="Exactly as written in the source.")
    cook_time: str | None = Field(description="Exactly as written in the source.")
    total_time: str | None = Field(
        description="Only if the source states it. Never calculated. A calculated total belongs in suggestions."
    )
    servings_or_yield: ServingsOrYield | None
    ingredient_groups: list[IngredientGroup]
    steps: list[Step]
    macros: Macros
    flags: list[Flag]
    suggestions: list[Suggestion]
