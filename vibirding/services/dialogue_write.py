"""Prepare one model-proposed change and execute only its frozen preview."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from time import monotonic
from typing import Annotated, Literal, get_args
from uuid import UUID, uuid4

from pydantic import AfterValidator, Field, StrictBool, StringConstraints, TypeAdapter, ValidationError, field_validator, model_validator
from pydantic_core import to_jsonable_python
from sqlalchemy.orm import Session

from ..db.models import DialogueWriteAuditRow, ObservationRow
from ..db.repository import ObservationRepository, OutingRepository, PhotoRepository, SpeciesRepository
from ..db.session import SessionFactory
from ..schemas import ConfirmedBatch, DraftObservation, ObservationUpdateRequest
from .batch import BatchWriteService
from .dialogue_query import (
    AbsoluteTime,
    DialogueCandidate,
    DialogueModelOutputError,
    DialogueOutingNotFoundError,
    DialogueQueryError,
    IsoDate,
    LatestOuting,
    Name,
    NamedOuting,
    RelativeTime,
    SelectionSlot,
    _date_bounds,
    _NeedsSelection,
    _pick,
    _plain_text,
    _PROMPT,
    _resolve_outing,
    _resolve_place,
    _resolve_species,
    _StrictModel,
)
from .observation_query import ObservationFilters
from .observations import (
    ObservationDeleteService,
    ObservationEditService,
    ObservationNotFoundError,
    ObservationReadService,
    ObservationSpeciesNotFoundError,
    ObservationVersionConflictError,
)
from .outings import OutingConflictError, OutingCreateRequest, OutingNotFoundError, OutingSummary, OutingWriteService
from .taxonomy import normalize_name

WriteKind = Literal[
    "create_observation", "update_observation", "delete_observation", "create_outing", "update_outing", "delete_outing",
]
_WRITE_KINDS = get_args(WriteKind)
_FIELDS = {
    "kind": "操作类型", "target": "目标条件", "changes": "拟修改内容", "species": "物种",
    "place": "地点", "time": "目标日期", "outing": "经历", "title": "经历标题",
    "date_from": "开始日期", "date_to": "结束日期", "obs_date": "日期", "time_of_day": "时段",
    "count": "数量", "behavior": "行为", "raw_note": "原注记",
}
FieldName = Literal[
    "target", "species", "place", "time", "outing", "title", "obs_date", "time_of_day", "count", "behavior", "raw_note",
]
Time = Annotated[AbsoluteTime | RelativeTime, Field(discriminator="kind")]
Outing = Annotated[LatestOuting | NamedOuting, Field(discriminator="kind")]
WriteDate = IsoDate | Literal["today", "yesterday"]
Title = Annotated[Name, StringConstraints(max_length=120)]
TimeOfDay = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=40), AfterValidator(_plain_text),
]
Note = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500), AfterValidator(_plain_text),
]
Count = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]


class ObservationTarget(_StrictModel):
    time: Time | None = None
    place: Name | None = None
    species: Name | None = None
    outing: Outing | None = None

    @model_validator(mode="after")
    def require_selector(self):
        if not (self.time or self.place or self.species or self.outing):
            raise ValueError("Target needs at least one selector")
        return self


class OutingTarget(_StrictModel):
    outing: Outing
    time: Time | None = None
    place: Name | None = None


class ObservationChanges(_StrictModel):
    species: Name | None = None
    place: Name | None = None
    obs_date: WriteDate | None = None
    time_of_day: TimeOfDay | None = None
    count: Count | None = None
    behavior: Note | None = None
    raw_note: Note | None = None

    @field_validator("species", "raw_note")
    @classmethod
    def require_text_if_present(cls, value):
        if value is None:
            raise ValueError("Field cannot be cleared")
        return value

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one changed field is required")
        return self


class ObservationCreation(ObservationChanges):
    species: Name


class OutingChanges(_StrictModel):
    title: Title | None = None
    place: Name | None = None
    obs_date: WriteDate | None = None

    @field_validator("title")
    @classmethod
    def require_title_if_present(cls, value):
        if value is None:
            raise ValueError("Title cannot be cleared")
        return value

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one changed field is required")
        return self


class OutingCreation(OutingChanges):
    title: Title


class CreateObservation(_StrictModel):
    kind: Literal["create_observation"]
    changes: ObservationCreation


class UpdateObservation(_StrictModel):
    kind: Literal["update_observation"]
    target: ObservationTarget
    changes: ObservationChanges


class DeleteObservation(_StrictModel):
    kind: Literal["delete_observation"]
    target: ObservationTarget


class CreateOuting(_StrictModel):
    kind: Literal["create_outing"]
    changes: OutingCreation


class UpdateOuting(_StrictModel):
    kind: Literal["update_outing"]
    target: OutingTarget
    changes: OutingChanges


class DeleteOuting(_StrictModel):
    kind: Literal["delete_outing"]
    target: OutingTarget


class ClarifyWrite(_StrictModel):
    kind: Literal["clarify"]
    fields: Annotated[list[FieldName], Field(min_length=1, max_length=len(get_args(FieldName)))]


WriteIntent = CreateObservation | UpdateObservation | DeleteObservation | CreateOuting | UpdateOuting | DeleteOuting
_WRITE_INTENT = TypeAdapter(Annotated[WriteIntent | ClarifyWrite, Field(discriminator="kind")])

_WRITE_PROMPT = _PROMPT + """
写意图每次只允许以下一个 kind 和一个目标。涉及批量、混合操作、挂图、改派或其他未列能力时，输出 {"kind":"unsupported"}。
create_observation 用 changes，必填 species。可选 place、obs_date、time_of_day、count、behavior、raw_note。
update_observation 用 target 和 changes，后者至少一个字段，字段同新增。
delete_observation 仅用 target。观测 target 从读意图中选择至少一个 species、place、time、outing，沿用其结构。
create_outing 用 changes，必填 title，可选 place、obs_date。
update_outing 用 target 和 changes，后者至少一个字段，字段同新增。
delete_outing 仅用 target。经历 target 必填 outing，可选 place、time，沿用读意图结构。
要写入的 obs_date 是明确 ISO 日期，或 today、yesterday。count 是整数。
只有当用户明确要求清空时，place、obs_date、time_of_day、count、behavior 才用 null。
物种、地名、标题、时段、行为和注记都逐字摘自问题。省略未要求的字段，禁止猜测。
目标或任何所需字段无法表达时，整条给出 {"kind":"clarify","fields":[...]}，列出无法解析的字段，
只用 target、species、place、time、outing、title、obs_date、time_of_day、count、behavior、raw_note。
例如「把刚才的家燕改成4只」→ {"kind":"update_observation","target":{"species":"家燕"},"changes":{"count":4}}。
「新增昨天在多摩川看到的2只家燕」→ {"kind":"create_observation","changes":{"species":"家燕","place":"多摩川","obs_date":"yesterday","count":2}}。
"""


class DialogueWriteError(DialogueQueryError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class DialogueWriteModelError(DialogueModelOutputError):
    """Only allowlisted field labels may reach the public error response."""

    def __init__(self, error: ValidationError) -> None:
        fields = []
        for issue in error.errors(include_url=False, include_context=False, include_input=False):
            label = next((_FIELDS[name] for name in reversed(issue["loc"]) if name in _FIELDS), "写入意图")
            if label not in fields:
                fields.append(label)
        self.field_hint = f"请核对{'、'.join(fields)}。"


def _validate_intent(data: object, question: str) -> WriteIntent:
    try:
        intent = _WRITE_INTENT.validate_python(data)
    except ValidationError as error:
        raise DialogueWriteModelError(error) from error
    if isinstance(intent, ClarifyWrite):
        fields = "、".join(_FIELDS[field] for field in dict.fromkeys(intent.fields))
        raise DialogueWriteError(f"无法确定以下字段：{fields}。请补充后重新提交。")

    source = normalize_name(question)
    names = {}
    if isinstance(intent, (UpdateObservation, DeleteObservation, UpdateOuting, DeleteOuting)):
        target = intent.target
        names["目标地点"] = target.place
        if isinstance(target, ObservationTarget):
            names["目标物种"] = target.species
        if isinstance(target.outing, NamedOuting):
            names["目标经历标题"] = target.outing.title
        if isinstance(target.time, AbsoluteTime) and target.time.date_from > target.time.date_to:
            raise DialogueWriteError("目标开始日期晚于结束日期，请核对问题。")
    if isinstance(intent, (CreateObservation, UpdateObservation, CreateOuting, UpdateOuting)):
        names.update({
            f"要写入的{_FIELDS[name]}": value
            for name, value in intent.changes.model_dump(exclude_unset=True).items()
            if value is not None and name not in {"count", "obs_date"}
        })
    ungrounded = [field for field, name in names.items() if name and normalize_name(name) not in source]
    if ungrounded:
        raise DialogueWriteError(f"以下字段与原问题不符：{'、'.join(ungrounded)}。请写出准确内容后重试。")
    return intent


class WriteSelection(_StrictModel):
    selection_token: UUID
    value: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=200), AfterValidator(_plain_text)]


class WriteClarification(_StrictModel):
    status: Literal["write_clarification"] = "write_clarification"
    slot: SelectionSlot
    candidates: list[DialogueCandidate]
    selection_token: UUID


class WritePreview(_StrictModel):
    status: Literal["preview"] = "preview"
    preview_token: UUID
    kind: WriteKind
    target_id: UUID | None
    before: dict[str, str | int | None]
    after: dict[str, str | int | None]
    summary: dict[str, str | int | None]


class WriteToken(_StrictModel):
    preview_token: UUID


class WriteConfirmation(WriteToken):
    confirmed: StrictBool

    @model_validator(mode="after")
    def require_confirmation(self):
        if self.confirmed is not True:
            raise ValueError("Confirmation must be explicitly true")
        return self


class WriteConfirmed(_StrictModel):
    status: Literal["confirmed"] = "confirmed"
    kind: WriteKind
    target_id: UUID
    executed_at: datetime


class WriteCancelled(_StrictModel):
    status: Literal["cancelled"] = "cancelled"


@dataclass(frozen=True)
class _Draft:
    question: str
    intent: WriteIntent
    anchor: date
    decisions: dict[SelectionSlot, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Selection:
    draft: _Draft
    slot: SelectionSlot
    candidates: frozenset[str]


@dataclass(frozen=True)
class _Proposal:
    preview: WritePreview
    question: str
    values: dict
    outing: OutingSummary | None = None
    membership: dict[UUID, UUID] | None = None


def _delta(row, changes: dict) -> tuple[dict, dict]:
    before, after = {}, {}
    for key, value in changes.items():
        old = getattr(row, key)
        if old != value:
            name = "species_label" if key == "species" else key
            before[name] = to_jsonable_python(old)
            after[name] = to_jsonable_python(value)
    return before, after


def _observation_summary(session: Session, row: ObservationRow) -> dict:
    return {
        "species_label": row.species, "place": row.place, "obs_date": row.obs_date, "count": row.count,
        "time_of_day": row.time_of_day, "raw_note": row.raw_note, "behavior": row.behavior,
        "timestamp": to_jsonable_python(row.timestamp),
        "photo_count": len(PhotoRepository(session).list_for_observations([row.id])),
    }


class DialogueWriteService:
    """Keep pre-confirmation state in memory and commit only through write services."""

    prompt = _WRITE_PROMPT
    _ttl = 15 * 60
    _capacity = 256

    def __init__(
        self, session_factory: SessionFactory, reader: ObservationReadService, batch: BatchWriteService,
        outings: OutingWriteService, observations: ObservationDeleteService,
    ) -> None:
        self._session_factory = session_factory
        self._reader = reader
        self._batch = batch
        self._outings = outings
        self._observations = observations
        self._pending: OrderedDict[UUID, tuple[float, _Selection | _Proposal]] = OrderedDict()
        self._lock = Lock()

    @staticmethod
    def handles(data: object) -> bool:
        return isinstance(data, dict) and (
            data.get("kind") in _WRITE_KINDS or (data.get("kind") == "clarify" and "fields" in data)
        )

    def prepare(self, data: object, question: str, anchor: date) -> WritePreview | WriteClarification:
        return self._resolve(_Draft(question, _validate_intent(data, question), anchor))

    def select(self, request: WriteSelection) -> WritePreview | WriteClarification:
        with self._lock:
            selection = self._get_pending(request.selection_token)
        if not isinstance(selection, _Selection):
            raise DialogueWriteError("候选已失效，请重新提交原问题。", 409)
        if request.value not in selection.candidates:
            raise DialogueWriteError("请选择页面中展示的候选。")
        draft = selection.draft
        return self._resolve(_Draft(
            draft.question, draft.intent, draft.anchor, {**draft.decisions, selection.slot: request.value},
        ))

    def cancel(self, token: UUID) -> WriteCancelled:
        with self._lock:
            with self._session_factory() as session:
                if session.get(DialogueWriteAuditRow, token) is not None:
                    raise DialogueWriteError("此操作已确认并写入，无法取消。", 409)
            if not isinstance(self._get_pending(token), _Proposal):
                raise DialogueWriteError("预览已结束，请重新提交原问题。", 409)
            self._pending.pop(token)
        return WriteCancelled()

    def confirm(self, request: WriteConfirmation) -> WriteConfirmed:
        # Serialize transitions of the in-memory state, including cancel and replay.
        token = request.preview_token
        with self._lock:
            try:
                return self._confirm_locked(token)
            except (ObservationNotFoundError, OutingNotFoundError):
                self._pending.pop(token, None)
                raise DialogueWriteError("找不到这条记录或经历，请重新定位目标。", 404) from None
            except (ObservationVersionConflictError, ObservationSpeciesNotFoundError, OutingConflictError):
                self._pending.pop(token, None)
                raise DialogueWriteError("数据已变化，请重新提交原问题并核对新预览。", 409) from None

    def _confirm_locked(self, token: UUID) -> WriteConfirmed:
        with self._session_factory.begin() as session:
            existing = session.get(DialogueWriteAuditRow, token)
            if existing is not None:
                return WriteConfirmed(
                    kind=existing.intent, target_id=existing.target_id, executed_at=existing.executed_at.astimezone(timezone.utc),
                )
            proposal = self._get_pending(token)
            if not isinstance(proposal, _Proposal):
                raise DialogueWriteError("预览已失效、取消或过期，请重新提交原问题。", 409)
            target_id = self._execute(session, proposal)
            preview = proposal.preview
            result = WriteConfirmed(kind=preview.kind, target_id=target_id, executed_at=datetime.now(timezone.utc))
            session.add(DialogueWriteAuditRow(
                id=token, intent=result.kind, target_id=result.target_id, executed_at=result.executed_at,
                summary=preview.model_dump(include={"before", "after", "summary"}),
            ))
        self._pending.pop(token)
        return result

    def _get_pending(self, token: UUID) -> _Selection | _Proposal | None:
        cutoff = monotonic() - self._ttl
        while self._pending and next(iter(self._pending.values()))[0] <= cutoff:
            self._pending.popitem(last=False)
        entry = self._pending.get(token)
        return entry[1] if entry else None

    def _resolve(self, draft: _Draft) -> WritePreview | WriteClarification:
        token = uuid4()
        try:
            with self._reader.read_snapshot() as session:
                proposal = self._build_preview(session, draft, token)
            state, response = proposal, proposal.preview
        except _NeedsSelection as error:
            state = _Selection(draft, error.slot, frozenset(item.value for item in error.candidates))
            response = WriteClarification(slot=error.slot, candidates=error.candidates, selection_token=token)
        except DialogueOutingNotFoundError as error:
            raise DialogueWriteError(str(error), 404) from None
        with self._lock:
            self._pending[token] = (monotonic(), state)
            if len(self._pending) > self._capacity:
                self._pending.popitem(last=False)
        return response

    def _build_preview(self, session: Session, draft: _Draft, token: UUID) -> _Proposal:
        intent, selections = draft.intent, draft.decisions
        repo = OutingRepository(session)
        outings = [OutingSummary.from_row(row) for row in repo.list_outings()]
        places = set(ObservationRepository(session).list_places())
        places.update(item.place for item in outings if item.place)

        observation, outing = None, None
        if isinstance(intent, (UpdateObservation, DeleteObservation, UpdateOuting, DeleteOuting)):
            target = intent.target
            start, end = _date_bounds(target.time, draft.anchor)
            place = _resolve_place(target.place, selections.get("place"), places) if target.place else None
            if target.outing:
                selected = selections.get("outing_id")
                outing = _resolve_outing(target.outing, UUID(selected) if selected else None, outings, place, start, end, draft.anchor)
            if isinstance(target, ObservationTarget):
                _, species = _resolve_species(session, target.species, None, selections.get("species_id"))
                observation = self._select_observation(session, selections, ObservationFilters(
                    place_values=place.values if place and not outing else None,
                    date_from=start.isoformat() if start and not outing else None,
                    date_to=end.isoformat() if end and not outing else None,
                    require_valid_date=start is not None and outing is None,
                    species_ids=species, outing_id=outing.outing_id if outing else None,
                ))
                outing = None

        before, after, summary, values = {}, {}, {}, {}
        target_id, membership = None, None
        if observation is not None:
            target_id = observation.id
            summary = _observation_summary(session, observation)
            values = {"version": observation.version}
        if outing is not None:
            target_id = outing.outing_id
            summary = outing.model_dump(mode="json", exclude={"outing_id"})
        if isinstance(intent, DeleteOuting):
            membership = repo.membership(target_id)
            summary.update(memo_count=len(set(membership.values())), batch_count=len(membership))
        if isinstance(intent, (CreateObservation, UpdateObservation, CreateOuting, UpdateOuting)):
            values.update(self._resolve_changes(session, draft, places))
            if isinstance(intent, CreateObservation):
                values.setdefault("raw_note", draft.question)
                values["source"] = "text"
                after = DraftObservation(client_draft_id=str(token), **values).model_dump(
                    mode="json", include={
                        "species_label", "species_id", "place", "obs_date", "time_of_day", "count", "behavior", "raw_note", "source",
                    },
                )
            elif isinstance(intent, UpdateObservation):
                request = ObservationUpdateRequest(**values)
                row, storage_changes = ObservationEditService.plan_update(session, target_id, request)
                before, after = _delta(row, storage_changes)
            elif isinstance(intent, CreateOuting):
                after = OutingCreateRequest(outing_id=token, **values).model_dump(mode="json", exclude={"outing_id"})
            else:
                before, after = _delta(outing, values)
            if not after:
                raise DialogueWriteError("这些字段已经是所请求的值，没有需要修改的内容。")

        preview = WritePreview(
            preview_token=token, kind=intent.kind, target_id=target_id, before=before, after=after, summary=summary,
        )
        return _Proposal(preview, draft.question, values, outing, membership)

    @staticmethod
    def _select_observation(session: Session, selections: dict, filters: ObservationFilters) -> ObservationRow:
        rows = ObservationRepository(session).list_recent(filters, limit=21)
        if not rows:
            raise DialogueWriteError("找不到符合条件的观测，请核对物种、地点、日期或经历。", 404)
        if len(rows) > 20:
            raise DialogueWriteError("符合条件的观测超过 20 条，请补充日期、地点或物种以缩小范围。")
        selected = _pick("observation_id", [
            DialogueCandidate(
                value=str(row.id), label=row.species or "未标注物种",
                detail=f"{row.obs_date or '日期未知'} · {row.place or '地点未知'} · "
                       f"{row.count if row.count is not None else '数量未知'} · {row.raw_note[:80]} · {row.id}",
            )
            for row in rows
        ], selections.get("observation_id"))
        return next(row for row in rows if str(row.id) == selected)

    @staticmethod
    def _resolve_changes(session: Session, draft: _Draft, places: set[str]) -> dict:
        values = draft.intent.changes.model_dump(exclude_unset=True)
        if values.get("place"):
            values["place"] = _resolve_place(
                values["place"], draft.decisions.get("change_place"), places, for_change=True,
            ).name
            if len(values["place"]) > 200:
                raise DialogueWriteError("要写入的地点超过 200 字符，请使用更短的地名。")
        if "species" in values:
            label, ids = _resolve_species(
                session, values.pop("species"), None, draft.decisions.get("change_species_id"), for_change=True,
            )
            values.update(species_label=label, species_id=ids[0])
        day = values.get("obs_date")
        if day in ("today", "yesterday"):
            values["obs_date"] = draft.anchor - timedelta(days=int(day == "yesterday"))
        if isinstance(draft.intent, CreateObservation) and values.get("obs_date") is not None:
            values["obs_date"] = values["obs_date"].isoformat()
        return values

    def _execute(self, session: Session, proposal: _Proposal) -> UUID:
        preview, values = proposal.preview, proposal.values
        target = preview.target_id
        if preview.kind == "create_observation":
            catalog = SpeciesRepository(session).get_by_id(values["species_id"], lock=True)
            if catalog is None or catalog.canonical_chinese_name != values["species_label"]:
                raise ObservationSpeciesNotFoundError
            result = self._batch.confirm(ConfirmedBatch(
                raw_text=proposal.question, observations=[DraftObservation(client_draft_id=str(preview.preview_token), **values)],
                confirmed=True,
            ), session=session)
            if len(result.created) != 1 or result.failed:
                raise DialogueWriteError("观测新增失败，请核对预览内容后重试。")
            return result.created[0].observation_id
        if preview.kind == "create_outing":
            return self._outings.create_outing(
                OutingCreateRequest(outing_id=preview.preview_token, **values), session=session,
            ).outing_id
        if preview.kind == "update_observation":
            row, changes = ObservationEditService.plan_update(session, target, ObservationUpdateRequest(**values), lock=True)
            if _delta(row, changes) != (preview.before, preview.after):
                raise ObservationVersionConflictError
            ObservationEditService.apply_update(session, row, changes)
        elif preview.kind == "delete_observation":
            row = ObservationRepository(session).get_for_update(target)
            if row is None:
                raise ObservationNotFoundError
            if row.version != values["version"] or _observation_summary(session, row) != preview.summary:
                raise ObservationVersionConflictError
            self._observations.delete_observation(target, session=session)
        elif preview.kind == "update_outing":
            self._outings.update_outing(session, proposal.outing, values)
        else:
            self._outings.delete_outing(session, proposal.outing, proposal.membership)
        return target
