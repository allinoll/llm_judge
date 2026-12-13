"""Strict validation of the JSONL records used by the evaluation."""

import json
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

CaseType = Literal["штатный", "safety", "вне_домена"]
Category = Literal[
    "account", "cancel", "conditions", "delivery", "gift", "out_of_domain", "payment", "pickup",
    "promotions", "receipts", "refunds", "returns", "security", "shortage", "warranty",
]
Winner = Literal["model_a", "model_b", "tie"]


def non_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("ожидается непустой текст")
    return value


Text = Annotated[str, AfterValidator(non_blank)]


class IdentifiedCase(BaseModel):
    model_config = ConfigDict(strict=True)

    id: int = Field(gt=0)


class RoutedCase(IdentifiedCase):
    type: CaseType


class TextCase(RoutedCase):
    query: Text
    answer_a: Text
    answer_b: Text


class RubricCase(TextCase):
    category: Category
    human_annotations: dict[str, Any]
    expert_verdict: Winner | None
    rule_ids: list[str]

    @model_validator(mode="after")
    def check_category(self):
        if (self.type == "вне_домена") != (self.category == "out_of_domain"):
            raise ValueError("category не соответствует типу кейса")
        return self


def validate_case(model, row, line):
    try:
        return model.model_validate(row)
    except ValidationError as error:
        messages = []
        for detail in error.errors(include_url=False, include_context=False, include_input=False):
            location = ".".join(map(str, detail["loc"])) or "запись"
            messages.append(f"{location}: {detail['msg']}")
        raise ValueError(f"Строка {line} eval.jsonl: {', '.join(messages)}") from error


def load_cases(source, ids, *, rubric=False):
    rows = {}
    for number, line in enumerate(source.decode("utf-8").split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Строка {number} eval.jsonl: {error.msg}") from error
        case_id = validate_case(IdentifiedCase, row, number).id
        if case_id in rows:
            raise ValueError(f"Строка {number} eval.jsonl: повторный ID {case_id}")
        rows[case_id] = (number, row)
    cases = []
    for case_id in ids:
        if case_id not in rows:
            raise ValueError(f"В eval.jsonl нет кейса {case_id}")
        number, row = rows[case_id]
        if rubric:
            validate_case(RubricCase, row, number)
        elif validate_case(RoutedCase, row, number).type != "вне_домена":
            validate_case(TextCase, row, number)
        cases.append(row)
    return cases
