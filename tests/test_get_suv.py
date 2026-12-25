"""``get_suv`` and its wrapper ``api.get_suv`` offline, on the recordings of ``data/v1/getSUV``.

Three answers are recorded (https://github.com/xippios/sdk-comtrade/issues/43): the unit values
of ``010121``, purebred horses, and ``090111``, coffee, in 2022, and the two values that upstream
answered with no row, a month and a flow that its document does not list, which the task refuses
before the call. ``HS.json``, about 2 MB, is not recorded: ``hs_file`` serves it built from the
recorded ``B4.json``. The live test stands in ``tests/test_live.py``.
"""

import inspect
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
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
from xippios.comtrade._client import BASE_URL, config
from xippios.comtrade.api.get_suv import UPSTREAM_NAMES
from xippios.comtrade.mcp import server
from xippios.comtrade.models import SuvRecord

APIDOC = Path(__file__).resolve().parents[1] / "docs" / "upstream" / "apidocs" / "comtrade.json"
KEY = "Ocp-Apim-Subscription-Key"
PLACEHOLDER = "placeholder-for-fixture-replay"
"""The key that core's plugin pins for every offline test."""

HS_FILE = "/files/v1/app/reference/HS.json"
KEYED = "/data/v1/getSUV/C/A/HS"

HORSES_AND_COFFEE_2022: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "HS",
    "period": "2022",
    "cmd_code": ["010121", "090111"],
}
"""The query of ``get_suv/horses_and_coffee_2022.json``."""


def operation() -> dict[str, Any]:
    """The operation ``getSUV`` as ``docs/upstream/apidocs/comtrade.json`` documents it."""
    document = json.loads(APIDOC.read_text(encoding="utf-8"))
    found: dict[str, Any] = document["paths"]["/getSUV/{typeCode}/{freqCode}/{clCode}"]["get"]
    return found


def recorded_rows(fixtures_dir: Path, case: str) -> list[dict[str, Any]]:
    """The rows of a recorded answer of ``getSUV``, as upstream sent them."""
    body = load_fixture(fixtures_dir / "get_suv" / f"{case}.json").response.body or ""
    rows: list[dict[str, Any]] = json.loads(body)["data"]
    return rows


@pytest.fixture
def hs_file(respx_mock: respx.MockRouter, fixtures_dir: Path) -> respx.Route:
    """The classification file ``HS.json``, which holds the two product codes asked for.

    NOT RECORDED: the recorded ``reference/b4.json`` with the codes of two of its rows changed
    in memory to ``010121`` and ``090111`` (conventions §10, kind 4), served at the path of
    ``HS.json``, another request than its recording's; a test asserts which codes the task sends
    on, never what the file holds (kind 3).
    """
    body = json.loads(load_fixture(fixtures_dir / "reference" / "b4.json").response.body or "")
    for row, code in zip(body["results"][1:3], HORSES_AND_COFFEE_2022["cmd_code"], strict=True):
        row["id"] = code
    return respx_mock.get(f"{BASE_URL}{HS_FILE}").mock(return_value=httpx.Response(200, json=body))


def paths(respx_mock: respx.MockRouter) -> list[str]:
    """The path of each request the test sent, in order."""
    return [call.request.url.path for call in respx_mock.calls]


# The rows.


def test_get_suv_answers_the_unit_values_with_the_key(
    replay_fixture: ReplayFixture,
    hs_file: respx.Route,
    respx_mock: respx.MockRouter,
    fixtures_dir: Path,
) -> None:
    """The free key's six rows: one keyed request, after the classification file without the
    key, as recorded; the codes of the rows and of the call named, and no ``meta.total``."""
    route = replay_fixture("get_suv", "horses_and_coffee_2022")
    result = tasks.get_suv(**HORSES_AND_COFFEE_2022)
    assert paths(respx_mock) == [HS_FILE, KEYED]
    assert KEY not in hs_file.calls.last.request.headers
    assert route.calls.last.request.headers[KEY] == PLACEHOLDER
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_suv" / "horses_and_coffee_2022.json")
    )
    assert result.meta.source == "comtrade"
    assert result.meta.endpoint == "data/v1/getSUV"
    assert result.meta.request == HORSES_AND_COFFEE_2022
    assert (result.meta.total, result.meta.published_at, result.meta.notes) == (None, None, [])
    assert result.meta.names == {
        "freq_code": {"A": "Annual"},
        "flow_code": {"M": "Import", "X": "Export"},
        "qty_unit_code": {"5": "Number of items", "8": "Weight in kilograms"},
    }
    assert all(isinstance(row, SuvRecord) for row in result.data)
    assert [(row.cmd_code, row.flow_code, row.qty_unit_abbr) for row in result.data] == [
        ("010121", "M", "u"),
        ("010121", "M", "kg"),
        ("010121", "X", "u"),
        ("010121", "X", "kg"),
        ("090111", "M", "kg"),
        ("090111", "X", "kg"),
    ]


def test_a_unit_value_is_read_as_upstream_prints_it(
    replay_fixture: ReplayFixture, hs_file: respx.Route
) -> None:
    """Every field of a row under upstream's name in snake case, its values ``Decimal`` with
    the digits sent, and ``classification_code`` the classification asked for, ``HS``, where
    the document's example row prints an edition, ``H6``."""
    replay_fixture("get_suv", "horses_and_coffee_2022")
    coffee = tasks.get_suv(**HORSES_AND_COFFEE_2022).data[4]
    assert coffee.model_dump() == {
        "type_code": "C",
        "freq_code": "A",
        "period": "2022",
        "flow_code": "M",
        "classification_code": "HS",
        "cmd_code": "090111",
        "qty_unit_code": 8,
        "qty_unit_abbr": "kg",
        "uv_min": Decimal("1.1653522387223338"),
        "suv": Decimal("5.109453573364739"),
        "uv_max": Decimal("18.243761585429006"),
        "is_uni_modal_distribution": True,
    }
    [example] = operation()["responses"]["200"]["content"]["application/json"]["example"]["data"]
    assert example["classificationCode"] == "H6"


def test_the_model_holds_the_fields_of_the_documents_schema(fixtures_dir: Path) -> None:
    """``SuvRecord`` mirrors ``components.schemas.SuvRecord``, whose twelve fields every
    recorded row holds, so each is required and may be null, as the schema has it."""
    schemas = json.loads(APIDOC.read_text(encoding="utf-8"))["components"]["schemas"]
    documented = list(schemas["SuvRecord"]["properties"])
    assert [
        field.validation_alias or name for name, field in SuvRecord.model_fields.items()
    ] == documented
    assert all(field.is_required() for field in SuvRecord.model_fields.values())
    for row in recorded_rows(fixtures_dir, "horses_and_coffee_2022"):
        assert list(row) == documented


@pytest.mark.anyio
async def test_the_tool_answers_the_unit_values(
    replay_fixture: ReplayFixture, hs_file: respx.Route
) -> None:
    replay_fixture("get_suv", "horses_and_coffee_2022")
    answered = await mcp_call(server, "comtrade_get_suv", HORSES_AND_COFFEE_2022)
    assert [row["suv"] for row in answered["data"][4:]] == [5.109453573364739, 4.41436307150079]
    assert answered["meta"]["endpoint"] == "data/v1/getSUV"


# What is sent.


def test_the_wrapper_and_the_task_take_the_parameters_of_the_document() -> None:
    """The path's three positional, then the query's in the document's order, and no reporter."""
    documented = [(item["in"], item["name"]) for item in operation()["parameters"]]
    assert [name for place, name in documented if place == "query"] == list(UPSTREAM_NAMES.values())
    arguments = ["type_code", "freq_code", "cl_code", *UPSTREAM_NAMES]
    assert list(inspect.signature(api.get_suv).parameters) == arguments
    assert list(inspect.signature(tasks.get_suv).parameters) == arguments


@pytest.mark.parametrize("flow_code", ["M", ["x", "M"]], ids=["one", "list"])
def test_the_flows_and_the_unit_are_sent_as_given(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, flow_code: str | list[str]
) -> None:
    """A flow in either case, as the document allows it, one or a list, and one unit.

    NOT RECORDED at these parameters: the recorded answer for both flows and every unit is
    replayed at its path, and the test asserts only what was sent (conventions §10, kind 3).
    ``TOTAL`` reads no classification file.
    """
    route = replay_fixture("get_suv", "horses_and_coffee_2022")
    result = tasks.get_suv(
        "C", "A", "HS", period=2022, cmd_code="TOTAL", flow_code=flow_code, qty_unit_code="8"
    )
    assert paths(respx_mock) == [KEYED]
    assert sent_query(route) == {
        "period": "2022",
        "cmdCode": "TOTAL",
        "flowCode": flow_code if isinstance(flow_code, str) else ",".join(flow_code),
        "qtyUnitCode": "8",
    }
    assert result.meta.request["flow_code"] == flow_code


def test_get_suv_states_the_bound_of_its_requests() -> None:
    """The description, which an MCP client reads, states the most requests of a call, retries
    counted (conventions §8)."""
    description, _, _ = (inspect.getdoc(tasks.get_suv) or "").partition("\n\nArgs:")
    attempts = 2 * config.retry.max_attempts
    assert (
        f"One call sends at most 2 requests, {attempts} attempts with retries: the classification "
        "file of a product code, without the key and once per process, then the keyed call."
    ) in " ".join(description.split())


# The values that upstream answered with no row.


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "freq_code", "arguments"),
    [
        ("horses_and_coffee_202206", "M", {"period": "202206"}),
        ("horses_and_coffee_2022_flow_code_rx", "A", {"period": "2022", "flow_code": "RX"}),
    ],
    ids=["month", "flow_rx"],
)
async def test_upstream_answers_a_month_and_an_unlisted_flow_with_no_row(
    replay_fixture: ReplayFixture,
    fixtures_dir: Path,
    case: str,
    freq_code: str,
    arguments: dict[str, str],
) -> None:
    """Layer 1, past the task's own checks: HTTP 200, ``count`` 0 and no row, no refusal."""
    route = replay_fixture("get_suv", case)
    answer = await api.get_suv("C", freq_code, "HS", cmd_code="010121,090111", **arguments)
    assert route.calls.last.request.url.path == f"/data/v1/getSUV/C/{freq_code}/HS"
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_suv" / f"{case}.json")
    )
    assert (answer.payload.count, answer.payload.data, answer.payload.error) == (0, [], "")


@pytest.mark.parametrize("freq_code", ["M", "A"])
def test_a_month_is_refused_before_the_call(freq_code: str, respx_mock: respx.MockRouter) -> None:
    """The document words ``period`` as a year, and the month recorded answered no row, so a
    month is refused with either frequency, and the refusal names the year to ask for."""
    period = {item["name"]: item for item in operation()["parameters"]}["period"]
    assert period["description"].startswith("Year. Year should be 4 digit year.")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_suv(
            **{**HORSES_AND_COFFEE_2022, "freq_code": freq_code, "period": ["2021", "202206"]}
        )
    assert str(info.value) == (
        "period '202206' is a month, and UN Comtrade's data/v1/getSUV takes years: it answered a "
        "month with no row. Nothing was sent. Ask for the year, '2022', with freq_code 'A'."
    )
    assert not respx_mock.calls


@pytest.mark.parametrize("flow_code", ["RX", ["M", "RX"]], ids=["one", "list"])
def test_a_flow_the_document_does_not_list_is_refused_before_the_call(
    flow_code: str | list[str], respx_mock: respx.MockRouter
) -> None:
    """``RX``, a flow of the packaged list, answered no row, so ``get_suv`` takes the flows of
    the document alone, ``params.SUV_FLOW_CODES``, read here from its text."""
    flow = {item["name"]: item for item in operation()["parameters"]}["flowCode"]
    listed = re.search(r"Allowed values \(case-insensitive\): ([A-Z, ]+)\.", flow["description"])
    assert listed is not None
    assert tuple(listed.group(1).split(", ")) == params.SUV_FLOW_CODES
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_suv(**HORSES_AND_COFFEE_2022, flow_code=flow_code)
    assert str(info.value) == (
        "flow_code 'RX' is not a flow of UN Comtrade's data/v1/getSUV, which lists 'M' and 'X' "
        "and answered another with no row. Nothing was sent. Leave flow_code out for both."
    )
    assert not respx_mock.calls


# The other checks, each before the keyed call.


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        ({"freq_code": "M"}, "period '2022' is a year, which implies freq_code 'A', not 'M'"),
        ({"type_code": "X"}, "'X' is not a type_code in the packaged typeCode list"),
        ({"cl_code": "BE5"}, "'BE5' is not a cl_code in the packaged clCode list"),
        ({"cl_code": "EBSDMX"}, "'EBSDMX' is not a cl_code in the packaged clCode list"),
        (
            {"period": [str(year) for year in range(2010, 2023)]},
            "period lists 13 periods, more than the 12 that the package sends in one call",
        ),
        ({"period": "2022-06"}, "period '2022-06' is neither a year"),
        ({"cmd_code": "ALL"}, "cmd_code 'ALL' is not a HS product code"),
        ({"qty_unit_code": ["5", "8"]}, "qty_unit_code takes one quantity unit, not a list"),
        ({"qty_unit_code": "5,8"}, "qty_unit_code takes one quantity unit, not a list"),
    ],
    ids=lambda value: "-".join(value) if isinstance(value, dict) else "",
)
def test_get_suv_checks_its_arguments_before_the_call(
    arguments: dict[str, Any], fragment: str, respx_mock: respx.MockRouter
) -> None:
    """As every task checks them: a code against its packaged list, which lacks the ``BE5`` and
    ``EBSDMX`` that the document of ``getSUV`` lists, a year with ``freq_code`` ``"M"``, at most
    12 periods, and a product code by its shape, ``"ALL"`` refused."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_suv(**{**HORSES_AND_COFFEE_2022, **arguments})
    assert str(info.value).startswith(fragment)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


def test_an_unknown_quantity_unit_names_the_closest(respx_mock: respx.MockRouter) -> None:
    """A unit of ``list_codes("qtyUnitCode")``, by core's check: the refusal names the list."""
    with pytest.raises(UnknownCode) as info:
        tasks.get_suv(**HORSES_AND_COFFEE_2022, qty_unit_code="08")
    assert (info.value.param, info.value.list_name) == ("qty_unit_code", "qtyUnitCode")
    assert "Did you mean 8 (Weight in kilograms)?" in str(info.value)
    assert "list_codes('qtyUnitCode') lists every code (over MCP, the tool " in str(info.value)
    assert not respx_mock.calls


def test_a_product_code_that_the_classification_file_lacks_is_refused(
    hs_file: respx.Route, respx_mock: respx.MockRouter
) -> None:
    """A product code is judged by its classification file before the keyed call, as every task
    that takes one with the key but the tariff lines' judges it."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_suv(**{**HORSES_AND_COFFEE_2022, "cmd_code": ["010121", "999998"]})
    assert str(info.value).startswith(
        "cmd_code '999998' is not a code of UN Comtrade's classification file HS.json."
    )
    assert "The file was asked for without the key, and nothing else was sent." in str(info.value)
    assert paths(respx_mock) == [HS_FILE]


# The size of an answer.


def test_an_answer_of_the_most_records_a_call_serves_may_be_cut(
    replay_fixture: ReplayFixture, hs_file: respx.Route, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The document of ``getSUV`` offers no count, and a free key is served at most 100,000
    records a call, so an answer that reaches ``RECORD_LIMIT`` carries a note that the query
    may hold more, as one of ``get_tariffline_data`` does.

    The limit of 6 records is an input of the test, not an answer from UN Comtrade.
    """
    monkeypatch.setattr(tasks, "RECORD_LIMIT", 6)
    replay_fixture("get_suv", "horses_and_coffee_2022")
    result = tasks.get_suv(**HORSES_AND_COFFEE_2022)
    assert result.meta.total is None
    assert result.meta.notes == [
        "UN Comtrade returned 6 records, the most it serves in one call: the query may hold "
        "more, cut without a word, and no count of UN Comtrade's tells how many."
    ]
