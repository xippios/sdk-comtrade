"""``get_trade_matrix`` and its wrapper offline, on the recordings of ``data/v1/getTradeMatrix``.

Two answers of the operation are recorded (https://github.com/xippios/sdk-comtrade/issues/43),
both for Switzerland's 2023 exports to the World: the total and the ten one-digit codes in
``TM``, and the total in ``HS``, which its document does not list and which the task refuses
before the call. Beside each stands what ``data/v1/get`` answered the same query, so the tests
compare the rows of the two operations. The live test stands in ``tests/test_live.py``.
"""

import inspect
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import respx
from xippios.core import InvalidRequestError, UnknownCode
from xippios.core.testing import (
    ReplayFixture,
    load_fixture,
    mcp_call,
    recorded_query,
    sent_query,
)

from xippios.comtrade import api, params, tasks
from xippios.comtrade._client import config
from xippios.comtrade.api.get_trade_matrix import UPSTREAM_NAMES
from xippios.comtrade.mcp import server
from xippios.comtrade.models import TradeDataRecord

APIDOC = Path(__file__).resolve().parents[1] / "docs" / "upstream" / "apidocs" / "comtrade.json"
KEY = "Ocp-Apim-Subscription-Key"
PLACEHOLDER = "placeholder-for-fixture-replay"
"""The key that core's plugin pins for every offline test."""

KEYED = "/data/v1/getTradeMatrix/C/A/TM"

SECTIONS = [str(digit) for digit in range(10)]
"""The ten one-digit product codes that the recordings in ``TM`` ask for beside ``TOTAL``."""

CH_EXPORTS_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "TM",
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": ["TOTAL", *SECTIONS],
    "flow_code": "X",
}
"""The query of ``get_trade_matrix/ch_exports_2023_by_section.json``."""


def operation(name: str = "getTradeMatrix") -> dict[str, Any]:
    """An operation as ``docs/upstream/apidocs/comtrade.json`` documents it."""
    path = f"/{name}/{{typeCode}}/{{freqCode}}/{{clCode}}"
    found: dict[str, Any] = json.loads(APIDOC.read_text(encoding="utf-8"))["paths"][path]["get"]
    return found


def documented() -> dict[str, dict[str, Any]]:
    """The parameters of ``getTradeMatrix`` in its document, by name."""
    return {item["name"]: item for item in operation()["parameters"]}


def recorded_rows(fixtures_dir: Path, wrapper: str, case: str) -> list[dict[str, Any]]:
    """The rows of a recorded answer, as upstream sent them."""
    body = load_fixture(fixtures_dir / wrapper / f"{case}.json").response.body or ""
    rows: list[dict[str, Any]] = json.loads(body, parse_float=Decimal)["data"]
    return rows


def paths(respx_mock: respx.MockRouter) -> list[str]:
    """The path of each request the test sent, in order."""
    return [call.request.url.path for call in respx_mock.calls]


# The rows.


def test_get_trade_matrix_answers_the_sections_with_the_key(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """The free key's eleven rows by one keyed request, as recorded, with no count before it and
    no ``meta.total``; the codes of the rows and of the call named."""
    route = replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    result = tasks.get_trade_matrix(**CH_EXPORTS_2023)
    assert paths(respx_mock) == [KEYED]
    assert route.calls.last.request.headers[KEY] == PLACEHOLDER
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_trade_matrix" / "ch_exports_2023_by_section.json")
    )
    assert result.meta.source == "comtrade"
    assert result.meta.endpoint == "data/v1/getTradeMatrix"
    assert result.meta.request == CH_EXPORTS_2023
    assert (result.meta.total, result.meta.published_at, result.meta.notes) == (None, None, [])
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}
    assert result.meta.names["partner_code"] == {"0": "World"}
    assert result.meta.names["flow_code"] == {"X": "Export"}
    assert result.meta.names["freq_code"] == {"A": "Annual"}
    assert all(isinstance(row, TradeDataRecord) for row in result.data)
    assert [row.cmd_code for row in result.data] == [*SECTIONS, "TOTAL"]
    assert {row.classification_code for row in result.data} == {"TM"}


def test_a_row_of_the_trade_matrix_holds_its_primary_value_alone(
    replay_fixture: ReplayFixture,
) -> None:
    """``Decimal`` with the digits sent, the ten codes adding up to ``TOTAL``, and no value in
    CIF or FOB, no quantity and no weight on any row."""
    replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    rows = {row.cmd_code: row for row in tasks.get_trade_matrix(**CH_EXPORTS_2023).data}
    assert rows["7"].primary_value == Decimal("46751679801.32")
    assert rows["TOTAL"].primary_value == Decimal("419922543422.08")
    assert sum(rows[code].primary_value for code in SECTIONS) == rows["TOTAL"].primary_value
    for row in rows.values():
        others = (row.cifvalue, row.fobvalue, row.qty, row.alt_qty, row.net_wgt, row.gross_wgt)
        assert others == (None,) * 6


@pytest.mark.anyio
async def test_data_v1_get_answers_the_rows_of_the_trade_matrix_in_tm(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """One query of both operations, by both wrappers: the same eleven rows in the same order,
    each of their 47 fields alike as sent, and the tasks' docstrings name each other."""
    matrix = replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    final = replay_fixture("get", "ch_exports_2023_by_section_cl_code_tm")
    query = params.joined(CH_EXPORTS_2023)
    matrix_answer, final_answer = await api.get_trade_matrix(**query), await api.get(**query)
    assert final.calls.last.request.url.path == "/data/v1/get/C/A/TM"
    assert sent_query(matrix) == sent_query(final)
    assert matrix_answer.payload.data == final_answer.payload.data
    sent = recorded_rows(fixtures_dir, "get_trade_matrix", "ch_exports_2023_by_section")
    assert sent == recorded_rows(fixtures_dir, "get", "ch_exports_2023_by_section_cl_code_tm")
    assert [len(row) for row in sent] == [47] * 11
    assert "``get_data``" in (inspect.getdoc(tasks.get_trade_matrix) or "")
    assert "``get_trade_matrix``" in (inspect.getdoc(tasks.get_data) or "")


def test_the_two_operations_document_one_answer(fixtures_dir: Path) -> None:
    """The document gives both the schema ``TradeDataResponse``, whose record's fields every
    recorded row of the trade matrix holds, so its rows are ``TradeDataRecord``."""
    answers = [
        operation(name)["responses"]["200"]["content"]["application/json"]["schema"]
        for name in ("getTradeMatrix", "get")
    ]
    assert answers == [{"$ref": "#/components/schemas/TradeDataResponse"}] * 2
    schemas = json.loads(APIDOC.read_text(encoding="utf-8"))["components"]["schemas"]
    fields = list(schemas["TradeDataRecord"]["properties"])
    for case in ("ch_exports_2023_by_section", "ch_exports_2023_cl_code_hs"):
        for row in recorded_rows(fixtures_dir, "get_trade_matrix", case):
            assert list(row) == fields


@pytest.mark.anyio
async def test_the_tool_answers_the_trade_matrix(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    answered = await mcp_call(server, "comtrade_get_trade_matrix", CH_EXPORTS_2023)
    assert [row["cmd_code"] for row in answered["data"]] == [*SECTIONS, "TOTAL"]
    assert answered["data"][-1]["primary_value"] == 419922543422.08
    assert answered["meta"]["endpoint"] == "data/v1/getTradeMatrix"


# What is sent.


def test_the_wrapper_and_the_task_take_the_parameters_of_the_document() -> None:
    """The path's three positional, then the query's in the document's order: no second partner,
    customs procedure, mode of transport or breakdown, which ``data/v1/get`` takes."""
    query = [name for name, item in documented().items() if item["in"] == "query"]
    assert query == list(UPSTREAM_NAMES.values())
    arguments = ["type_code", "freq_code", "cl_code", *UPSTREAM_NAMES]
    assert list(inspect.signature(api.get_trade_matrix).parameters) == arguments
    assert list(inspect.signature(tasks.get_trade_matrix).parameters) == arguments


@pytest.mark.parametrize(
    ("arguments", "sent"),
    [
        ({"flow_code": ["m", "X"]}, {"flowCode": "m,X"}),
        ({"reporter_code": [757, 842], "period": [2022, 2023]},
         {"reporterCode": "757,842", "period": "2022,2023"}),
        ({"cmd_code": ["0", "001X", "27*"]}, {"cmdCode": "0,001X,27*"}),
        ({"aggregate_by": ["cmdCode", "period"]}, {"aggregateBy": "cmdCode,period"}),
        ({"include_desc": True}, {"includeDesc": "true"}),
    ],
    ids=lambda value: "-".join(value) if isinstance(value, dict) else "",
)  # fmt: skip
def test_the_arguments_are_sent_as_upstream_takes_them(
    replay_fixture: ReplayFixture,
    respx_mock: respx.MockRouter,
    arguments: dict[str, Any],
    sent: dict[str, str],
) -> None:
    """A list joined, a flow in either case, and a product code in the shape of the ``S3`` that
    the document names, which no classification file of ``TM`` judges: one request.

    NOT RECORDED at these parameters: the recorded answer for the sections is replayed at its
    path, and the test asserts only what was sent (conventions §10, kind 3).
    """
    route = replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    result = tasks.get_trade_matrix(**{**CH_EXPORTS_2023, **arguments})
    assert paths(respx_mock) == [KEYED]
    assert {name: sent_query(route)[name] for name in sent} == sent
    assert {name: result.meta.request[name] for name in arguments} == arguments


def test_get_trade_matrix_states_the_attempts_of_its_one_request() -> None:
    """The description, which an MCP client reads: one keyed request, its retries counted."""
    description, _, _ = (inspect.getdoc(tasks.get_trade_matrix) or "").partition("\n\nArgs:")
    assert f"one keyed request, at most {config.retry.max_attempts} attempts" in " ".join(
        description.split()
    )


# The classification that the document does not list.


@pytest.mark.anyio
async def test_upstream_answers_hs_as_data_v1_get_does(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Layer 1, past the task's own checks: no refusal, but the 32 rows that ``data/v1/get``
    answered the same query, each field alike, every customs procedure and mode of transport
    apart, for which ``getTradeMatrix`` documents no filter."""
    route = replay_fixture("get_trade_matrix", "ch_exports_2023_cl_code_hs")
    query = params.joined({**CH_EXPORTS_2023, "cl_code": "HS", "cmd_code": "TOTAL"})
    answer = await api.get_trade_matrix(**query)
    assert route.calls.last.request.url.path == "/data/v1/getTradeMatrix/C/A/HS"
    recording = load_fixture(fixtures_dir / "get_trade_matrix" / "ch_exports_2023_cl_code_hs.json")
    final = load_fixture(fixtures_dir / "get" / "ch_exports_2023.json")
    assert sent_query(route) == recorded_query(recording) == recorded_query(final)
    assert (answer.payload.count, answer.payload.error) == (32, "")
    assert {row.classification_code for row in answer.payload.data} == {"H6"}
    assert recorded_rows(
        fixtures_dir, "get_trade_matrix", "ch_exports_2023_cl_code_hs"
    ) == recorded_rows(fixtures_dir, "get", "ch_exports_2023")


@pytest.mark.parametrize("cl_code", ["HS", "S3", "XX"])
def test_another_classification_is_refused_before_the_call(
    cl_code: str, respx_mock: respx.MockRouter
) -> None:
    """The document lists ``TM`` alone, and the refusal names ``get_data``, which takes others."""
    assert documented()["clCode"]["schema"]["enum"] == [params.TRADE_MATRIX_CL_CODE]
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, "cl_code": cl_code})
    assert str(info.value) == (
        f"cl_code {cl_code!r} is not 'TM', the one that UN Comtrade's data/v1/getTradeMatrix "
        "lists. Nothing was sent. get_data (over MCP, the tool comtrade_get_data) takes other "
        "classifications."
    )
    assert not respx_mock.calls


# The other checks, each before the call.


@pytest.mark.parametrize("freq_code", ["M", "Q"])
def test_another_frequency_is_refused_before_the_call(
    freq_code: str, respx_mock: respx.MockRouter
) -> None:
    """The trade matrix is annual: the document lists ``A`` alone."""
    assert documented()["freqCode"]["schema"]["enum"] == [params.TRADE_MATRIX_FREQ_CODE]
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, "freq_code": freq_code})
    assert str(info.value) == (
        f"freq_code {freq_code!r} is not 'A', the one that UN Comtrade's data/v1/getTradeMatrix "
        "lists. Nothing was sent. The trade matrix is annual: ask for years."
    )
    assert not respx_mock.calls


def test_a_month_is_refused_before_the_call(respx_mock: respx.MockRouter) -> None:
    """The document words ``period`` as a year, and the refusal names the year to ask for, not
    the ``freq_code`` ``"M"`` that the operation does not take."""
    assert documented()["period"]["description"].startswith("Year. Year should be 4 digit year.")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, "period": ["2022", "202306"]})
    assert str(info.value) == (
        "period '202306' is a month, and UN Comtrade's data/v1/getTradeMatrix takes years. "
        "Nothing was sent. Ask for the year, '2023', with freq_code 'A'."
    )
    assert not respx_mock.calls


@pytest.mark.parametrize("flow_code", ["RX", ["M", "RX"]], ids=["one", "list"])
def test_a_flow_the_document_does_not_list_is_refused_before_the_call(
    flow_code: str | list[str], respx_mock: respx.MockRouter
) -> None:
    """``params.TRADE_MATRIX_FLOW_CODES`` is the document's list, read here from its text."""
    words = documented()["flowCode"]["description"]
    listed = re.search(r"Allowed values \(case-insensitive\): ([A-Z, ]+)\.", words)
    assert listed is not None
    assert tuple(listed.group(1).split(", ")) == params.TRADE_MATRIX_FLOW_CODES
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, "flow_code": flow_code})
    assert str(info.value) == (
        "flow_code 'RX' is not a flow of UN Comtrade's data/v1/getTradeMatrix, which lists 'M' "
        "and 'X'. Nothing was sent. Leave flow_code out for both."
    )
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        ({"period": [str(year) for year in range(2010, 2023)]},
         "period lists 13 periods, more than the 12 that the package sends in one call"),
        ({"period": "2022-06"}, "period '2022-06' is neither a year"),
        ({"cmd_code": "ALL"}, "cmd_code 'ALL' is not a S3 product code"),
        ({"cmd_code": "coffee"}, "cmd_code 'coffee' is not a S3 product code"),
        ({"cmd_code": "0,1"}, 'cmd_code takes several codes as a list, ["0", "1"]'),
    ],
    ids=lambda value: "-".join(value) if isinstance(value, dict) else "",
)  # fmt: skip
def test_get_trade_matrix_checks_its_arguments_before_the_call(
    arguments: dict[str, Any], fragment: str, respx_mock: respx.MockRouter
) -> None:
    """As every task checks them: at most 12 periods, one call's, and a product code by its
    shape, here that of ``S3``, which the document names the codes' classification, ``"ALL"``
    refused."""
    assert "S3 classification" in documented()["cmdCode"]["description"]
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, **arguments})
    assert str(info.value).startswith(fragment)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("argument", "code", "closest"),
    [
        ("type_code", "X", None),
        ("reporter_code", "756", "757 (Switzerland)"),
        ("partner_code", "99999", None),
        ("aggregate_by", "flowCode", None),
    ],
)
def test_an_unknown_code_is_refused_by_its_packaged_list(
    argument: str, code: str, closest: str | None, respx_mock: respx.MockRouter
) -> None:
    """By core's check, as every task refuses it; the parameters that the document lets
    ``aggregateBy`` name are those of the packaged list."""
    values = documented()["aggregateBy"]["description"].split("Comma-separated list of: ")[1]
    packaged = [row.model_dump()["aggregate_by"] for row in tasks.list_codes("aggregateBy").data]
    assert values.split(", ") == packaged
    with pytest.raises(UnknownCode) as info:
        tasks.get_trade_matrix(**{**CH_EXPORTS_2023, argument: code})
    assert info.value.param == argument
    assert closest is None or closest in str(info.value)
    assert not respx_mock.calls


# The size of an answer.


def test_an_answer_of_the_most_records_a_call_serves_may_be_cut(
    replay_fixture: ReplayFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The document of ``getTradeMatrix`` offers no count, so an answer that reaches
    ``RECORD_LIMIT`` carries a note that the query may hold more, as one of
    ``get_tariffline_data`` does; it claims no more than that, since ``count_data`` counts the
    rows of ``data/v1/get`` in ``TM``.

    The limit of 11 records is an input of the test, not an answer from UN Comtrade.
    """
    monkeypatch.setattr(tasks, "RECORD_LIMIT", 11)
    replay_fixture("get_trade_matrix", "ch_exports_2023_by_section")
    result = tasks.get_trade_matrix(**CH_EXPORTS_2023)
    assert result.meta.total is None
    assert result.meta.notes == [
        "UN Comtrade returned 11 records, the most it serves in one call: the query may hold "
        "more, cut without a word, and its data/v1/getTradeMatrix documents no count."
    ]
