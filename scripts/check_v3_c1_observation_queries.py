#!/usr/bin/env python3
"""Compare B3, C1 and C2 list responses and offline CLI output on the same fixtures."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

SPECIES_IDS = (UUID(int=1001), UUID(int=1002))
FIXTURES = {
    "A": ("河湾北岸", "2026-09-01", "同名鸟", SPECIES_IDS[0], 30),
    "B": ("河湾南岸", "2026-09-30", "同名鸟", SPECIES_IDS[1], 2),
    "C": ("河湾北岸", "2026-09-15", "旧标签鸟", None, 2),
    "D": ("河湾北岸", None, "无日期鸟", None, 1),
    "E": ("外河湾", "2026-09-1坏", "坏日期鸟", None, 1),
    "F": ("河湾北岸", "unk", "坏日期鸟", None, 1),
    "G": ("湖岸", "2026-09-08", "同名鸟别称", SPECIES_IDS[0], 1),
    "H": ("100%_池", "", None, None, 1),
    **{f"N{i:03}": ("批量区", "2026-08-01", "BULK", None, 1) for i in range(1, 103)},
}
IDS = {key: UUID(int=i) for i, key in enumerate(FIXTURES, 1)}
NEWEST = list(reversed(FIXTURES))
RIVER_BAY = {"place": "河湾"}
DATES = {"date_from": "2026-09-01", "date_to": "2026-09-30"}
BAD_REQUEST = "查询条件无效，请检查日期范围后重试。"
BAD_FORMAT = "请求格式不正确，请检查输入后重试。"
SPECIES_ID_CASE = "规范物种 ID 参数"
CONTINUED_CASES = {"默认 limit", "空白条件等同默认", "limit 下限", "limit 上限", "offset 0", "offset 2"}

WEB_CASES = (
    ("地点子串及序号倒序", RIVER_BAY, "FEDCBA"),
    ("地点与标签去空白", {"place": " 河湾 ", "species": " 同名鸟 "}, "BA"),
    ("字面量通配符", {"place": "%_"}, "H"),
    ("日期区间两端包含", DATES, "GECBA"),
    ("地点与日期交集", {**RIVER_BAY, **DATES}, "ECBA"),
    ("物种展示名", {"species": "同名鸟"}, "GBA"),
    (SPECIES_ID_CASE, {"species": "同名鸟", "species_id": str(SPECIES_IDS[0])}, "GBA"),
    ("自由标签", {"species": "旧标签"}, "C"),
    ("缺日期无界限", {"species": "无日期鸟"}, "D"),
    ("缺日期有界限", {"species": "无日期鸟", "date_from": DATES["date_from"]}, ""),
    ("坏日期无界限", {"species": "坏日期鸟"}, "FE"),
    ("坏日期有下界", {"species": "坏日期鸟", "date_from": DATES["date_from"]}, "FE"),
    ("坏日期有上下界", {"species": "坏日期鸟", **DATES}, "E"),
    ("空日期有上界", {"place": "%_", "date_to": DATES["date_to"]}, "H"),
    ("空结果", {"place": "未录入地点"}, ""),
    ("默认 limit", {}, NEWEST[:20]),
    ("空白条件等同默认", {"place": " ", "species": " "}, NEWEST[:20]),
    ("limit 下限", {"limit": 1}, NEWEST[:1]),
    ("limit 上限", {"limit": 100}, NEWEST[:100]),
    ("offset 0", {"limit": 2, "offset": 0}, NEWEST[:2]),
    ("offset 2", {"limit": 2, "offset": 2}, NEWEST[:2]),
)
ERROR_CASES = (
    ("limit 0", {"limit": 0}, 422, BAD_FORMAT),
    ("limit 101", {"limit": 101}, 422, BAD_FORMAT),
    ("非法参数日期", {"date_from": "2026-02-30"}, 422, BAD_FORMAT),
    ("反向日期区间", {"date_from": DATES["date_to"], "date_to": DATES["date_from"]}, 400, BAD_REQUEST),
)
CLI_CASES = (
    ("地点子串及插入顺序", RIVER_BAY, "ABCDEF"),
    ("地点原样比较", {"place": " 河湾 "}, ""),
    ("字面量通配符", {"place": "%_"}, "H"),
    ("日期区间两端包含", {"date_range": "2026-09-01..2026-09-30"}, "ABCEG"),
    ("自由标签", {"species": "旧标签"}, "C"),
    ("无分隔符忽略日期条件", {**RIVER_BAY, "date_range": "2026-09-01"}, "ABCDEF"),
    ("两端为空仍排除 NULL", {**RIVER_BAY, "date_range": "  ..  "}, "ABCEF"),
    ("保留空日期文本", {"place": "%_", "date_range": ".."}, "H"),
    ("宽松单边下界", {**RIVER_BAY, "date_range": " 2026-09-1 .. "}, "BCEF"),
    ("宽松单边上界", {**RIVER_BAY, "date_range": " .. 2026-09-15 "}, "AC"),
    ("空标签匹配所有非 NULL 标签", {"place": "%_", "species": ""}, ""),
    ("反向日期范围得到空结果", {**RIVER_BAY, "date_range": "2026-09-30..2026-09-01"}, ""),
)


def capture_cli(factory, trace_dir: Path) -> dict:
    from vibirding import cli
    from vibirding.llm.mock import MockClient
    from vibirding.schemas import ModelResponse, ToolCall

    class EchoReadLog(MockClient):
        def complete(self, messages, tools=None):
            if messages[-1]["role"] == "tool":
                return ModelResponse(text=messages[-1]["content"], stop_reason="end_turn")
            return super().complete(messages, tools)

    cli_trace = cli.TraceWriter

    def make_trace(*, run_id, to_console):
        return cli_trace(run_id="fixture", traces_dir=trace_dir, to_console=to_console)

    results = {}
    with patch.object(cli, "Log", return_value=cli.Log(factory)), patch.object(cli, "TraceWriter", make_trace):
        for label, filters, keys in CLI_CASES:
            stub = EchoReadLog([ModelResponse(
                tool_calls=[ToolCall(id="read", name="read_log", input=filters)],
                stop_reason="tool_use",
            )])
            terminal = StringIO()
            with patch.object(cli, "DeepSeekClient", return_value=stub), redirect_stdout(terminal):
                status = cli.main([label])
            lines = []
            for key in keys:
                place, date, species, _, _ = FIXTURES[key]
                lines.append(f"{date or '?'} {place or '?'} {species or '?'} ×1")
            expected = "历史观测：\n" + "\n".join(lines) if lines else "（无匹配的历史观测记录）"
            output = terminal.getvalue().replace(str(trace_dir), "<fixture>")
            assert status == 0 and f"结果：\n{expected}\n\n（本次未写入" in output, (label, output)
            results[label] = {"exit": status, "stdout": output, "ids": list(keys)}
    return results


def capture(c2: bool) -> dict:
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from scripts.db_test_support import temporary_schema
    from vibirding.api.app import create_app
    from vibirding.db.models import ObservationRow, SpeciesRow

    with temporary_schema("c1_compare") as factory, TemporaryDirectory(prefix="c1-queries-") as scratch:
        with factory.begin() as session:
            session.add_all(SpeciesRow(
                id=value, canonical_chinese_name=f"规范名{number}",
                taxonomy_source="fixture", taxonomy_key=str(number),
            ) for number, value in enumerate(SPECIES_IDS, 1))
            session.flush()
            for key, (place, date, species, species_id, day) in FIXTURES.items():
                session.add(ObservationRow(
                    id=IDS[key], sequence_no=IDS[key].int,
                    timestamp=datetime(2026, 9, day, tzinfo=timezone.utc),
                    place=place, obs_date=date, species=species, species_id=species_id,
                    count=1, raw_note=key, source="fixture",
                ))

        web = {}
        app = create_app(session_factory=factory, media_dir=Path(scratch) / "media")
        with TestClient(app) as client:
            for label, params, keys in WEB_CASES:
                response = client.get("/api/observations", params=params)
                body = response.json()
                expected_fields = {"items", "next_cursor", "has_more"} if c2 else {"items"}
                assert response.status_code == 200 and set(body) == expected_fields, (label, body)
                if c2:
                    has_more = label in CONTINUED_CASES
                    assert body["has_more"] is has_more, (label, body)
                    if has_more:
                        assert isinstance(body["next_cursor"], str) and body["next_cursor"], (label, body)
                    else:
                        assert body["next_cursor"] is None, (label, body)
                    if label == SPECIES_ID_CASE:
                        keys = "GA"
                actual_ids = [item["observation_id"] for item in body["items"]]
                assert actual_ids == [str(IDS[key]) for key in keys], (label, actual_ids)
                web[label] = {"status": response.status_code, "body": body, "ids": list(keys)}
            for label, params, status, message in ERROR_CASES:
                response = client.get("/api/observations", params=params)
                body = response.json()
                assert (response.status_code, body) == (
                    status, {"category": "web", "status": "rejected", "detail": message},
                ), (label, response.status_code, body)
                web[label] = {"status": response.status_code, "body": body}

        cli = capture_cli(factory, Path(scratch) / "traces")
        with factory() as session:
            assert session.scalar(select(func.count()).select_from(ObservationRow)) == len(FIXTURES)
    return {"Web": web, "CLI": cli}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="Snapshot captured from the baseline source")
    parser.add_argument("--c2", action="store_true", help="Check C2 against a C1 snapshot")
    args = parser.parse_args()
    if args.c2 and not args.compare:
        parser.error("--c2 requires a C1 --compare snapshot")
    sys.path.insert(0, str(args.source.resolve()))

    current = capture(args.c2)
    args.output.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    baseline = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else current
    for surface, cases in current.items():
        reference = baseline[surface]
        assert reference.keys() == cases.keys(), (surface, reference.keys(), cases.keys())
        for label, case in cases.items():
            expected = reference[label]
            comparable = case
            if args.c2 and surface == "Web" and case["status"] == 200:
                comparable = {**case, "body": {"items": case["body"]["items"]}}
                if label == SPECIES_ID_CASE:
                    expected = {
                        **expected,
                        "ids": ["G", "A"],
                        "body": {"items": [
                            item for item in expected["body"]["items"]
                            if item["species_id"] == str(SPECIES_IDS[0])
                        ]},
                    }
            assert comparable == expected, (surface, label, expected, comparable)
            keys = case.get("ids", [])
            status = case.get("status", case.get("exit"))
            print(f"[PASS] {surface} {label} | status={status} | count={len(keys)} | {' '.join(keys)}")
        print(f"{surface}: {len(cases)}/{len(cases)}")


if __name__ == "__main__":
    main()
