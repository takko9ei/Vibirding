"""Validate a model's query intent and resolve it into C1 read conditions."""

from __future__ import annotations

import json
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, TypeAdapter
from sqlalchemy.orm import Session

from ..db.repository import ObservationRepository, OutingRepository, SpeciesRepository
from ..schemas import ModelResponse, ObservationListResponse
from ..tools import locations
from .observation_query import ObservationCursor, ObservationFilters, ObservationListQuery, ObservationPage, observation_date_issue
from .observations import ObservationReadService
from .outings import OutingSummary
from .taxonomy import normalize_name

if TYPE_CHECKING:
    from .dialogue_write import DialogueWriteService, WriteClarification, WritePreview

TIMEZONE = "Asia/Tokyo"
_GROUPS = json.loads(Path(__file__).with_name("dialogue_groups.json").read_text(encoding="utf-8"))
_GROUP_LABELS = {"raptors": "猛禽", "shorebirds": "鸻鹬类"}

ReadKind = Literal["list_observations", "count_observations", "count_species"]
Group = Literal["raptors", "shorebirds"]
Slot = Literal["place", "species_id", "outing_id"]
SelectionSlot = Literal[Slot, "observation_id", "change_place", "change_species_id"]


def _plain_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Query text cannot contain NUL characters")
    return value


def _name(value: str) -> str:
    try:
        UUID(value)
    except ValueError:
        return value
    raise ValueError("Names must be text from the question, not UUIDs")


def _iso_date(value: object) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and observation_date_issue(value) is None:
        return date.fromisoformat(value)
    raise ValueError("Date must use YYYY-MM-DD")


Question = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(_plain_text),
]
Name = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_plain_text), AfterValidator(_name),
]
IsoDate = Annotated[date, BeforeValidator(_iso_date)]
Cursor = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AbsoluteTime(_StrictModel):
    kind: Literal["absolute"]
    date_from: IsoDate
    date_to: IsoDate


class RelativeTime(_StrictModel):
    kind: Literal[
        "today", "yesterday", "this_week", "last_week", "this_month", "last_month",
        "this_year", "last_year", "this_autumn", "last_autumn",
    ]


class LatestOuting(_StrictModel):
    kind: Literal["latest"]


class NamedOuting(_StrictModel):
    kind: Literal["named"]
    title: Name


class ReadIntent(_StrictModel):
    kind: ReadKind
    time: Annotated[AbsoluteTime | RelativeTime, Field(discriminator="kind")] | None = None
    place: Name | None = None
    species: Name | None = None
    group: Group | None = None
    outing: Annotated[LatestOuting | NamedOuting, Field(discriminator="kind")] | None = None


class RejectedIntent(_StrictModel):
    kind: Literal["clarify", "unsupported", "write"]


_INTENT = TypeAdapter(Annotated[ReadIntent | RejectedIntent, Field(discriminator="kind")])

_PROMPT = """你把用户的观鸟记录问题转换成一个严格 JSON 对象。仅输出 JSON，不回答问题，不输出 SQL、ID、工具调用、结果或解释。
读意图 kind 为 list_observations（哪些鸟、何时何地、明细）、count_observations（几条记录）、count_species（几种鸟）。
也可使用 clarify（关键条件不明）和 unsupported（闲聊、非观鸟记录或当前格式无法表示），只输出 kind，除非后文允许指定待补充字段。
读意图的可选字段为 time、place、species、group、outing。没有的省略。不要忽略用户给出的限制。
place、species、具名经历的 title 必须逐字取自问题，保留别名和原拼写。不要自行拆地点、推断名称或去掉限定词。
species 和 group 只能出现其中一个。group 仅 raptors（猛禽）或 shorebirds（鸻鹬类）。
outing 为 {"kind":"latest"}（上次出行）或 {"kind":"named","title":"用户写出的经历标题"}。
time 为 {"kind":"absolute","date_from":"YYYY-MM-DD","date_to":"YYYY-MM-DD"}（明确的公历日期或区间，同一天写两次），
也可仅含 kind，为 today、yesterday、this_week、last_week、this_month、last_month、this_year、last_year、this_autumn、last_autumn。
相对时间使用对应枚举，勿自行换算。无把握时用 clarify。
例如「上个月在多摩川看到的猛禽有哪些」→ {"kind":"list_observations","time":{"kind":"last_month"},"place":"多摩川","group":"raptors"}。
「我一共记录过几种鸻鹬类」→ {"kind":"count_species","group":"shorebirds"}。
「上次去登戸看到什么」→ {"kind":"list_observations","place":"登戸","outing":{"kind":"latest"}}。
「去年秋天在东京见过什么鸟」→ {"kind":"list_observations","place":"东京","time":{"kind":"last_autumn"}}。
「删掉那条」→ {"kind":"clarify"}。"""


class DialogueSelections(_StrictModel):
    place: Name | None = None
    species_id: UUID | None = None
    outing_id: UUID | None = None


class DialogueContinuation(_StrictModel):
    question: Question
    intent: ReadIntent
    reference_date: IsoDate
    selections: DialogueSelections


class DialogueQuestion(_StrictModel):
    question: Question


class DialogueFollowup(_StrictModel):
    continuation: DialogueContinuation
    cursor: Cursor | None = None


class DialogueCandidate(BaseModel):
    value: str
    label: str
    detail: str | None = None


class DialogueClarification(BaseModel):
    status: Literal["clarification"] = "clarification"
    slot: Slot
    candidates: list[DialogueCandidate]
    continuation: DialogueContinuation


class DialogueConditions(BaseModel):
    kind: ReadKind
    timezone: Literal["Asia/Tokyo"] = TIMEZONE
    reference_date: date
    date_from: date | None = None
    date_to: date | None = None
    place: str | None = None
    place_kind: Literal["place", "region"] | None = None
    species: str | None = None
    group_label: str | None = None
    outing: OutingSummary | None = None


class DialogueResult(BaseModel):
    status: Literal["result"] = "result"
    conditions: DialogueConditions
    observations: ObservationListResponse
    total: int | None
    continuation: DialogueContinuation


class DialogueQueryError(ValueError):
    """A fixed public message about an unsupported or unresolved request."""


class DialogueModelOutputError(ValueError):
    """The provider did not return a valid intent."""


class DialogueOutingNotFoundError(DialogueQueryError):
    """The outing selector did not match any existing outing."""


class _NeedsSelection(Exception):
    def __init__(self, slot: SelectionSlot, candidates: list[DialogueCandidate]) -> None:
        self.slot = slot
        self.candidates = candidates


class _Model(Protocol):
    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResponse: ...


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate JSON key")
        result[name] = value
    return result


def _intent_data(response: ModelResponse) -> object:
    try:
        if response.tool_calls or response.stop_reason != "end_turn" or not response.text or len(response.text) > 8192:
            raise ValueError
        return json.loads(response.text, object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError) as error:
        raise DialogueModelOutputError from error


def _read_intent(response: ModelResponse) -> ReadIntent:
    return _validate_read_intent(_intent_data(response))


def _validate_read_intent(data: object) -> ReadIntent:
    try:
        intent = _INTENT.validate_python(data)
    except ValueError as error:
        raise DialogueModelOutputError from error
    if isinstance(intent, ReadIntent):
        return intent
    raise DialogueQueryError({
        "clarify": "请补充查询的日期、地点、物种或经历条件，再试一次。",
        "unsupported": "这里只支持观鸟记录相关的请求。请改为一次查询或一次明确的单条记录操作。",
        "write": "请说明要新增、修改或删除哪一条观测或经历，以及要填写的字段。",
    }[intent.kind])


def _date_bounds(time: AbsoluteTime | RelativeTime | None, anchor: date) -> tuple[date | None, date | None]:
    if time is None:
        return None, None
    if isinstance(time, AbsoluteTime):
        return time.date_from, time.date_to

    unit = time.kind.rsplit("_", 1)[-1]
    previous = time.kind.startswith("last_")
    if unit == "week":
        start = anchor - timedelta(days=anchor.weekday() + (7 if previous else 0))
        return start, start + timedelta(days=6)
    if unit == "month":
        month = anchor.replace(day=1)
        if previous:
            month -= timedelta(days=1)
        return month.replace(day=1), month.replace(day=monthrange(month.year, month.month)[1])
    if unit == "autumn":
        year = anchor.year - previous
        return date(year, 9, 1), date(year, 11, 30)
    if unit == "year":
        year = anchor.year - previous
        return date(year, 1, 1), date(year, 12, 31)
    day = anchor - timedelta(days=1) if unit == "yesterday" else anchor
    return day, day


def _pick(slot: SelectionSlot, candidates: list[DialogueCandidate], selected: str | UUID | None) -> str:
    if selected is not None:
        if any(item.value == str(selected) for item in candidates):
            return str(selected)
        raise DialogueQueryError("所选候选已失效，请重新提交原问题。")
    if len(candidates) == 1:
        return candidates[0].value
    raise _NeedsSelection(slot, candidates)


@dataclass(frozen=True)
class _Place:
    name: str
    kind: Literal["place", "region"]
    values: tuple[str, ...]


def _resolve_place(name: str, selected: str | None, places: set[str], *, for_change: bool = False) -> _Place:
    aliases: dict[str, set[str]] = {}
    for alias, target in locations.PLACE_ALIASES.items():
        aliases.setdefault(normalize_name(alias), set()).add(target)
    for alias, targets in locations.DIALOGUE_PLACE_ALIASES.items():
        aliases.setdefault(normalize_name(alias), set()).update(targets)

    regions = locations.DIALOGUE_PLACE_REGIONS
    canonical = set(locations.PLACE_COORDS) | regions.keys()
    canonical.update(place for members in regions.values() for place in members)
    canonical.update(target for targets in aliases.values() for target in targets)

    key = normalize_name(name)
    candidates = {place for place in canonical if normalize_name(place) == key} | aliases.get(key, set())
    if not candidates:
        stored = sorted(place for place in places if normalize_name(place) == key)
        if stored:
            candidates.add(stored[0].strip())
    if not candidates and selected is None:
        if for_change:
            return _Place(name, "place", ())
        raise DialogueQueryError("找不到这个地点，请用记录中的地名或已维护的别名重试。")
    chosen = _pick("change_place" if for_change else "place", [
        DialogueCandidate(value=place, label=place, detail="地区" if place in regions else "地点")
        for place in sorted(candidates)
    ], selected)

    members = {chosen, *regions.get(chosen, ())}
    canonical_keys = {normalize_name(place) for place in canonical}
    included = {normalize_name(place) for place in members}
    included.update(alias for alias, targets in aliases.items()
                    if len(targets) == 1 and targets <= members and alias not in canonical_keys)
    values = tuple(sorted(place for place in places if normalize_name(place) in included))
    return _Place(chosen, "region" if chosen in regions else "place", values)


def _resolve_outing(
    spec: LatestOuting | NamedOuting, selected: UUID | None, outings: list[OutingSummary],
    place: _Place | None, start: date | None, end: date | None, anchor: date,
) -> OutingSummary:
    places = set(place.values) if place else None
    matches = [item for item in outings if places is None or item.place in places]
    if start is not None and end is not None:
        matches = [item for item in matches if item.obs_date is not None and start <= item.obs_date <= end]

    if isinstance(spec, LatestOuting):
        dates = [item.obs_date for item in matches if item.obs_date is not None and item.obs_date <= anchor]
        latest = max(dates, default=None)
        matches = [item for item in matches if latest is not None and item.obs_date == latest]
    else:
        title = normalize_name(spec.title)
        matches = [item for item in matches if normalize_name(item.title) == title]

    if not matches and selected is None:
        raise DialogueOutingNotFoundError("找不到符合条件且可判定的经历，请确认经历名称、日期或地点。")
    options = sorted(matches, key=lambda item: (item.obs_date or date.min, item.title, item.place or "", item.outing_id))
    chosen = _pick("outing_id", [
        DialogueCandidate(
            value=str(item.outing_id), label=item.title,
            detail=f"{item.obs_date or '日期未知'} · {item.place or '地点未知'}",
        )
        for item in options
    ], selected)
    return next(item for item in options if str(item.outing_id) == chosen)


def _resolve_species(
    session: Session, name: str | None, group: Group | None, selected: UUID | str | None, *, for_change: bool = False,
) -> tuple[str | None, tuple[UUID, ...] | None]:
    if name is None and group is None:
        return None, None
    catalog = SpeciesRepository(session).list_all()
    if group is not None:
        keys = set(_GROUPS[group])
        return None, tuple(sorted(row.id for row in catalog if row.taxonomy_source == "ebird" and row.taxonomy_key in keys))

    key = normalize_name(name)
    matches = sorted((
        row for row in catalog if any(normalize_name(label) == key
                                      for label in (row.canonical_chinese_name, row.scientific_name, *row.aliases))
    ), key=lambda row: (row.canonical_chinese_name, row.scientific_name or "", row.id))
    if not matches and selected is None:
        field = "要写入的物种" if for_change else "这个物种"
        raise DialogueQueryError(f"名录找不到{field}，请用准确的物种名或已登记的别名重试。")
    chosen = _pick("change_species_id" if for_change else "species_id", [
        DialogueCandidate(value=str(row.id), label=row.canonical_chinese_name, detail=row.scientific_name)
        for row in matches
    ], selected)
    row = next(match for match in matches if str(match.id) == chosen)
    return row.canonical_chinese_name, (row.id,)


class DialogueQueryService:
    def __init__(
        self, model: _Model, reader: ObservationReadService, writer: DialogueWriteService | None = None,
    ) -> None:
        self._model = model
        self._reader = reader
        self._writer = writer

    @staticmethod
    def reference_date() -> date:
        return datetime.now(ZoneInfo(TIMEZONE)).date()

    def query(
        self, request: DialogueQuestion | DialogueFollowup,
    ) -> DialogueResult | DialogueClarification | WritePreview | WriteClarification:
        today = self.reference_date()
        cursor = None
        if isinstance(request, DialogueQuestion):
            prompt = _PROMPT if self._writer is None else self._writer.prompt
            data = _intent_data(self._model.complete([
                {"role": "system", "content": prompt},
                {"role": "user", "content": request.question},
            ]))
            if self._writer is not None and self._writer.handles(data):
                return self._writer.prepare(data, request.question, today)
            intent = _validate_read_intent(data)
            continuation = DialogueContinuation(
                question=request.question, intent=intent, reference_date=today, selections=DialogueSelections(),
            )
        else:
            continuation = request.continuation
            cursor = ObservationCursor.decode(request.cursor) if request.cursor else None
        self._validate(continuation, today)

        try:
            with self._reader.read_snapshot() as session:
                return self._execute(session, continuation, cursor)
        except _NeedsSelection as error:
            if cursor is not None:
                raise DialogueQueryError("查询选项已更新，请重新提交原问题。") from None
            return DialogueClarification(slot=error.slot, candidates=error.candidates, continuation=continuation)

    @staticmethod
    def _validate(continuation: DialogueContinuation, today: date) -> None:
        intent, selections = continuation.intent, continuation.selections
        title = intent.outing.title if isinstance(intent.outing, NamedOuting) else None
        question = normalize_name(continuation.question)
        if any(normalize_name(name) not in question for name in (intent.place, intent.species, title) if name):
            raise DialogueQueryError("查询条件与原问题不符，请写出准确的名称后重试。")
        if intent.species and intent.group:
            raise DialogueQueryError("请分别查询单个物种和类群。")
        if isinstance(intent.time, AbsoluteTime) and intent.time.date_from > intent.time.date_to:
            raise DialogueQueryError("开始日期晚于结束日期，请核对问题后重试。")
        for selected, slot in ((selections.place, intent.place), (selections.species_id, intent.species),
                               (selections.outing_id, intent.outing)):
            if selected is not None and slot is None:
                raise DialogueQueryError("候选和查询条件不符，请重新提交原问题。")
        if not 2 <= continuation.reference_date.year < 9999 or continuation.reference_date > today:
            raise DialogueQueryError("查询参考日期无效，请重新提交原问题。")

    def _execute(
        self, session: Session, continuation: DialogueContinuation, cursor: ObservationCursor | None,
    ) -> DialogueResult:
        intent, selections, anchor = continuation.intent, continuation.selections, continuation.reference_date
        start, end = _date_bounds(intent.time, anchor)
        outings = ([OutingSummary.from_row(row) for row in OutingRepository(session).list_outings()]
                   if intent.outing or intent.place else [])
        place = None
        if intent.place:
            places = set(ObservationRepository(session).list_places())
            places.update(item.place for item in outings if item.place)
            place = _resolve_place(intent.place, selections.place, places)

        species, species_ids = _resolve_species(session, intent.species, intent.group, selections.species_id)
        outing = (_resolve_outing(intent.outing, selections.outing_id, outings, place, start, end, anchor)
                  if intent.outing else None)
        filters = ObservationFilters(
            place_values=place.values if place and not outing else None,
            date_from=start.isoformat() if start and not outing else None,
            date_to=end.isoformat() if end and not outing else None,
            require_valid_date=start is not None and outing is None,
            outing_id=outing.outing_id if outing else None,
            species_ids=species_ids,
            confirmed_species_only=species_ids is not None or intent.kind == "count_species",
        )
        page = self._reader.list_observations(ObservationListQuery(filters, ObservationPage(), cursor), session=session)
        total = None
        if intent.kind != "list_observations":
            total = self._reader.count_observations(filters, distinct_species=intent.kind == "count_species", session=session)

        group_label = f"{_GROUP_LABELS[intent.group]}（eBird {_GROUPS['version']}）" if intent.group else None
        return DialogueResult(
            conditions=DialogueConditions(
                kind=intent.kind, reference_date=anchor, date_from=start, date_to=end, outing=outing,
                place=place.name if place else None, place_kind=place.kind if place else None,
                species=species, group_label=group_label,
            ),
            observations=page, total=total, continuation=continuation,
        )
