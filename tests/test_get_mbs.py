"""``get_mbs``, ``get_mbs_preview`` and their wrappers offline, on the recordings of ``getMBS``.

Three answers of ``data/v1/getMBS`` and three of its keyless twin ``public/v1/getMBS`` are
recorded (https://github.com/xippios/sdk-comtrade/issues/43), all for the USA and Japan: the
annual tables ``T35`` and ``T38`` of 2022 with the key, that ``T35`` and the ``T35`` of June 2022
without it, and the query without ``series_type`` on both, which the keyed operation refuses with
HTTP 404 and the keyless one answers. No fixture is shaped by hand. A recorded row that a test
changes and hands to the model, and each argument beside the recorded ones, is an input of the
test, and the one recorded answer that a test changes and serves says so there. The live tests
stand in ``tests/test_live.py``.
"""

import inspect
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import respx
from xippios.core import InvalidRequestError, NotFoundError, ValidationError
from xippios.core.testing import (
    ReplayFixture,
    load_fixture,
    mcp_call,
    mcp_call_text,
    recorded_query,
    sent_query,
)

from xippios.comtrade import api, models, params, tasks
from xippios.comtrade._client import config
from xippios.comtrade.mcp import server

APIDOCS = Path(__file__).resolve().parents[1] / "docs" / "upstream" / "apidocs"
KEY = "Ocp-Apim-Subscription-Key"
PLACEHOLDER = "placeholder-for-fixture-replay"
"""The key that core's plugin pins for every offline test."""

KEYED = "/data/v1/getMBS"
KEYLESS = "/public/v1/getMBS"
DOCUMENTS = ("comtrade", "public")
"""The document of the keyed operation, then that of the keyless one."""

US_AND_JP_2022: dict[str, Any] = {"year": "2022", "country_code": ["842", "392"]}
T35: dict[str, Any] = {"series_type": "T35.A.V.$", **US_AND_JP_2022}
"""The query of ``us_and_jp_2022_t35.json``, with the key and without."""
T38: dict[str, Any] = {"series_type": "T38.A.CF.", **US_AND_JP_2022}
"""The query of ``get_mbs/us_and_jp_2022_t38.json``."""
JUNE_2022: dict[str, Any] = {
    "series_type": "T35.M.V.$",
    "country_code": ["842", "392"],
    "period": "202206",
}
"""The query of ``public_get_mbs/us_and_jp_202206_t35.json``."""
NO_SERIES_TYPE: dict[str, Any] = {**US_AND_JP_2022, "period_type": "A"}
"""The query of ``us_and_jp_2022_no_series_type.json``, with the key and without."""

BOTH_TASKS = pytest.mark.parametrize("task", ["get_mbs", "get_mbs_preview"])
BOTH_ANSWERS = pytest.mark.parametrize(
    ("task", "wrapper", "path"),
    [("get_mbs", "get_mbs", KEYED), ("get_mbs_preview", "public_get_mbs", KEYLESS)],
    ids=["keyed", "keyless"],
)
"""Each task with the folder of its wrapper's recordings and the path it calls."""


def document(name: str) -> dict[str, Any]:
    """One of the OpenAPI documents under ``docs/upstream/apidocs/``."""
    found: dict[str, Any] = json.loads((APIDOCS / f"{name}.json").read_text(encoding="utf-8"))
    return found


def documented(name: str) -> dict[str, dict[str, Any]]:
    """The parameters of ``getMBS`` in one of its two documents, by name, in its order."""
    listed = document(name)["paths"]["/getMBS"]["get"]["parameters"]
    return {item["name"]: item for item in listed}


def recorded_answer(fixtures_dir: Path, wrapper: str, case: str) -> dict[str, Any]:
    """A recorded answer as upstream sent it, its numbers with the digits sent."""
    body = load_fixture(fixtures_dir / wrapper / f"{case}.json").response.body or ""
    answer: dict[str, Any] = json.loads(body, parse_float=Decimal)
    return answer


def paths(respx_mock: respx.MockRouter) -> list[str]:
    """The path of each request the test sent, in order."""
    return [call.request.url.path for call in respx_mock.calls]


def values(rows: list[Any]) -> dict[tuple[int, str], Decimal]:
    """Each row's value by its country and trade flow."""
    return {(row.country_code, row.trade_flow): row.value for row in rows}


# The rows.


def test_get_mbs_answers_the_total_trade_of_table_35(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """The free key's four rows by one keyed request, as recorded, imports and exports of each
    country, with no count before it and no ``meta.total``; a row carries each name that upstream
    gives its codes, so ``meta.names`` is empty."""
    route = replay_fixture("get_mbs", "us_and_jp_2022_t35")
    result = tasks.get_mbs(**T35)
    assert paths(respx_mock) == [KEYED]
    assert route.calls.last.request.headers[KEY] == PLACEHOLDER
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_mbs" / "us_and_jp_2022_t35.json")
    )
    assert result.meta.source == "comtrade"
    assert result.meta.endpoint == "data/v1/getMBS"
    assert result.meta.request == T35
    assert (result.meta.total, result.meta.published_at, result.meta.notes) == (None, None, [])
    assert result.meta.names == {}
    assert all(isinstance(row, models.MbsRecord) for row in result.data)
    assert values(result.data) == {
        (842, "M"): Decimal("3242529.8591"),
        (842, "X"): Decimal("2065156.9714"),
        (392, "M"): Decimal("897017.1184"),
        (392, "X"): Decimal("746720.4312"),
    }
    assert {(row.currency_type, row.value_unit) for row in result.data} == {("$", "M")}


def test_get_mbs_answers_the_conversion_factors_of_table_38(replay_fixture: ReplayFixture) -> None:
    """One factor for each country and trade flow, ``1.0`` for the USA, and neither a currency
    nor a unit on any row."""
    replay_fixture("get_mbs", "us_and_jp_2022_t38")
    rows = tasks.get_mbs(**T38).data
    assert values(rows) == {
        (392, "X"): Decimal("0.00760467"),
        (392, "M"): Decimal("0.00760467"),
        (842, "M"): Decimal("1.0"),
        (842, "X"): Decimal("1.0"),
    }
    assert {(row.table_type, row.value_type, row.value_type_desc) for row in rows} == {
        ("T38", "CF", "Conversion Factor")
    }
    assert {(row.currency_type, row.value_unit) for row in rows} == {(None, None)}


def test_a_row_holds_every_field_upstream_sent(replay_fixture: ReplayFixture) -> None:
    """Under upstream's names in snake case, seven codes beside their names, an annual row's
    ``period`` as sent and its date read as one."""
    replay_fixture("get_mbs", "us_and_jp_2022_t35")
    assert tasks.get_mbs(**T35).data[0].model_dump() == {
        "series_type": "T35.A.V.$",
        "table_type": "T35",
        "table_type_desc": "Total trade - value",
        "country_code": 842,
        "country_type": "C",
        "country_english_name": "United States",
        "year": 2022,
        "period_type": "A",
        "period_number": 0,
        "period": "202252",
        "period_in_date": date(2022, 1, 1),
        "trade_flow": "M",
        "trade_flow_desc": "Imports",
        "commodity_classification": "",
        "commodity_group_code": "1",
        "commodity_group_name": "Total",
        "partner_country_code": 0,
        "partner_country_english_name": "World",
        "base_year": None,
        "currency_type": "$",
        "value": Decimal("3242529.8591"),
        "value_unit": "M",
        "value_type": "V",
        "value_type_desc": "Value",
        "estimation_type": "A",
        "estimation_type_desc": "Actual",
    }


def test_get_mbs_preview_answers_a_month(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """June 2022 without the key: upstream prints its date ``6/01/2022``, the month first."""
    route = replay_fixture("public_get_mbs", "us_and_jp_202206_t35")
    result = tasks.get_mbs_preview(**JUNE_2022)
    assert paths(respx_mock) == [KEYLESS]
    assert KEY not in route.calls.last.request.headers
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "public_get_mbs" / "us_and_jp_202206_t35.json")
    )
    sent = recorded_answer(fixtures_dir, "public_get_mbs", "us_and_jp_202206_t35")["data"]
    assert {row["period_In_Date"] for row in sent} == {"6/01/2022"}
    assert {
        (row.period_type, row.period_number, row.period, row.period_in_date) for row in result.data
    } == {("M", 6, "202206", date(2022, 6, 1))}
    assert values(result.data) == {
        (842, "X"): Decimal("182662.8896"),
        (392, "X"): Decimal("64384.70486"),
        (842, "M"): Decimal("286285.2306"),
        (392, "M"): Decimal("74881.72648"),
    }


@pytest.mark.parametrize("printed", ["13/01/2022", "2/30/2022", "2022-06-01", "6/2022", ""])
def test_a_text_that_is_no_date_as_upstream_prints_it_fails_the_read(
    fixtures_dir: Path, printed: str
) -> None:
    """Month, day and year alone, so a date in another form is neither misread nor dropped.
    Each text is an input of the test, not an answer from UN Comtrade."""
    row = recorded_answer(fixtures_dir, "get_mbs", "us_and_jp_2022_t35")["data"][0]
    assert models.MbsRecord.model_validate(row).period_in_date == date(2022, 1, 1)
    with pytest.raises(ValueError, match="period_In_Date"):
        models.MbsRecord.model_validate({**row, "period_In_Date": printed})


@pytest.mark.parametrize("name", DOCUMENTS)
def test_the_model_holds_the_fields_of_the_documents_schema(fixtures_dir: Path, name: str) -> None:
    """``MbsRecord`` mirrors ``components.schemas.MbsRecord`` of both documents, whose 26 fields
    every recorded row holds, so each is required, and may be null where the schema has it so.
    A row with a field set to ``None`` is an input of the test, not an answer from UN Comtrade.
    """
    fields = document(name)["components"]["schemas"]["MbsRecord"]["properties"]
    assert len(fields) == 26
    held = {
        str(field.validation_alias or attribute): field
        for attribute, field in models.MbsRecord.model_fields.items()
    }
    assert list(held) == list(fields)
    assert all(field.is_required() for field in held.values())
    row = recorded_answer(fixtures_dir, "get_mbs", "us_and_jp_2022_t35")["data"][0]
    for field, described in fields.items():
        if described.get("nullable"):
            models.MbsRecord.model_validate({**row, field: None})
        else:
            with pytest.raises(ValueError, match=field):
                models.MbsRecord.model_validate({**row, field: None})
    recordings = [
        (wrapper, path.stem)
        for wrapper in ("get_mbs", "public_get_mbs")
        for path in sorted((fixtures_dir / wrapper).glob("*.json"))
    ]
    assert len(recordings) == 6
    for wrapper, case in recordings:
        for sent in recorded_answer(fixtures_dir, wrapper, case).get("data", []):
            assert list(sent) == list(fields), (wrapper, case)


def test_a_field_that_upstream_leaves_out_fails_the_call(
    fixtures_dir: Path, respx_mock: respx.MockRouter
) -> None:
    """A ``ValidationError`` that names the operation, no silent ``None``.

    NOT RECORDED: the recorded ``get_mbs/us_and_jp_2022_t38.json`` with the ``value`` of each row
    left out, changed in memory, a form upstream was not seen to send (conventions §10, kind 4).
    """
    recording = load_fixture(fixtures_dir / "get_mbs" / "us_and_jp_2022_t38.json")
    answer = json.loads(recording.response.body or "")
    for row in answer["data"]:
        del row["value"]
    respx_mock.get(path=KEYED).respond(json=answer)
    with pytest.raises(ValidationError, match="data/v1/getMBS"):
        tasks.get_mbs(**T38)


# The keyless twin beside the keyed operation.


def test_the_keyless_operation_answers_what_the_keyed_one_does(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """One query on both: the same four rows in the same order, each of their 26 fields alike as
    sent, and envelopes that differ in ``elapsedTime`` alone. The key goes to the keyed one only,
    and the tasks' docstrings name each other."""
    keyed_route = replay_fixture("get_mbs", "us_and_jp_2022_t35")
    keyless_route = replay_fixture("public_get_mbs", "us_and_jp_2022_t35")
    keyed, keyless = tasks.get_mbs(**T35), tasks.get_mbs_preview(**T35)
    assert paths(respx_mock) == [KEYED, KEYLESS]
    assert sent_query(keyed_route) == sent_query(keyless_route)
    assert keyed_route.calls.last.request.headers[KEY] == PLACEHOLDER
    assert KEY not in keyless_route.calls.last.request.headers
    assert keyless.data == keyed.data
    assert keyless.meta.endpoint == "public/v1/getMBS"
    assert keyless.meta.request == T35
    assert (keyless.meta.total, keyless.meta.notes, keyless.meta.names) == (None, [], {})
    with_key = recorded_answer(fixtures_dir, "get_mbs", "us_and_jp_2022_t35")
    without = recorded_answer(fixtures_dir, "public_get_mbs", "us_and_jp_2022_t35")
    assert without["data"] == with_key["data"]
    assert {name for name in with_key if with_key[name] != without[name]} == {"elapsedTime"}
    assert "``get_mbs``" in (inspect.getdoc(tasks.get_mbs_preview) or "")
    assert "``get_mbs_preview``" in (inspect.getdoc(tasks.get_mbs) or "")


def test_the_keyless_operation_answers_both_tables_without_series_type(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``series_type`` left out, which the keyless document allows: the eight annual rows are
    those that the keyed operation answered for ``T35`` and for ``T38``, each field alike."""
    route = replay_fixture("public_get_mbs", "us_and_jp_2022_no_series_type")
    result = tasks.get_mbs_preview(**NO_SERIES_TYPE)
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "public_get_mbs" / "us_and_jp_2022_no_series_type.json")
    )
    assert "series_type" not in sent_query(route)
    assert result.meta.request == NO_SERIES_TYPE
    assert {row.series_type for row in result.data} == {T35["series_type"], T38["series_type"]}
    rows = recorded_answer(fixtures_dir, "public_get_mbs", "us_and_jp_2022_no_series_type")["data"]
    tables = [
        row
        for case in ("us_and_jp_2022_t35", "us_and_jp_2022_t38")
        for row in recorded_answer(fixtures_dir, "get_mbs", case)["data"]
    ]
    assert len(rows) == len(tables) == 8
    assert all(row in tables for row in rows)
    assert all(row in rows for row in tables)


@pytest.mark.anyio
async def test_the_keyed_operation_answers_404_without_series_type(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, fixtures_dir: Path
) -> None:
    """Layer 1, past the task's own check: the gateway's HTTP 404, core's ``NotFoundError``,
    after one request, where the keyless operation answers the same query."""
    route = replay_fixture("get_mbs", "us_and_jp_2022_no_series_type")
    with pytest.raises(NotFoundError, match="404 from GET /data/v1/getMBS") as info:
        await api.get_mbs(**params.joined(NO_SERIES_TYPE))
    assert "Resource not found" in str(info.value)
    assert paths(respx_mock) == [KEYED]
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "public_get_mbs" / "us_and_jp_2022_no_series_type.json")
    )


@pytest.mark.anyio
async def test_get_mbs_needs_the_series_type_that_its_document_requires(
    respx_mock: respx.MockRouter,
) -> None:
    """The one query parameter that the keyed document requires, and the keyless one does not:
    ``get_mbs`` has no default for it, over MCP either, and refuses ``None`` before the call."""
    required = {
        name: [parameter for parameter, item in documented(name).items() if item.get("required")]
        for name in DOCUMENTS
    }
    assert required == {"comtrade": ["series_type"], "public": []}
    keyed = inspect.signature(tasks.get_mbs).parameters["series_type"]
    keyless = inspect.signature(tasks.get_mbs_preview).parameters["series_type"]
    assert (keyed.default, keyless.default) == (inspect.Parameter.empty, None)
    assert keyed.kind is keyless.kind is inspect.Parameter.KEYWORD_ONLY
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_mbs(series_type=None, **US_AND_JP_2022)  # type: ignore[arg-type]
    assert str(info.value) == (
        "get_mbs needs series_type, which UN Comtrade's data/v1/getMBS requires. Nothing was "
        "sent. get_mbs_preview (over MCP, the tool comtrade_get_mbs_preview) takes a query "
        "without it."
    )
    text = await mcp_call_text(server, "comtrade_get_mbs", US_AND_JP_2022)
    assert text.startswith("error: InvalidRequestError: ")
    assert "series_type" in text
    assert not respx_mock.calls


# What is sent.


def test_the_wrappers_and_the_tasks_take_the_parameters_of_the_documents() -> None:
    """Both documents list the same query parameters in the same order, already in snake case,
    and no path parameter. The wrappers and the tasks take each but ``format``, which stays
    upstream's default, ``json`` (https://github.com/xippios/sdk-comtrade/issues/45)."""
    keyed, keyless = (documented(name) for name in DOCUMENTS)
    assert list(keyed) == list(keyless)
    assert {item["in"] for item in (*keyed.values(), *keyless.values())} == {"query"}
    assert {item["format"]["schema"]["default"] for item in (keyed, keyless)} == {"json"}
    taken = [name for name in keyed if name != "format"]
    for function in (api.get_mbs, api.public.get_mbs, tasks.get_mbs, tasks.get_mbs_preview):
        assert list(inspect.signature(function).parameters) == taken


@pytest.mark.parametrize("name", DOCUMENTS)
def test_the_values_taken_are_those_of_the_documents(name: str) -> None:
    """The three lists of ``params`` are the enums of both documents, whose orders differ."""
    held = {
        "series_type": params.MBS_SERIES_TYPES,
        "period_type": params.MBS_PERIOD_TYPES,
        "table_type": params.MBS_TABLE_TYPES,
    }
    enums = {
        parameter: sorted(item["schema"]["enum"])
        for parameter, item in documented(name).items()
        if "enum" in item["schema"] and parameter != "format"
    }
    assert enums == {parameter: sorted(listed) for parameter, listed in held.items()}


THIRTEEN_YEARS = [str(year) for year in range(2010, 2023)]
THIRTEEN_MONTHS = [*(str(month) for month in range(202101, 202113)), "202201"]


@BOTH_ANSWERS
@pytest.mark.parametrize(
    ("arguments", "sent"),
    [
        ({"series_type": "T35.A.V.$"}, "T35.A.V.$"),
        ({"series_type": "T35.Q.V.$"}, "T35.Q.V.$"),
        ({"series_type": "T35.M.V.$"}, "T35.M.V.$"),
        ({"series_type": "T38.A.CF."}, "T38.A.CF."),
        ({"series_type": "T38.Q.CF."}, "T38.Q.CF."),
        ({"series_type": "T38.M.CF."}, "T38.M.CF."),
        ({"period_type": "A"}, "A"),
        ({"period_type": "Q"}, "Q"),
        ({"period_type": "M"}, "M"),
        ({"table_type": "T35"}, "T35"),
        ({"table_type": "T38"}, "T38"),
        ({"year": [2021, "2022"]}, "2021,2022"),
        ({"year": THIRTEEN_YEARS}, ",".join(THIRTEEN_YEARS)),
        ({"country_code": 842}, "842"),
        ({"country_code": "99999"}, "99999"),
        ({"period": "2022"}, "2022"),
        ({"period": "202206"}, "202206"),
        ({"period": THIRTEEN_MONTHS}, ",".join(THIRTEEN_MONTHS)),
    ],
    ids=lambda value: next(iter(value)) if isinstance(value, dict) else value[:9],
)
def test_the_arguments_are_sent_as_upstream_takes_them(
    replay_fixture: ReplayFixture,
    respx_mock: respx.MockRouter,
    task: str,
    wrapper: str,
    path: str,
    arguments: dict[str, Any],
    sent: str,
) -> None:
    """Every value that the documents list, a list joined, and what no document rules out: a
    thirteenth year or month, since no document of ``getMBS`` names a limit, a country that no
    list of the package's holds, since none lists the countries of the MBS, and a frequency, a
    table or a period of another series than the annual ``T35`` beside it. One request.

    NOT RECORDED at these parameters: the recorded answer for ``T35`` is replayed at its path,
    and the test asserts only what was sent (conventions §10, kind 3).
    """
    route = replay_fixture(wrapper, "us_and_jp_2022_t35")
    result = getattr(tasks, task)(**{**T35, **arguments})
    assert paths(respx_mock) == [path]
    [(name, given)] = arguments.items()
    assert sent_query(route) == {**params.joined(T35), name: sent}
    assert result.meta.request[name] == given


@BOTH_TASKS
def test_a_task_states_the_attempts_of_its_one_request(task: str) -> None:
    """The description, which an MCP client reads: one request, its retries counted, and the
    keyless task says that it sends no key."""
    description, _, _ = (inspect.getdoc(getattr(tasks, task)) or "").partition("\n\nArgs:")
    words = " ".join(description.split())
    assert f"at most {config.retry.max_attempts} attempts" in words
    assert ("Keyless:" in words) is (task == "get_mbs_preview")


# The checks, each before the call.

SERIES_LISTED = (
    "Ask for 'T35.A.V.$', 'T35.Q.V.$', 'T35.M.V.$', 'T38.A.CF.', 'T38.Q.CF.' or 'T38.M.CF.'."
)


@BOTH_TASKS
@pytest.mark.parametrize(
    ("argument", "value", "instead"),
    [
        ("series_type", "T35.A.V", SERIES_LISTED),
        ("series_type", ["T35.A.V.$", "T38.A.CF."], SERIES_LISTED),
        ("period_type", "W", "Ask for 'A', 'Q' or 'M'."),
        ("table_type", "T36", "Ask for 'T35' or 'T38'."),
    ],
    ids=["series_type", "series_types", "period_type", "table_type"],
)
def test_a_value_the_documents_do_not_list_is_refused_before_the_call(
    respx_mock: respx.MockRouter, task: str, argument: str, value: Any, instead: str
) -> None:
    """The documents' enums back the refusal, one value a call; no recording shows what upstream
    answers to another."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**{**T35, argument: value})
    assert str(info.value) == (
        f"{argument} {value!r} is not one that UN Comtrade's getMBS lists. Nothing was sent. "
        f"{instead}"
    )
    assert not respx_mock.calls


NO_YEAR = "is not a year of four digits (YYYY, e.g. '2022')"
NO_PERIOD = "is neither a year (YYYY, e.g. '2023') nor a month (YYYYMM, e.g. '202305')"


@BOTH_TASKS
@pytest.mark.parametrize(
    ("arguments", "first"),
    [
        ({"year": "22"}, f"year '22' {NO_YEAR}"),
        ({"year": ["2022", "202206"]}, f"year '202206' {NO_YEAR}"),
        ({"year": True}, f"year True {NO_YEAR}"),
        ({"year": "2021,2022"},
         'year takes several codes as a list, ["2021", "2022"], not a text with commas, '
         "'2021,2022'"),
        ({"country_code": "USA"},
         "country_code 'USA' is not a country's number, e.g. '842' for the United States"),
        ({"country_code": True},
         "country_code True is not a country's number, e.g. '842' for the United States"),
        ({"country_code": "842,392"},
         'country_code takes several codes as a list, ["842", "392"], not a text with commas, '
         "'842,392'"),
        ({"period": "202252"}, f"period '202252' {NO_PERIOD}"),
        ({"period": "2022Q2"}, f"period '2022Q2' {NO_PERIOD}"),
    ],
    ids=[
        "year", "month-as-year", "year-bool", "years-as-text", "country", "country-bool",
        "countries-as-text", "period-of-an-annual-row", "quarter",
    ],
)  # fmt: skip
def test_a_value_of_another_shape_is_refused_before_the_call(
    respx_mock: respx.MockRouter, task: str, arguments: dict[str, Any], first: str
) -> None:
    """By the shape the documents word: a year of four digits, a period that is a year or a
    month, and a country by its code, a number on every row. ``202252``, which an annual row
    prints as its ``period``, is no month; no recording shows what upstream answers to it."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**{**T35, **arguments})
    assert str(info.value) == f"{first}. Nothing was sent."
    assert not respx_mock.calls


# The size of an answer, and the tools.


def test_an_answer_of_the_most_records_a_call_serves_may_be_cut(
    replay_fixture: ReplayFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The document of ``data/v1/getMBS`` offers no count, and a free key is served at most
    100,000 records a call, so an answer that reaches ``RECORD_LIMIT`` carries a note that the
    query may hold more, as one of ``get_suv`` does. The keyless answer carries none, since no
    recording shows how many records it serves.

    The limit of 4 records is an input of the test, not an answer from UN Comtrade.
    """
    monkeypatch.setattr(tasks, "RECORD_LIMIT", 4)
    replay_fixture("get_mbs", "us_and_jp_2022_t35")
    replay_fixture("public_get_mbs", "us_and_jp_2022_t35")
    result = tasks.get_mbs(**T35)
    assert result.meta.total is None
    assert result.meta.notes == [
        "UN Comtrade returned 4 records, the most it serves in one call: the query may hold "
        "more, cut without a word, and no count of UN Comtrade's tells how many."
    ]
    assert tasks.get_mbs_preview(**T35).meta.notes == []


@pytest.mark.anyio
@BOTH_ANSWERS
async def test_the_tool_answers_the_series(
    replay_fixture: ReplayFixture, task: str, wrapper: str, path: str
) -> None:
    """The values as JSON numbers and the date in ISO 8601."""
    replay_fixture(wrapper, "us_and_jp_2022_t35")
    answered = await mcp_call(server, f"comtrade_{task}", T35)
    assert [row["value"] for row in answered["data"]] == [
        3242529.8591, 2065156.9714, 897017.1184, 746720.4312,
    ]  # fmt: skip
    assert {row["period_in_date"] for row in answered["data"]} == {"2022-01-01"}
    assert f"/{answered['meta']['endpoint']}" == path
