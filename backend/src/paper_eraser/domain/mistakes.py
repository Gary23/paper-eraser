"""Immutable mistake book records, input rules and pixel-only PDF plans."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from paper_eraser.domain.enums import ImageFormat
from paper_eraser.domain.errors import InvalidMistakeRequestError

MAX_MISTAKE_COUNT = 2_147_483_647
MAX_CUSTOM_CATEGORIES_PER_USER = 100
MAX_CUSTOM_TAGS_PER_USER = 200

PRESET_MISTAKE_CATEGORIES = ("数学", "语文", "英语", "科学", "道法", "其他")
PRESET_MISTAKE_TAGS = (
    "计算粗心",
    "审题不清",
    "概念模糊",
    "应用题",
    "几何图形",
    "易错题",
    "难题",
    "期中期末",
)


def validate_mistake_id(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise InvalidMistakeRequestError("Invalid mistake ID.")


def _text(value: str, field: str, minimum: int, maximum: int) -> str:
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum or "\0" in value:
        raise InvalidMistakeRequestError(
            f"Invalid {field} (expected {minimum}..{maximum} characters)."
        )
    return value.strip()


def normalize_tags(tags: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(tags, (tuple, list)):
        raise InvalidMistakeRequestError("Expected a tag list.")
    result = tuple(dict.fromkeys(_text(tag, "tag", 1, 24) for tag in tags))
    if len(result) > 10:
        raise InvalidMistakeRequestError("At most ten tags are allowed.")
    return result


def _nonnegative(value: int, maximum: int = MAX_MISTAKE_COUNT) -> None:
    if type(value) is not int or not 0 <= value <= maximum:
        raise InvalidMistakeRequestError("Expected a nonnegative integer within storage range.")


@dataclass(frozen=True, slots=True)
class MistakeRecord:
    id: str
    owner_user_id: str
    title: str
    category: str
    tags: tuple[str, ...]
    practice_count: int
    correct_count: int
    image_rel_path: str
    image_format: ImageFormat
    width: int
    height: int
    file_size_bytes: int
    created_at_epoch_s: int
    updated_at_epoch_s: int
    deleted_at_epoch_s: int | None = None


@dataclass(frozen=True, slots=True)
class MistakeFields:
    category: str
    title: str = ""
    tags: tuple[str, ...] = ()
    practice_count: int = 0
    correct_count: int = 0

    def normalized(self) -> MistakeFields:
        _nonnegative(self.practice_count)
        _nonnegative(self.correct_count)
        if self.correct_count > self.practice_count:
            raise InvalidMistakeRequestError("Correct count exceeds practice count.")
        return replace(
            self,
            category=_text(self.category, "category", 1, 32),
            title=_text(self.title, "title", 0, 120),
            tags=normalize_tags(self.tags),
        )


@dataclass(frozen=True, slots=True)
class MistakeUpdatePatch:
    category: str | None = None
    title: str | None = None
    tags: tuple[str, ...] | None = None
    practice_count: int | None = None
    correct_count: int | None = None

    def apply(self, record: MistakeRecord) -> MistakeFields:
        return MistakeFields(
            record.category if self.category is None else self.category,
            record.title if self.title is None else self.title,
            record.tags if self.tags is None else self.tags,
            record.practice_count if self.practice_count is None else self.practice_count,
            record.correct_count if self.correct_count is None else self.correct_count,
        ).normalized()


@dataclass(frozen=True, slots=True)
class MistakeQuery:
    trashed: bool = False
    category: str | None = None
    tags: tuple[str, ...] = ()
    min_practice_count: int | None = None
    max_practice_count: int | None = None
    min_correct_count: int | None = None
    max_correct_count: int | None = None
    limit: int = 100
    offset: int = 0

    def normalized(self) -> MistakeQuery:
        _nonnegative(self.limit)
        _nonnegative(self.offset, 2**63 - 1)
        if not isinstance(self.trashed, bool) or not 1 <= self.limit <= 200:
            raise InvalidMistakeRequestError("Invalid list options.")
        for low, high in (
            (self.min_practice_count, self.max_practice_count),
            (self.min_correct_count, self.max_correct_count),
        ):
            if low is not None:
                _nonnegative(low)
            if high is not None:
                _nonnegative(high)
                if low is not None and low > high:
                    raise InvalidMistakeRequestError("Minimum exceeds maximum.")
        category = None if self.category is None else _text(self.category, "category", 1, 32)
        return replace(self, category=category, tags=normalize_tags(self.tags))


@dataclass(frozen=True, slots=True)
class MistakeList:
    items: tuple[MistakeRecord, ...]
    total: int
    trashed: bool


@dataclass(frozen=True, slots=True)
class MistakeMeta:
    categories: tuple[str, ...]
    tags: tuple[str, ...]
    max_pdf_items: int
    preset_categories: tuple[str, ...] = PRESET_MISTAKE_CATEGORIES
    preset_tags: tuple[str, ...] = PRESET_MISTAKE_TAGS


@dataclass(frozen=True, slots=True)
class PdfCardPlan:
    item_index: int
    x: int
    y: int
    width: int
    height: int
    image_width: int
    image_height: int


@dataclass(frozen=True, slots=True)
class PdfPagePlan:
    cards: tuple[PdfCardPlan, ...]
    content_top: int
