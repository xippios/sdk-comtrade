"""Replay tests on recorded fixtures, at least one per task (conventions §10).

``/add-endpoint`` and ``/record-fixture`` add them. The checks of this package's own sit
among them: those on the task docstrings and the adapters' source first, those on the
packaged lists after the checks of the arguments.
"""

import argparse
import dataclasses
import importlib
import inspect
import json
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from mcp.client import Client
from pydantic import ValidationError as PydanticValidationError
from xippios.core import (
    Answer,
    AsyncClient,
    AuthError,
    EnvVar,
    InvalidRequestError,
    MemoryCache,
    NotFoundError,
    PackagedList,
    QueryTooLarge,
    RateLimitError,
    ResultCap,
    RetryPolicy,
    UnknownCode,
    UpstreamError,
    UpstreamModel,
    ValidationError,
)
from xippios.core.mcp import ToolSet, build_parser, build_server, cap_result, main
from xippios.core.testing import (
    ReplayFixture,
    assert_projection,
    assert_time_between,
    load_fixture,
    mcp_call,
    mcp_call_text,
    recorded_query,
    response_from_fixture,
    sent_query,
    sent_urls,
)

from xippios.comtrade import api, params, tasks
from xippios.comtrade._client import (
    API_KEY_ENV,
    BASE_URL,
    CACHE_LIFETIMES,
    ENV_VARS,
    RATE_LIMIT,
    READ_TIMEOUT,
    _quota_reset,
    auth,
    classify,
    config,
    policy,
)
from xippios.comtrade.api.get import UPSTREAM_NAMES
from xippios.comtrade.errors import MAX_PERIODS, MCP_SERIES_PERIODS, NARROW, RECORD_LIMIT, SERIES
from xippios.comtrade.mcp import build, run, server
from xippios.comtrade.models import (
    BilateralData,
    BilateralDataRecord,
    BilateralDataResponse,
    Commodity,
    ComtradeRelease,
    CountryAreaCodeIso,
    DataAvailability,
    DataAvailabilityTariffline,
    DataAvailabilityTarifflineResponse,
    LiveUpdateRecord,
    MetadataDataset,
    MetadataNote,
    PartnerArea,
    ReferenceCode,
    Reporter,
    TradeBalanceRecord,
    TradeDataItem,
    TradeDataRecord,
    TradeDataTarifflineRecord,
    WorldShare,
)
from xippios.comtrade.params import (
    CL_CODES_FROM_SPEC,
    PACKAGE,
    PACKAGED_LISTS,
    PACKAGED_TABLES,
    RECENT,
    TOOLS_FLOW_CODES,
    calls_of,
    classification_files,
    validate_bilateral_data,
    validate_get,
    validate_trade_balance,
    validate_world_share,
)

TASKS = [getattr(tasks, name) for name in tasks.__all__]

UPSTREAM = Path(__file__).resolve().parents[1] / "docs" / "upstream"

GET = Path(__file__).resolve().parent / "fixtures" / "get"
"""The recorded ``data/v1/get`` answers."""

RECORDED_COUNT: dict[str, Any] = {
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": "TOTAL",
    "flow_code": "X",
}
"""The query of the recorded counts of ``count_cl_code_*.json`` and ``count_rate_limited.json``.

A test that replays one of them sends this query, so that its replay answers the request
it was recorded for (conventions §10).
"""

COUNT_ONLY = ["countOnly"]
"""``match_params`` of a count fixture: a count and a data call share one path.

A route cannot require ``countOnly`` to be absent, so a test mounts the count fixture
first; a data request, which the count route does not match, reaches the data fixture
mounted after it (``xippios.core.testing.replay.mount_fixture``).
"""


@pytest.mark.parametrize("task", TASKS, ids=tasks.__all__)
def test_every_parameter_is_explained(task: object) -> None:
    doc = inspect.getdoc(task) or ""
    for name in inspect.signature(task).parameters:  # type: ignore[arg-type]
        assert f"    {name}: " in doc, name


def test_the_adapters_name_no_task() -> None:
    """mcp.py and http.py name no task (sdk-core ADR-0001); the family check covers the rest."""
    package_dir = Path(tasks.__file__).parent
    sources = {
        adapter: (package_dir / adapter).read_text(encoding="utf-8")
        for adapter in ("mcp.py", "http.py")
    }
    for name in tasks.__all__:
        for adapter, source in sources.items():
            assert name not in source, f"{adapter} names {name}"


def test_the_key_is_the_one_variable_and_the_tool_set_takes_what_tasks_declares() -> None:
    """The key's variable, and the caps and instructions that ``tasks.py`` declares.

    Conventions §7 and §8: the key is the one variable the package reads, a secret the
    data operations need. Core's family check holds the rest of the package contract
    (sdk-core ADR-0063, decision 8); what stays here is the package's own declaration.
    """
    assert (EnvVar(API_KEY_ENV, secret=True, required=True),) == ENV_VARS
    tools = build()
    assert isinstance(tools, ToolSet)
    assert tools.read_only is True
    assert dict(tools.caps) == dict(tasks.MCP_CAPS)
    assert tools.instructions == tasks.MCP_INSTRUCTIONS
    assert "comtrade_list_" in tasks.MCP_INSTRUCTIONS


SERVED = [
    "count_data", "get_bilateral_data", "get_comtrade_releases", "get_data",
    "get_data_availability", "get_data_availability_preview", "get_data_preview",
    "get_live_update", "get_mbs", "get_mbs_preview", "get_metadata", "get_metadata_preview",
    "get_suv", "get_tariffline_availability", "get_tariffline_availability_preview",
    "get_tariffline_data", "get_tariffline_data_preview", "get_trade_balance",
    "get_trade_matrix", "get_world_share",
    "list_classifications", "list_codes", "list_commodities", "list_partners", "list_reporters",
    "list_trade_data_items",
]  # fmt: skip
"""The tasks: UN Comtrade's operations that the package wraps, and the lists it packages; the
first five keyless ``_preview`` tasks, ``list_trade_data_items`` and the two keyed tasks of
tariff lines joined in 0.5.0 (https://github.com/xippios/sdk-comtrade/issues/23, #25, #27,
#24), and ``get_suv``, ``get_trade_matrix``, ``get_mbs`` and its keyless ``get_mbs_preview`` in
0.6.0 (https://github.com/xippios/sdk-comtrade/issues/43)."""

LEFT = [
    "get_bilateral_flows", "get_commodity_series", "get_mirror_flows", "get_top_partners",
    "get_world_trade",
]  # fmt: skip
"""The five tasks that fixed filters, sorted, ranked or cut for the caller, gone in 0.4.0."""


@pytest.mark.anyio
async def test_no_task_fixes_filters_sorts_ranks_or_cuts_for_the_caller() -> None:
    """Conventions §14, sentence 4: a source's task is upstream's operation, no slice of it.

    The three slices, the ranking and the commodity series left with their tools, their
    routes, their models, their validators and the resolution of an ISO alpha-3 code that
    only they took: ``get_data`` and ``get_bilateral_data`` answer the same rows with every
    argument the caller sets, and every area argument takes UN Comtrade's numeric code.
    """
    import xippios.comtrade
    from xippios.comtrade import models, params

    assert tasks.__all__ == SERVED
    gone = {
        xippios.comtrade: LEFT,
        tasks: [*LEFT, *(f"{name}_async" for name in LEFT)],
        models: ["TradeFlowRecord", "MirrorFlowRecord", "MirrorFlows"],
        params: ["SLICE_PINS", "MAX_SERIES_PERIODS", "validate_slice", "validate_mirror_flows"],
    }
    for module, names in gone.items():
        for name in names:
            assert not hasattr(module, name), f"{module.__name__}.{name}"
    for task in TASKS:
        assert not {"reporter", "partner"} & set(inspect.signature(task).parameters), task
    async with Client(server) as client:
        served = sorted(tool.name for tool in (await client.list_tools()).tools)
    assert served == [f"comtrade_{name}" for name in SERVED]


# Switzerland (reporter 757 in Reporters.json) exports to the World in 2023, all products.
CH_EXPORTS_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "HS",
    "reporter_code": "757",
    "partner_code": "0",
    "period": "2023",
    "cmd_code": "TOTAL",
    "flow_code": "X",
}


def test_count_data_sends_the_recorded_count_request(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    result = tasks.count_data(**CH_EXPORTS_2023)
    assert result.data == 32
    assert result.meta.names == {
        "freq_code": {"A": "Annual"},
        "reporter_code": {"757": "Switzerland"},
        "partner_code": {"0": "World"},
        "flow_code": {"X": "Export"},
    }, "a count names the codes it was called with"
    assert result.meta.source == "comtrade"
    assert result.meta.endpoint == "data/v1/get"
    assert result.meta.request == CH_EXPORTS_2023
    assert result.meta.published_at is None
    sent = route.calls.last.request
    assert sent.url.path == "/data/v1/get/C/A/HS"
    assert sent_query(route) == recorded_query(load_fixture(GET / "count_ch_exports_2023.json"))
    assert sent.headers["Ocp-Apim-Subscription-Key"] == "placeholder-for-fixture-replay"


def test_get_data_counts_first_then_fetches(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    counted = replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "ch_exports_2023")
    result = tasks.get_data(**CH_EXPORTS_2023)
    assert counted.call_count == 1
    assert fetched.call_count == 1
    order = [call.request.url.params.get("countOnly") for call in respx_mock.calls]
    assert order == ["true", None]
    assert sent_query(fetched) == recorded_query(load_fixture(GET / "ch_exports_2023.json"))
    assert result.meta.endpoint == "data/v1/get"
    assert result.meta.request == CH_EXPORTS_2023
    assert result.meta.published_at is None
    assert len(result.data) == 32
    total = next(
        row
        for row in result.data
        if (row.customs_code, row.mot_code, row.partner2_code) == ("C00", 0, 0)
    )
    assert total.primary_value == Decimal("419922543423.509")
    assert total.fobvalue == Decimal("419922543423.509")
    assert total.cifvalue is None
    assert total.reporter_code == 757
    assert total.partner_code == 0
    assert total.flow_code == "X"
    assert total.cmd_code == "TOTAL"
    assert total.period == "2023"
    assert total.ref_period_id == 20230101
    assert total.classification_code == "H6"
    assert total.is_original_classification is True
    assert total.is_reported is False
    assert total.is_aggregate is True
    assert total.reporter_desc is None
    assert all(isinstance(row.primary_value, Decimal) for row in result.data)
    first = result.data[0]
    assert (first.customs_code, first.mot_code) == ("C03", 9100)
    assert first.qty == Decimal("0.0")
    assert first.qty_unit_code == -1
    assert first.net_wgt is None
    assert first.gross_wgt == Decimal("0.0")
    assert first.is_net_wgt_estimated is False


def test_get_data_returns_empty_after_one_call_when_nothing_matches(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """A count of 0: the empty list, one note that says so, and no data request.

    https://github.com/xippios/sdk-usda-esr/issues/88: a list task answers no data with the
    empty list and a note; a code UN Comtrade does not have counts 0 too
    (https://github.com/xippios/sdk-comtrade/issues/32), so the note says what the answer
    rests on, and the answer names the codes the call asked for.
    """
    counted = replay_fixture("get", "count_zero_ch_1900", match_params=COUNT_ONLY)
    result = tasks.get_data(**{**CH_EXPORTS_2023, "period": "1900"})
    assert result.data == []
    assert result.meta.request["period"] == "1900"
    assert len(respx_mock.calls) == counted.call_count == 1
    assert sent_query(counted)["countOnly"] == "true"
    assert result.meta.notes == [
        "UN Comtrade counted no record for the query, so no data request was sent."
    ]
    assert result.meta.notes == [tasks.COUNTED_NONE]
    assert result.meta.names == {
        "freq_code": {"A": "Annual"},
        "reporter_code": {"757": "Switzerland"},
        "partner_code": {"0": "World"},
        "flow_code": {"X": "Export"},
    }


def test_several_codes_are_one_list_joined_as_upstream_takes_them(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Several values of one filter are a list, sent as UN Comtrade's comma-separated text.

    sdk-core ADR-0061, decision 1. ``count_zero_ch_1900.json``, Switzerland's count of 0 for
    1900, answers the count of this test's query for two reporters in 1900 at its own path, a
    recording replayed for other parameters (conventions §10, kind 3). UN Comtrade answers
    alike for every reporter, partner, product and flow of 1900, since it covers annual trade
    from 1962 (``docs/upstream/help/read-me-first-disclaimer.md``), so the call ends at its
    count, and the answer without rows names the codes it asked for, each as the caller gave
    it, and keeps the list in ``meta.request``.
    """
    disclaimer = (UPSTREAM / "help" / "read-me-first-disclaimer.md").read_text("utf-8")
    assert "It covers annual trade data from 1962 to the present year." in disclaimer
    counted = replay_fixture("get", "count_zero_ch_1900", match_params=COUNT_ONLY)
    result = tasks.get_data("C", "A", "HS", reporter_code=[757, 842], period="1900")
    query = sent_query(counted)
    assert (query["reporterCode"], query["period"]) == ("757,842", "1900")
    assert len(respx_mock.calls) == 1
    assert result.data == []
    assert result.meta.request["reporter_code"] == [757, 842]
    assert result.meta.names == {
        "freq_code": {"A": "Annual"},
        "reporter_code": {"757": "Switzerland", "842": "USA"},
    }
    assert result.meta.notes == [tasks.COUNTED_NONE]


COMMA_TEXTS: dict[str, str] = {
    "reporter_code": "757,842",
    "period": "2022,2023",
    "partner_code": "0,842",
    "partner2_code": "0,842",
    "cmd_code": "01,02",
    "flow_code": "M,X",
    "customs_code": "C00,C01",
    "mot_code": "0,1000",
    "aggregate_by": "cmdCode,period",
}
"""A comma-separated text of each argument that takes several values of one filter."""


@pytest.mark.parametrize("argument", COMMA_TEXTS)
def test_a_comma_separated_text_is_refused_before_any_request(
    respx_mock: respx.MockRouter, argument: str
) -> None:
    """A comma-separated text is no argument form (sdk-core ADR-0061, decision 1)."""
    text = COMMA_TEXTS[argument]
    assert _refused(respx_mock, **{argument: text}) == (
        f"{argument} takes several codes as a list, {json.dumps(text.split(','))}, not a text "
        f"with commas, {text!r}. Nothing was sent."
    )


@pytest.mark.parametrize("argument", COMMA_TEXTS)
def test_a_set_of_codes_is_refused_before_any_request(
    respx_mock: respx.MockRouter, argument: str
) -> None:
    """A set is no list of codes: it has no order, and ``params.joined`` joins a sequence alone.

    So the check refuses what the join would send as given (sdk-core ADR-0061, decision 1).
    """
    codes = {COMMA_TEXTS[argument].split(",")[0]}
    assert _refused(respx_mock, **{argument: codes}) == (
        f"{argument} takes one code or a list of codes, not a set, {codes!r}. Nothing was sent."
    )


@pytest.mark.anyio
async def test_the_tools_take_a_list_for_each_filter_of_several_values(
    respx_mock: respx.MockRouter,
) -> None:
    """Over MCP each such argument takes an array, and ``flow_code`` of the mirror one text."""
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    for name in ("count_data", "get_data", "get_trade_balance", "get_bilateral_data"):
        properties = tools[f"comtrade_{name}"].input_schema["properties"]
        for argument in set(COMMA_TEXTS) & set(properties):
            types = json.dumps(properties[argument])
            if (name, argument) == ("get_bilateral_data", "flow_code"):
                assert '"array"' not in types, "one flow per call"
            else:
                assert '"array"' in types, (name, argument)
    refused = await mcp_call_text(
        server, "comtrade_get_world_share", {"type_code": "C", "freq_code": "A",
                                              "reporter_code": "757,842"}
    )  # fmt: skip
    assert refused.startswith("error: InvalidRequestError: reporter_code takes several codes")
    assert not respx_mock.calls


def test_a_call_with_two_problems_is_refused_for_the_first_alone(
    respx_mock: respx.MockRouter,
) -> None:
    """One refusal names the first problem, in core's words (sdk-core ADR-0061, decision 7).

    The validators gather no list of problems and match no code of their own: core's check
    judges every packaged list (https://github.com/xippios/sdk-comtrade/issues/34).
    """
    from xippios.comtrade import params

    assert _refused(respx_mock, reporter_code="756", flow_code="XX") == REFUSED_756
    flow = _refused(respx_mock, flow_code="XX", customs_code="C16")
    assert flow.startswith("'XX' is not a flow_code")
    assert "C16" not in flow
    source = inspect.getsource(params)
    assert "difflib" not in source
    assert not re.search(r"\bproblems\b", source)
    assert not hasattr(params, "_closest")
    assert not hasattr(params, "_closest_texts")


def test_get_counts_is_count_data_with_no_alias() -> None:
    """``count_`` is the family's verb for upstream's own count (sdk-core ADR-0061, decision 3).

    By the maintainer's decision of 2026-11-26 the task takes the verb with no alias, and
    ``list_codes(param)`` keeps its name.
    """
    import xippios.comtrade

    assert xippios.comtrade.count_data is tasks.count_data
    for module in (xippios.comtrade, tasks):
        assert not hasattr(module, "get_counts")
        assert not hasattr(module, "get_counts_async")
    assert "list_codes" in tasks.__all__


KEYWORD_ONLY = {
    "list_reporters": "search",
    "list_partners": "search",
    "list_commodities": "search",
    "list_classifications": "category",
}
"""The list tasks' arguments of the package's own, keyword-only (sdk-core ADR-0061, decision 5)."""

SPEC_ORDER = [
    "reporter_code", "period", "partner_code", "partner2_code", "cmd_code", "flow_code",
    "customs_code", "mot_code",
]  # fmt: skip
"""The one order of the filters in every task, the spec's (``docs/upstream/apidocs/``)."""


def test_search_and_category_are_keyword_only() -> None:
    for name, argument in KEYWORD_ONLY.items():
        parameter = inspect.signature(getattr(tasks, name)).parameters[argument]
        assert parameter.kind is inspect.Parameter.KEYWORD_ONLY, name
    with pytest.raises(TypeError):
        tasks.list_reporters("switz")  # type: ignore[call-arg]


def test_the_keyword_arguments_stand_in_the_specs_one_order() -> None:
    """One concept at one position in every task: the filters in the spec's order, then the rest.

    The order is that of ``data/v1/get``'s parameters in ``docs/upstream/apidocs/comtrade.json``.
    The two tasks of ``getMBS`` keep that of their own document, which lists three parameters of
    the MBS before ``period`` (``tests/test_get_mbs.py``).
    """
    spec = json.loads((UPSTREAM / "apidocs" / "comtrade.json").read_text(encoding="utf-8"))
    operation = spec["paths"]["/get/{typeCode}/{freqCode}/{clCode}"]["get"]
    upstream = [UPSTREAM_NAMES[name] for name in SPEC_ORDER]
    assert upstream == [p["name"] for p in operation["parameters"] if p["name"] in upstream]
    for task in TASKS:
        keywords = [
            name
            for name, parameter in inspect.signature(task).parameters.items()
            if parameter.kind is inspect.Parameter.KEYWORD_ONLY
        ]
        if keywords[:3] == ["series_type", "year", "country_code"]:
            keywords = keywords[3:]
        shared = [name for name in keywords if name in SPEC_ORDER]
        assert shared == [name for name in SPEC_ORDER if name in shared], task
        assert keywords[: len(shared)] == shared, task


@pytest.mark.parametrize(
    ("task", "opening", "requests", "then"),
    [
        ("count_data", "One call sends", 2, "then the keyed count."),
        (
            "get_data",
            "Up to 12 periods, one call sends",
            3,
            "then the keyed count, as ``count_data``, and the keyed data.",
        ),
        ("get_trade_balance", "One call sends", 2, "then the keyed call."),
        ("get_bilateral_data", "One call sends", 2, "then the keyed call."),
    ],
    ids=["count_data", "get_data", "get_trade_balance", "get_bilateral_data"],
)
def test_a_task_of_several_requests_states_their_bound_in_its_description(
    task: str, opening: str, requests: int, then: str
) -> None:
    """A task of several requests states their bound, retries counted (conventions §8).

    The bound stands in the description, the text before ``Args:`` that an MCP client reads
    (sdk-core ADR-0061, decision 8), and counts the classification file of a product code,
    fetched without the key once per process, among the requests.
    """
    description, _, _ = (inspect.getdoc(getattr(tasks, task)) or "").partition("\n\nArgs:")
    attempts = requests * config.retry.max_attempts
    assert config.retry.max_attempts == 4
    assert (
        f"{opening} at most {requests} requests, {attempts} attempts with retries: the "
        "classification file of a product code, without the key and once per process, "
        f"{then}"
    ) in " ".join(description.split())


def test_get_data_states_the_bound_of_its_calls_past_12_periods() -> None:
    """Past 12 periods ``get_data`` sends a keyed count and a keyed data request for each 12,
    after the one file, so its description states the bound at the ceiling of Python and HTTP,
    120 periods, and at the MCP server's, 24, retries counted (conventions §4 and §8)."""
    description, _, _ = (inspect.getdoc(tasks.get_data) or "").partition("\n\nArgs:")
    most = 2 * SERIES.most // MAX_PERIODS + 1
    mcp = 2 * MCP_SERIES_PERIODS // MAX_PERIODS + 1
    attempts = config.retry.max_attempts
    assert (most, mcp, attempts) == (21, 5, 4)
    assert (
        f"Up to {SERIES.most} periods, {MCP_SERIES_PERIODS} over MCP, go in calls of "
        f"{MAX_PERIODS}, all counted before any is fetched: at most {most} requests, "
        f"{most * attempts} attempts, and {mcp}, {mcp * attempts} for {MCP_SERIES_PERIODS}."
    ) in " ".join(description.split())
    assert "``meta.total`` is the count, ``None`` past 12 periods." in " ".join(description.split())


def test_get_data_refuses_over_the_limit_before_fetching(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    counted = replay_fixture("get", "count_over_limit", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "over_limit_max_records")
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data(
            "C", "A", "HS", partner_code="0", period="2022", cmd_code="AG4", flow_code="M"
        )
    assert info.value.count == 5_006_385
    assert info.value.limit == RECORD_LIMIT == 100_000
    assert isinstance(info.value, InvalidRequestError)
    message = str(info.value)
    assert message.startswith(
        "query would return 5,006,385 records; upstream serves at most 100,000 per call. "
        "The count was sent and no data fetched. "
        "Split by period (max 12 per call), then by reporter"
    )
    assert "Nothing was sent." not in message
    assert message.endswith(
        "and check each part with count_data (over MCP, the tool comtrade_count_data)."
    )
    assert not fetched.called
    assert len(respx_mock.calls) == counted.call_count == 1
    assert "reporterCode" not in sent_query(counted)


def test_get_data_counts_first_sets_the_total_and_dates_by_the_older_read(
    replay_fixture: ReplayFixture,
) -> None:
    """Core's ``fetch_counted`` counts first, and the count is ``meta.total`` (ADR-0053).

    ``get_data`` dates its answer by the older of its two reads (conventions §4): after
    ``count_data`` the cache answers the count, so the answer is as old as that count, and
    the call sends the data request alone (https://github.com/xippios/sdk-comtrade/issues/38).
    """
    counted = replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "ch_exports_2023")
    count = tasks.count_data(**CH_EXPORTS_2023)
    result = tasks.get_data(**CH_EXPORTS_2023)
    assert result.meta.total == count.data == len(result.data) == 32
    assert result.meta.retrieved_at == count.meta.retrieved_at
    assert (counted.call_count, fetched.call_count) == (1, 1)


@pytest.mark.anyio
async def test_the_wrappers_return_cores_answer(replay_fixture: ReplayFixture) -> None:
    """Each wrapper reads by ``get_answer`` and returns its ``Answer`` (sdk-core ADR-0037)."""
    replay_fixture("get_live_update", "latest")
    replay_fixture("get_comtrade_releases", "calendar")
    for answer in (await api.get_live_update(), await api.get_comtrade_releases()):
        assert isinstance(answer, Answer)
        assert answer.retrieved_at.tzinfo is UTC
        assert answer.payload.data
    assert tasks.get_live_update().meta.retrieved_at.tzinfo is UTC


def test_every_answer_names_the_codes_of_its_rows(replay_fixture: ReplayFixture) -> None:
    """Each record's code fields declare their packaged list (sdk-core ADR-0067, decision 6).

    So ``meta.names`` names every reporter, partner, customs, transport, supply, unit and
    frequency code of the rows, and a code the list lacks is said in ``meta.notes``: the
    aggregated partner, ``-2``, which no packaged table holds.
    """
    replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    replay_fixture("get", "ch_exports_2023")
    answer = tasks.get_data(**CH_EXPORTS_2023)
    names = answer.meta.names
    assert names["reporter_code"] == {"757": "Switzerland"}
    assert names["partner_code"] == names["partner2_code"] == {"0": "World"}
    assert names["freq_code"] == {"A": "Annual"}
    assert names["flow_code"] == {"X": "Export"}
    assert names["customs_code"]["C00"] == "TOTAL customs procedure codes"
    assert names["mot_code"]["9100"] == "Pipelines and cables"
    assert names["mos_code"] == {"0": "All Modes of Supply"}
    assert names["qty_unit_code"] == {"-1": "Not available or not specified or no quantity."}
    assert answer.meta.notes == []
    assert not {"cmd_code", "type_code", "classification_code"} & set(names)
    replay_fixture("get_live_update", "latest")
    live = tasks.get_live_update()
    assert live.meta.names["reporter_code"]["234"] == "Faroe Isds", "a text code, named"
    replay_fixture("get", "count_aggregate_by_partner_code_cmd_code", match_params=COUNT_ONLY)
    replay_fixture("get", "ch_exports_2023_ag2_aggregate_by_partner_code_cmd_code")
    aggregated = tasks.get_data(**AG2, aggregate_by=["partnerCode", "cmdCode"])
    assert "-2" not in aggregated.meta.names.get("partner_code", {})
    assert any("partner_code -2" in note for note in aggregated.meta.notes)


@pytest.mark.anyio
async def test_a_code_that_is_not_a_reporter_counts_zero_upstream(
    replay_fixture: ReplayFixture,
) -> None:
    """Layer 1: 756 is Switzerland's ISO numeric code, not a reporter; upstream counts 0."""
    replay_fixture("get", "count_not_a_reporter_756", match_params=COUNT_ONLY)
    response = (await api.get_count_only(
        "C", "A", "HS", reporter_code="756", period="2023", partner_code="0", cmd_code="TOTAL",
        flow_code="X",
    )).payload  # fmt: skip
    assert (response.count, response.error) == (0, "")


def _day(name: str) -> str:
    """The day the packaged list ``name`` was fetched, as ``UnknownCode`` names it."""
    return f"{PackagedList.load(PACKAGE, name).fetched:%Y-%m-%d}"


REFUSED_756 = (
    f"756 is not a reporter_code in the packaged Reporters list (fetched {_day('Reporters')}). "
    "Nothing was sent. "
    "Did you mean 757 (Switzerland)? UN Comtrade answers a code it does not have with count "
    "0, so the package refuses it before the call. list_reporters lists every code (over "
    "MCP, the tool comtrade_list_reporters). If upstream added it since, the packaged list is "
    "out of date."
)
"""``UnknownCode``'s message for reporter 756 (conventions §5): core's text, comtrade's hint.

Core's check of the table's integer codes names the integer, and says that nothing was sent
after the first sentence (sdk-core ADR-0045, amendment 2026-11-24). The list task is named
with its tool (conventions §8), and the last sentence names no command an agent cannot run.
"""


def _unknown(respx_mock: respx.MockRouter, **overrides: object) -> UnknownCode:
    with pytest.raises(UnknownCode) as info:
        tasks.get_data(**{**CH_EXPORTS_2023, **overrides})
    assert not respx_mock.calls, "refused before any call"
    assert isinstance(info.value, InvalidRequestError)
    return info.value


def test_a_code_that_is_not_a_reporter_is_refused_naming_the_reporter(
    respx_mock: respx.MockRouter,
) -> None:
    """The task refuses 756 before the call: Reporters.json has Switzerland as 757."""
    refused = _unknown(respx_mock, reporter_code=["757", "756"])
    assert str(refused) == REFUSED_756
    assert (refused.param, refused.value, refused.list_name) == (
        "reporter_code",
        756,
        "Reporters",
    )
    assert refused.fetched == PackagedList.load(PACKAGE, "Reporters").fetched
    assert refused.closest == ((757, "Switzerland"),)
    assert refused.source == "comtrade"


def test_unknown_partner_codes_are_refused(respx_mock: respx.MockRouter) -> None:
    unknown = _unknown(respx_mock, partner_code=[0, 9999])
    assert (unknown.param, unknown.value, unknown.list_name) == (
        "partner_code",
        9999,
        "partnerAreas",
    )
    assert str(unknown).startswith(
        "9999 is not a partner_code in the packaged partnerAreas list "
        f"(fetched {_day('partnerAreas')}). Nothing was sent."
    )
    assert "list_partners lists every code (over MCP, the tool comtrade_list_partners)." in str(
        unknown
    )
    reporter_only = _unknown(respx_mock, partner2_code="97")
    assert (reporter_only.param, reporter_only.closest) == ("partner2_code", ())
    assert "97 (European Union) is a reporter code only." in str(reporter_only)


def test_world_is_a_partner_not_a_reporter(respx_mock: respx.MockRouter) -> None:
    refused = _unknown(respx_mock, reporter_code="0")
    assert str(refused).startswith("0 is not a reporter_code in the packaged Reporters list")
    assert "0 (World) is a partner code only." in str(refused), "the integer, as it is refused"
    assert "'0'" not in str(refused)


def test_an_area_code_is_checked_as_upstream_writes_it(respx_mock: respx.MockRouter) -> None:
    """A member whose text is not its integer's own is no code of the tables.

    ``int`` reads ``0757`` and ``757`` in digits outside ASCII as 757, while the task sends
    the text as given, and upstream counts 0 for a code it does not have. So the check
    takes such a member as its text, which the table lacks, and names the code to write.
    """
    for given in ["0757", "\uff17\uff15\uff17", "\u0667\u0665\u0667"]:
        refused = _unknown(respx_mock, reporter_code=["842", given])
        assert refused.value == given
        assert str(refused).startswith(
            f"{given!r} is not a reporter_code in the packaged Reporters list"
        )
        assert "UN Comtrade writes this code 757, in the digits 0 to 9 without a leading zero." in (
            str(refused)
        )
    world = _unknown(respx_mock, partner_code="00")
    assert "UN Comtrade writes this code 0, in the digits 0 to 9" in str(world)


@pytest.mark.anyio
async def test_a_refusal_that_names_another_task_names_a_served_tool(
    respx_mock: respx.MockRouter,
) -> None:
    """Conventions §8: each task a refusal points to is named with its MCP tool.

    The refusals of this package that name a task to call instead or the list task that
    lists the codes name its tool as ``(over MCP, the tool comtrade_<task>)``, a tool the
    server lists, after the task or the clause it ends.
    """
    refusals = [
        str(QueryTooLarge(200_000, limit=RECORD_LIMIT, narrow=NARROW)),
        str(_unknown(respx_mock, reporter_code="756")),
        str(_unknown(respx_mock, partner_code="9999")),
        str(_unknown(respx_mock, customs_code="C16")),
    ]
    async with Client(server) as client:
        served = {tool.name for tool in (await client.list_tools()).tools}
    for refusal in refusals:
        tools = re.findall(r"\(over MCP, the tool (\w+)\)", refusal)
        assert tools, refusal
        for tool in tools:
            assert tool in served
            assert re.search(rf"\b{tool.removeprefix('comtrade_')}\b", refusal), refusal
    assert not respx_mock.calls


def test_every_code_of_an_area_list_is_checked() -> None:
    """Each code of a list is checked; the first one the table lacks is refused alone.

    A code is UN Comtrade's integer or its digits, and the list stands in the answer as the
    caller gave it; a text that is no number is refused by core's check in its own words.
    """
    checked = validate_get(
        "C", "A", "HS", reporter_code=["757", 842, "276", 156], partner_code=[0, "276", 756],
        partner2_code="0",
    )  # fmt: skip
    assert checked["reporter_code"] == ["757", 842, "276", 156]
    assert checked["partner_code"] == [0, "276", 756]
    with pytest.raises(UnknownCode) as info:
        validate_get("C", "A", "HS", reporter_code=[757, 999, 842, 1000])
    assert info.value.value == 999
    assert "1000" not in str(info.value)
    with pytest.raises(InvalidRequestError) as refused:
        validate_get("C", "A", "HS", reporter_code="757 ")
    assert not isinstance(refused.value, UnknownCode)
    assert str(refused.value).startswith("'757 ' is not an integer code: reporter_code takes")


@pytest.mark.anyio
async def test_unknown_reporter_is_an_empty_answer_upstream(replay_fixture: ReplayFixture) -> None:
    """Layer 1: reporterCode 999 answers HTTP 200 with count 0 and no rows, not an error."""
    route = replay_fixture("get", "unknown_reporter")
    response = (await api.get(
        "C", "A", "HS", reporter_code="999", period="2023", partner_code="0", cmd_code="TOTAL",
        flow_code="X",
    )).payload  # fmt: skip
    assert (response.count, response.data, response.error) == (0, [], "")
    assert sent_query(route) == recorded_query(load_fixture(GET / "unknown_reporter.json"))


def test_invalid_key_is_an_auth_error(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "invalid_key", match_params=COUNT_ONLY)
    with pytest.raises(AuthError) as info:
        tasks.count_data(**CH_EXPORTS_2023)
    assert info.value.status == 401
    assert "invalid subscription key" in str(info.value)


@pytest.mark.anyio
async def test_max_records_caps_the_rows(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get", "over_limit_max_records")
    response = (await api.get(
        "C", "A", "HS", period="2022", partner_code="0", cmd_code="AG4", flow_code="M",
        max_records=5,
    )).payload  # fmt: skip
    assert response.count == 5
    assert len(response.data) == 5
    assert sent_query(route)["maxRecords"] == "5"
    assert sent_query(route) == recorded_query(load_fixture(GET / "over_limit_max_records.json"))


@pytest.mark.anyio
async def test_wildcard_product_codes_are_counted_upstream(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "count_cmd_code_wildcard", match_params=COUNT_ONLY)
    response = (await api.get_count_only(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="0", cmd_code="27??",
        flow_code="X",
    )).payload  # fmt: skip
    assert response.count == 113


def test_wildcards_pass_validation() -> None:
    """The check by shape takes ``27??``; the task's check of the file follows it.

    ``HS.json`` is not recorded, being about 2 MB; the tests over ``B4.json`` below show the
    task judging a wildcard by its file (https://github.com/xippios/sdk-comtrade/issues/32).
    """
    assert validate_get("C", "A", "HS", cmd_code="27??")["cmd_code"] == "27??"


@pytest.mark.anyio
async def test_upstream_period_limit_is_an_invalid_request(replay_fixture: ReplayFixture) -> None:
    """Layer 1, past the task's own check: upstream refuses a 13th period with HTTP 400."""
    replay_fixture("get", "count_13_periods", match_params=COUNT_ONLY)
    with pytest.raises(InvalidRequestError, match="Maximum number of periods is 12"):
        await api.get_count_only(
            "C", "A", "HS", reporter_code="757", period=",".join(map(str, range(2010, 2023))),
            partner_code="0", cmd_code="TOTAL", flow_code="X",
        )  # fmt: skip


@pytest.mark.anyio
async def test_upstream_parameter_refusal_names_the_parameter(
    replay_fixture: ReplayFixture,
) -> None:
    """``BE5`` is in the spec's clCode enum, but upstream refuses it (HTTP 400)."""
    replay_fixture("get", "count_cl_code_be5", match_params=COUNT_ONLY)
    with pytest.raises(InvalidRequestError) as info:
        await api.get_count_only("C", "A", "BE5", **RECORDED_COUNT)
    assert "Invalid parameter value" in str(info.value)
    assert "The field clCode is invalid" in str(info.value)


@pytest.mark.anyio
async def test_mif_is_accepted_upstream(replay_fixture: ReplayFixture) -> None:
    """The spec lists MIF, tradeRegimes.json does not; upstream answers 200, so it is packaged."""
    replay_fixture("get", "count_flow_code_mif", match_params=COUNT_ONLY)
    response = (await api.get_count_only(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="0", cmd_code="TOTAL",
        flow_code="MIF",
    )).payload  # fmt: skip
    assert (response.count, response.error) == (0, "")


def _rows(fixtures_dir: Path, case: str) -> list[dict[str, Any]]:
    """The raw ``data`` rows of a recorded ``data/v1/get`` answer."""
    fixture = load_fixture(fixtures_dir / "get" / f"{case}.json")
    rows: list[dict[str, Any]] = json.loads(fixture.response.body)["data"]
    return rows


def _records(fixtures_dir: Path, case: str) -> list[TradeDataRecord]:
    return [TradeDataRecord.model_validate(row) for row in _rows(fixtures_dir, case)]


TOTAL_ROW = ("C00", 0, 0)
"""customs_code, mot_code, partner2_code of the total row."""


def test_flow_code_xif_is_accepted_upstream(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get", "count_flow_code_xif", match_params=COUNT_ONLY)
    assert tasks.count_data(**{**CH_EXPORTS_2023, "flow_code": "XIF"}).data == 0
    assert sent_query(route) == recorded_query(load_fixture(GET / "count_flow_code_xif.json"))


def test_breakdown_mode_classic_returns_the_total_row_only(replay_fixture: ReplayFixture) -> None:
    counted = replay_fixture("get", "count_breakdown_mode_classic", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "ch_exports_2023_breakdown_mode_classic")
    result = tasks.get_data(**CH_EXPORTS_2023, breakdown_mode="classic")
    assert sent_query(counted) == recorded_query(
        load_fixture(GET / "count_breakdown_mode_classic.json")
    )
    assert sent_query(fetched) == recorded_query(
        load_fixture(GET / "ch_exports_2023_breakdown_mode_classic.json")
    )
    [row] = result.data
    assert (row.customs_code, row.mot_code, row.partner2_code) == TOTAL_ROW
    assert row.primary_value == Decimal("419922543423.509")


def test_breakdown_mode_plus_is_upstreams_default(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``plus`` counts 32 like the omitted parameter, and returns the same rows."""
    replay_fixture("get", "count_breakdown_mode_plus", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "ch_exports_2023_breakdown_mode_plus")
    result = tasks.get_data(**CH_EXPORTS_2023, breakdown_mode="plus")
    assert sent_query(fetched) == recorded_query(
        load_fixture(GET / "ch_exports_2023_breakdown_mode_plus.json")
    )
    assert len(result.data) == 32
    plus = _rows(fixtures_dir, "ch_exports_2023_breakdown_mode_plus")
    assert plus == _rows(fixtures_dir, "ch_exports_2023")


def test_pinning_the_totals_returns_one_row(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """partner2Code 0, customsCode C00 and motCode 0: one row, the same as ``classic``."""
    replay_fixture("get", "count_ch_exports_2023_totals", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "ch_exports_2023_totals")
    result = tasks.get_data(**CH_EXPORTS_2023, partner2_code="0", customs_code="C00", mot_code="0")
    assert sent_query(fetched) == recorded_query(load_fixture(GET / "ch_exports_2023_totals.json"))
    [row] = result.data
    assert (row.customs_code, row.mot_code, row.partner2_code) == TOTAL_ROW
    assert _rows(fixtures_dir, "ch_exports_2023_totals") == _rows(
        fixtures_dir, "ch_exports_2023_breakdown_mode_classic"
    )


def test_partner2_code_0_counts_what_omitting_it_counts(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    replay_fixture("get", "count_partner2_code_0", match_params=COUNT_ONLY)
    assert tasks.count_data(**CH_EXPORTS_2023, partner2_code="0").data == 32
    assert {row["partner2Code"] for row in _rows(fixtures_dir, "ch_exports_2023")} == {0}


AG2 = {**CH_EXPORTS_2023, "cmd_code": "AG2"}


def test_ag2_counts_every_chapter_and_breakdown(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "count_ch_exports_2023_ag2", match_params=COUNT_ONLY)
    assert tasks.count_data(**AG2).data == 1338


@pytest.mark.parametrize(
    ("aggregate_by", "case", "partner_code"),
    [
        ("cmdCode", "aggregate_by_cmd_code", 0),
        (["partnerCode", "cmdCode"], "aggregate_by_partner_code_cmd_code", -2),
    ],
    ids=["cmdCode", "partnerCode-cmdCode"],
)
def test_aggregate_by_collapses_the_named_parameters_into_minus_2(
    replay_fixture: ReplayFixture, aggregate_by: str | list[str], case: str, partner_code: int
) -> None:
    """Over the 1,338 AG2 records: one row per remaining breakdown; the count matches."""
    replay_fixture("get", f"count_{case}", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", f"ch_exports_2023_ag2_{case}")
    assert tasks.count_data(**AG2, aggregate_by=aggregate_by).data == 32
    result = tasks.get_data(**AG2, aggregate_by=aggregate_by)
    assert sent_query(fetched) == recorded_query(
        load_fixture(GET / f"ch_exports_2023_ag2_{case}.json")
    )
    assert len(result.data) == 32
    assert {row.cmd_code for row in result.data} == {"-2"}
    assert {row.partner_code for row in result.data} == {partner_code}
    assert {row.classification_code for row in result.data} == {"GG"}
    assert {(row.aggr_level, row.is_leaf, row.cmd_desc) for row in result.data} == {
        (None, None, None)
    }
    total = next(
        row for row in result.data
        if (row.customs_code, row.mot_code, row.partner2_code) == TOTAL_ROW
    )  # fmt: skip
    assert total.primary_value == Decimal("419922543423.5139")


@pytest.mark.anyio
async def test_include_desc_fills_the_descriptions(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get", "ch_exports_2023_include_desc")
    response = (await api.get(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="0", cmd_code="TOTAL",
        flow_code="X", include_desc=True,
    )).payload  # fmt: skip
    assert sent_query(route) == recorded_query(
        load_fixture(GET / "ch_exports_2023_include_desc.json")
    )
    total = next(
        row for row in response.data
        if (row.customs_code, row.mot_code, row.partner2_code) == TOTAL_ROW
    )  # fmt: skip
    assert (total.reporter_iso, total.reporter_desc) == ("CHE", "Switzerland")
    assert (total.partner_iso, total.partner_desc) == ("W00", "World")
    assert (total.partner2_iso, total.partner2_desc) == ("W00", "World")
    assert (total.flow_desc, total.cmd_desc) == ("Export", "All Commodities")
    assert (total.customs_desc, total.mot_desc) == ("TOTAL CPC", "TOTAL MOT")
    assert (total.qty_unit_abbr, total.alt_qty_unit_abbr) == ("N/A", "N/A")
    assert (total.aggr_level, total.is_leaf) == (0, False)
    assert all(row.reporter_desc == "Switzerland" for row in response.data)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("cmd_code", "case", "count"),
    [("999999", "count_cmd_code_999999", 10), ("999998", "count_cmd_code_absent", 0)],
)
async def test_product_codes_upstream_does_not_have_count_zero(
    replay_fixture: ReplayFixture, cmd_code: str, case: str, count: int
) -> None:
    """Layer 1: 999999 is HS's "Commodities not specified according to kind", 999998 none.

    ``HS.json`` holds 999999 and not 999998, so the tasks refuse a code that its
    classification file lacks after the file and before the keyed call, as the tests over
    ``B4.json`` show (https://github.com/xippios/sdk-comtrade/issues/32).
    """
    replay_fixture("get", case, match_params=COUNT_ONLY)
    query = {**CH_EXPORTS_2023, "cmd_code": cmd_code}
    assert (await api.get_count_only(**query)).payload.count == count


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("case", "overrides", "field"),
    [
        ("count_period_malformed", {"period": "2023-01"}, "period"),
        ("count_flow_code_unknown", {"flow_code": "Z"}, "flowCode"),
    ],
)
async def test_upstream_refuses_malformed_values_naming_the_field(
    replay_fixture: ReplayFixture, case: str, overrides: dict[str, str], field: str
) -> None:
    """Layer 1, past the task's own checks (which refuse both before any call)."""
    replay_fixture("get", case, match_params=COUNT_ONLY)
    query: dict[str, Any] = {
        "reporter_code": "757", "period": "2023", "partner_code": "0", "cmd_code": "TOTAL",
        "flow_code": "X", **overrides,
    }  # fmt: skip
    with pytest.raises(InvalidRequestError) as info:
        await api.get_count_only("C", "A", "HS", **query)
    assert f"Invalid parameter value (The field {field} is invalid)" in str(info.value)
    with pytest.raises(InvalidRequestError):
        validate_get("C", "A", "HS", **query)


SERVICES_2023 = {**CH_EXPORTS_2023, "type_code": "S", "cl_code": "EB10", "cmd_code": "200"}


@pytest.mark.parametrize(
    ("cl_code", "cmd_code", "case", "count"),
    [
        ("EB10", "200", "count_cl_code_eb10", 1),
        ("EB10", "TOTAL", "count_services_eb10_total", 0),
        ("EB02", "200", "count_cl_code_eb02", 1),
        ("EB10S", "S", "count_cl_code_eb10s", 0),
        ("EB", "200", "count_cl_code_eb", 0),
        ("EB", "TOTAL", "count_services_eb_total", 0),
    ],
)
@pytest.mark.anyio
async def test_services_take_their_files_total_code_not_total(
    replay_fixture: ReplayFixture, cl_code: str, cmd_code: str, case: str, count: int
) -> None:
    """Layer 1: EB10 counts its one row under 200 and none under TOTAL; combined EB none.

    Of the EBOPS files ``EB10S.json`` alone is recorded, so the task's check of a services
    code against its file stands in the test over it below.
    """
    route = replay_fixture("get", case, match_params=COUNT_ONLY)
    query = {**SERVICES_2023, "cl_code": cl_code, "cmd_code": cmd_code}
    assert (await api.get_count_only(**query)).payload.count == count
    assert route.calls.last.request.url.path == f"/data/v1/get/S/A/{cl_code}"


@pytest.mark.anyio
async def test_services_rows(replay_fixture: ReplayFixture) -> None:
    """Layer 1: ``EB10.json``, which the task's check of ``200`` reads, is not recorded."""
    replay_fixture("get", "services_ch_exports_2023_eb10")
    [row] = (await api.get(**SERVICES_2023)).payload.data
    assert (row.type_code, row.classification_code, row.cmd_code) == ("S", "EB10", "200")
    assert (row.mos_code, row.customs_code, row.mot_code, row.partner2_code) == ("0", "C00", 0, 0)
    assert row.cifvalue == row.primary_value == Decimal("165139886737.593")
    assert row.fobvalue is None
    assert row.is_reported is True


def test_mos_code_filters_on_0_and_1_and_mode_1_is_refused(fixtures_dir: Path) -> None:
    """Not in the spec: upstream filters on 0 and 1 and refuses ModeOfSupply.json's "Mode 1"."""
    answers = {}
    for case in ["eb10_mos_code_0", "eb10_mos_code_1", "eb10_mos_code_mode_1", "eb_mos_code_0"]:
        fixture = load_fixture(fixtures_dir / "get" / f"count_services_{case}.json")
        assert "mosCode=" in fixture.request.url
        body = json.loads(fixture.response.body)
        answers[case] = (fixture.response.status, body.get("count"))
    assert answers == {
        "eb10_mos_code_0": (200, 1), "eb10_mos_code_1": (200, 0),
        "eb10_mos_code_mode_1": (400, None), "eb_mos_code_0": (200, 0),
    }  # fmt: skip
    mos_code = PackagedList.load(PACKAGE, "mosCode")
    assert mos_code.note is not None
    assert mos_code.note.startswith(
        "The ids of ModeOfSupply.json with their text, of which mosCode takes '0' alone"
    )


def _refused(respx_mock: respx.MockRouter, **overrides: object) -> str:
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data(**{**CH_EXPORTS_2023, **overrides})
    assert not respx_mock.calls, "validation happens before any call"
    return str(info.value)


def test_count_data_refuses_thirteen_periods_before_any_call(respx_mock: respx.MockRouter) -> None:
    """``count_data`` keeps one call's 12 periods: upstream counts no more in one call."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data(**{**CH_EXPORTS_2023, "period": [str(y) for y in range(2010, 2023)]})
    assert not respx_mock.calls, "validation happens before any call"
    assert str(info.value) == (
        "period lists 13 periods; UN Comtrade takes at most 12 per call, so split the query "
        "by period. Nothing was sent."
    )


def test_get_data_refuses_more_periods_than_its_ceiling_before_any_call(
    respx_mock: respx.MockRouter,
) -> None:
    """120 periods in Python and over HTTP, core's ``Ceiling`` and its words: 121 are refused
    before any call, the bound without the MCP server's option, since 120 is the most."""
    months = [f"{year}{month:02d}" for year in range(2014, 2025) for month in range(1, 13)]
    message = _refused(respx_mock, freq_code="M", period=months[:121])
    assert message == (
        "121 periods asked; one call fetches at most 120 periods. Nothing was sent. Ask for "
        "fewer periods."
    )


def test_unknown_flow_code_names_the_closest_value(respx_mock: respx.MockRouter) -> None:
    """Core's check of the packaged ``flowCode`` list, its reason upstream's HTTP 400."""
    unknown = _unknown(respx_mock, flow_code=["X", "XX"])
    assert (unknown.param, unknown.value, unknown.list_name) == ("flow_code", "XX", "flowCode")
    assert str(unknown).startswith(
        f"'XX' is not a flow_code in the packaged flowCode list (fetched {_day('flowCode')}). "
        "Nothing was sent. Did you mean X (Export)? UN Comtrade refuses a flowCode it does not "
        "have with HTTP 400, so the package refuses it before the call. list_codes('flowCode') "
        "lists every code (over MCP, the tool comtrade_list_codes)."
    )


def test_flow_codes_the_spec_adds_pass_validation(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "count_flow_code_mif", match_params=COUNT_ONLY)
    assert tasks.count_data(**{**CH_EXPORTS_2023, "flow_code": "MIF"}).data == 0
    assert validate_get("C", "A", "HS", flow_code=["XIF", "mif"])["flow_code"] == ["XIF", "mif"]


def test_unknown_cl_code_names_the_closest_value(respx_mock: respx.MockRouter) -> None:
    unknown = _unknown(respx_mock, cl_code="BE5")
    assert (unknown.param, unknown.value, unknown.list_name) == ("cl_code", "BE5", "clCode")
    assert "Nothing was sent. Did you mean BE, B5" in str(unknown)


def test_malformed_product_codes_are_refused(respx_mock: respx.MockRouter) -> None:
    message = _refused(respx_mock, cmd_code=["0901", "coffee", "tea"])
    assert message == (
        "cmd_code 'coffee' is not a HS product code: use 'TOTAL', 'ALL', 'AG2', 'AG4', 'AG6' or "
        "codes made of digits, e.g. '0901' or '27??'. Nothing was sent."
    )


def test_area_codes_and_periods_are_checked_by_shape(respx_mock: respx.MockRouter) -> None:
    """An area code in core's words, a period in the package's, each the first problem."""
    area = _refused(respx_mock, reporter_code="CH", period="2023-01")
    assert area.startswith(
        "'CH' is not an integer code: reporter_code takes the integer codes of the packaged "
        "Reporters list"
    )
    assert "period" not in area, "the first problem alone"
    period = _refused(respx_mock, period="2023-01")
    assert period == (
        "period '2023-01' is neither a year (YYYY, e.g. '2023') nor a month (YYYYMM, e.g. "
        "'202305'). Nothing was sent."
    )


@pytest.mark.parametrize(
    ("cl_code", "cmd_code"),
    [
        ("HS", "TOTAL"),
        ("HS", "AG6"),
        ("HS", "ag2"),
        ("HS", ["01", "0901", "090111"]),
        ("HS", "27*"),
        ("SS", ["001X", "0011X"]),
        ("B5", "111"),
        ("EB02", "205X"),
        ("EB10", "10.1.1"),
        ("EB10S", "SC11z"),
    ],
)
def test_product_code_shapes_from_the_classification_files(
    cl_code: str, cmd_code: str | list[str]
) -> None:
    type_code = "S" if cl_code.startswith("EB") else "C"
    checked = validate_get(type_code, "A", cl_code, cmd_code=cmd_code)
    assert checked == {"type_code": type_code, "freq_code": "A", "cl_code": cl_code,
                       "cmd_code": cmd_code}  # fmt: skip


B4_COUNT: dict[str, Any] = {"type_code": "C", "freq_code": "A", "cl_code": "B4", **RECORDED_COUNT}
"""The query of ``count_cl_code_b4.json``: Switzerland's exports of BEC4's ``TOTAL`` in 2023."""

B4_FILE = "/files/v1/app/reference/B4.json"
"""The path of ``B4.json``, the classification file that ``reference/b4.json`` recorded."""

KEYED_TASKS = ["count_data", "get_data", "get_trade_balance", "get_bilateral_data"]
"""The tasks that take ``cmd_code`` and send it with the key."""


def _paths(respx_mock: respx.MockRouter) -> list[str]:
    """The path of each request the test sent, in order."""
    return [call.request.url.path for call in respx_mock.calls]


def _keyed(respx_mock: respx.MockRouter) -> list[bool]:
    """Whether each request the test sent carried the key, in order."""
    return ["Ocp-Apim-Subscription-Key" in call.request.headers for call in respx_mock.calls]


@pytest.mark.parametrize("task", KEYED_TASKS)
def test_a_product_code_that_its_classification_file_lacks_is_refused_before_the_keyed_call(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, task: str
) -> None:
    """``1111``, which ``B4.json`` lacks, is refused naming the file's closest codes.

    The recorded file is the one request, sent without the key, and the refusal says so: no
    keyed request goes out. The refusal is ``InvalidRequestError``, not core's
    ``UnknownCode``, whose text speaks of a packaged list, as sdk-faostat 0.4.0 refuses a
    code of a list it reads live (https://github.com/xippios/sdk-faostat/issues/25,
    https://github.com/xippios/sdk-comtrade/issues/32).
    """
    replay_fixture("reference", "b4")
    query = {**B4_COUNT, "cmd_code": ["52", "1111"]}
    if task == "get_trade_balance":
        del query["flow_code"]
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**query)
    assert type(info.value) is InvalidRequestError
    assert str(info.value) == (
        "cmd_code '1111' is not a code of UN Comtrade's classification file B4.json. Did you "
        "mean 111 (111 - Food and beverages, primary, mainly for industry), 11 (11 - Food and "
        "beverages, primary)? The file was asked for without the key, and nothing else was "
        "sent. list_commodities('B4') lists the codes (over MCP, the tool "
        "comtrade_list_commodities)."
    )
    assert _paths(respx_mock) == [B4_FILE]
    assert _keyed(respx_mock) == [False]


@pytest.mark.anyio
async def test_the_refusal_of_a_product_code_reaches_an_agent(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Over MCP the refusal names the tool that lists the codes; nothing keyed was sent."""
    replay_fixture("reference", "b4")
    refused = await mcp_call_text(server, "comtrade_count_data", {**B4_COUNT, "cmd_code": "1111"})
    assert refused.startswith(
        "error: InvalidRequestError: cmd_code '1111' is not a code of UN Comtrade's "
        "classification file B4.json."
    )
    assert refused.endswith("(over MCP, the tool comtrade_list_commodities).")
    assert _paths(respx_mock) == [B4_FILE]


def test_a_wildcard_passes_where_a_code_of_the_file_begins_with_it(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``52``, ``5*`` and ``52?`` stand in ``B4.json``, whose ``521`` and ``522`` begin with 52.

    The file goes without the key, once, and the count with it. NOT RECORDED:
    ``count_cl_code_b4.json``, the count of ``TOTAL``, answers the count of these codes at
    its own path, a recording replayed for other parameters; the test asserts only what was
    sent (conventions §10, kind 3).
    """
    replay_fixture("reference", "b4")
    counted = replay_fixture("get", "count_cl_code_b4", match_params=COUNT_ONLY)
    tasks.count_data(**{**B4_COUNT, "cmd_code": ["52", "5*", "52?"]})
    assert _paths(respx_mock) == [B4_FILE, "/data/v1/get/C/A/B4"]
    assert _keyed(respx_mock) == [False, True]
    assert sent_query(counted)["cmdCode"] == "52,5*,52?"


def test_a_wildcard_that_begins_no_code_of_the_file_is_refused(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``8*``: no code of ``B4.json`` begins with 8, and none is close to it to name."""
    replay_fixture("reference", "b4")
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_data(**{**B4_COUNT, "cmd_code": "8*"})
    assert str(info.value) == (
        "cmd_code '8*' matches no code of UN Comtrade's classification file B4.json: none "
        "begins with '8'. The file was asked for without the key, and nothing else was sent. "
        "list_commodities('B4') lists the codes (over MCP, the tool comtrade_list_commodities)."
    )
    assert _paths(respx_mock) == [B4_FILE]


def test_the_classification_file_is_fetched_once_per_process(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Two checks of ``B4.json``'s codes and its list read the file once, from the cache after."""
    file = replay_fixture("reference", "b4")
    for _ in range(2):
        with pytest.raises(InvalidRequestError):
            tasks.count_data(**{**B4_COUNT, "cmd_code": "1111"})
    assert len(tasks.list_commodities("B4").data) == 30
    assert file.call_count == 1
    assert _paths(respx_mock) == [B4_FILE]


def test_a_services_code_is_checked_against_its_file(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``S``, EB10S's total, stands in ``EB10S.json``; ``SC5`` does not, and is refused.

    Both answers are the recordings: the file and the count of ``S``. A text keeps its words
    as the file has them, cut short there, its leading space dropped.
    """
    replay_fixture("reference", "eb10s")
    replay_fixture("get", "count_cl_code_eb10s", match_params=COUNT_ONLY)
    services = {**SERVICES_2023, "cl_code": "EB10S"}
    assert tasks.count_data(**{**services, "cmd_code": "S"}).data == 0
    with pytest.raises(InvalidRequestError) as info:
        tasks.count_data(**{**services, "cmd_code": "SC5"})
    assert str(info.value) == (
        "cmd_code 'SC5' is not a code of UN Comtrade's classification file EB10S.json. Did you "
        "mean SC (Transport), S5 (C.5 Total services transactions between related e), SD5 "
        "(Other services)? The file was asked for without the key, and nothing else was sent. "
        "list_commodities('EB10S') lists the codes (over MCP, the tool "
        "comtrade_list_commodities)."
    )
    assert _paths(respx_mock) == ["/files/v1/app/reference/EB10S.json", "/data/v1/get/S/A/EB10S"]


@pytest.mark.parametrize("cmd_code", ["TOTAL", ["AG1", "ag2", "AG3", "AG4", "AG5", "AG6"]])
def test_total_and_the_levels_read_no_classification_file(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, cmd_code: str | list[str]
) -> None:
    """``TOTAL`` and ``AG1`` to ``AG6`` go to the keyed count with no file read before it.

    NOT RECORDED for the levels: ``count_cl_code_b4.json``, the count of ``TOTAL``, answers
    the count of the six levels at its own path, a recording replayed for other parameters;
    the test asserts only what was sent (conventions §10, kind 3).
    """
    counted = replay_fixture("get", "count_cl_code_b4", match_params=COUNT_ONLY)
    tasks.count_data(**{**B4_COUNT, "cmd_code": cmd_code})
    assert _paths(respx_mock) == ["/data/v1/get/C/A/B4"]
    assert sent_query(counted)["cmdCode"] == (
        cmd_code if isinstance(cmd_code, str) else ",".join(cmd_code)
    )


@pytest.mark.parametrize("cl_code", CL_CODES_FROM_SPEC)
def test_be_and_tm_have_no_file_and_keep_the_check_by_shape(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, cl_code: str
) -> None:
    """``BE`` and ``TM`` have no classification file upstream (``reference/be_absent.json``).

    So a code of the right shape goes to the keyed count, and a code of another shape is
    refused before any request. NOT RECORDED: ``count_cl_code_be.json`` and
    ``count_cl_code_tm.json``, the counts of ``TOTAL``, answer the count of ``0901`` at their
    own path, a recording replayed for other parameters; the test asserts only what was sent
    (conventions §10, kind 3).
    """
    refused = _refused(respx_mock, cl_code=cl_code, cmd_code="coffee")
    assert refused.startswith(f"cmd_code 'coffee' is not a {cl_code} product code")
    replay_fixture("get", f"count_cl_code_{cl_code.lower()}", match_params=COUNT_ONLY)
    tasks.count_data(**{**B4_COUNT, "cl_code": cl_code, "cmd_code": "0901"})
    assert _paths(respx_mock) == [f"/data/v1/get/C/A/{cl_code}"]


def test_every_other_argument_is_refused_before_the_file_is_asked_for(
    respx_mock: respx.MockRouter,
) -> None:
    """A problem that needs no request comes first and says that nothing was sent.

    ``1111`` and the flow ``XX`` are both wrong; the flow is refused, and no file is fetched.
    """
    with pytest.raises(UnknownCode) as info:
        tasks.count_data(**{**B4_COUNT, "cmd_code": "1111", "flow_code": "XX"})
    assert info.value.param == "flow_code"
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


def test_case_insensitive_codes_pass_unchanged() -> None:
    checked = validate_get(
        "C", "M", "HS", flow_code=["x", "M"], customs_code="c00", period="202305"
    )
    assert checked["flow_code"] == ["x", "M"]
    assert checked["customs_code"] == "c00"


SPEC_REASON = (
    "UN Comtrade's spec lists every value of {param}, so the package refuses another before "
    "the call. list_codes({param!r}) lists them (over MCP, the tool comtrade_list_codes)."
)


@pytest.mark.parametrize(
    ("arguments", "param", "value", "list_name"),
    [
        ({"type_code": "G", "freq_code": "Y"}, "type_code", "G", "typeCode"),
        ({"freq_code": "Y", "breakdown_mode": "full"}, "freq_code", "Y", "freqCode"),
        ({"aggregate_by": ["cmdcode"], "breakdown_mode": "full"}, "aggregate_by", "cmdcode",
         "aggregateBy"),
        ({"breakdown_mode": "full"}, "breakdown_mode", "full", "breakdownMode"),
    ],
)  # fmt: skip
def test_every_list_parameter_is_checked_by_core_and_refused_first(
    arguments: dict[str, Any], param: str, value: str, list_name: str
) -> None:
    """Core's check judges every packaged list, and the first problem is the refusal alone.

    sdk-core ADR-0061, decision 7, and https://github.com/xippios/sdk-comtrade/issues/34:
    the lists read from the spec are refused as ``UnknownCode`` with the spec as reason.
    """
    with pytest.raises(UnknownCode) as info:
        validate_get(**{"type_code": "C", "freq_code": "A", "cl_code": "HS", **arguments})
    assert (info.value.param, info.value.value, info.value.list_name) == (param, value, list_name)
    message = str(info.value)
    assert message.count("Nothing was sent.") == 1
    assert _reason_text(list_name) in message
    for other in set(arguments) - {param}:
        assert other not in message, "the first problem alone"


def _reason_text(list_name: str) -> str:
    return SPEC_REASON.format(param=list_name)


REFUSED_C16 = (
    "'C16' is not a customs_code in the packaged customsCode list (fetched "
    f"{_day('customsCode')}). Nothing was sent. Did you mean C15 (Relief consignments), C14 "
    "(Stores), C13 "
    "(Postal traffic)? UN Comtrade's answer to a customs or transport code it does not have "
    "is not recorded, so the package refuses it before the call, as it does an unknown "
    "area. list_codes('customsCode') lists every code (over MCP, the tool "
    "comtrade_list_codes). If upstream added it since, the packaged list is out of date."
)
"""``UnknownCode``'s message for customs_code C16 (conventions §5): the closest with their text."""


def test_an_unknown_customs_or_transport_code_is_an_unknown_code(
    respx_mock: respx.MockRouter,
) -> None:
    """Dimension codes of the rows, like the areas: ``UnknownCode`` before any call.

    The closest codes come with upstream's text: core's ``closest`` by code, then by text,
    and where it finds none, none (https://github.com/xippios/sdk-comtrade/issues/34).
    """
    customs = _unknown(respx_mock, customs_code=["C00", "C16"])
    assert str(customs) == REFUSED_C16
    assert (customs.param, customs.value, customs.list_name) == (
        "customs_code",
        "C16",
        "customsCode",
    )
    assert customs.fetched == PackagedList.load(PACKAGE, "customsCode").fetched
    assert customs.closest == (
        ("C15", "Relief consignments"),
        ("C14", "Stores"),
        ("C13", "Postal traffic"),
    )
    transport = _unknown(respx_mock, mot_code=["0", "9"])
    assert (transport.param, transport.value, transport.list_name) == ("mot_code", "9", "motCode")
    assert transport.closest == ()
    assert str(transport).startswith(
        f"'9' is not a mot_code in the packaged motCode list (fetched {_day('motCode')}). "
        "Nothing was sent. UN Comtrade's answer to a customs or transport code"
    )
    assert _unknown(respx_mock, mot_code="air").closest == (("1000", "Air"),), "by text"
    assert _unknown(respx_mock, customs_code="travellers").closest == (("C12", "Travellers"),)


@pytest.mark.anyio
async def test_an_unknown_customs_code_over_mcp() -> None:
    refused = await mcp_call_text(
        server, "comtrade_count_data", {**CH_EXPORTS_2023, "customs_code": "C16"}
    )
    assert refused == f"error: UnknownCode: {REFUSED_C16}"


TEXT_FIELDS: dict[str, tuple[str, ...]] = {
    "typeCode": (),
    "freqCode": ("text",),
    "clCode": ("variable", "description"),
    "flowCode": ("text",),
    "customsCode": ("text",),
    "motCode": ("text",),
    "aggregateBy": (),
    "breakdownMode": (),
    "mosCode": ("text",),
    "qtyUnitCode": ("qtyAbbr", "qtyDescription"),
}
"""The fields upstream words a list's values in, beside the value under the parameter's name.

``text`` in ``tradeRegimes.json``, ``CustomsCodes.json``, ``ModeOfTransportCodes.json``,
``ModeOfSupply.json`` and ``Frequency.json`` (``freqCode``); ``qtyAbbr`` and
``qtyDescription`` in ``QuantityUnits.json``; ``variable`` and ``description`` in
``ListofReferences.json``. The lists read from the spec, ``typeCode``, ``breakdownMode``
and ``aggregateBy``, carry none, since UN Comtrade lists no reference file of them.
"""


@pytest.mark.parametrize("name", [*PACKAGED_LISTS, *PACKAGED_TABLES])
def test_every_packaged_list_is_upstreams_records_with_their_provenance(name: str) -> None:
    """Structure, not counts or days: each refresh changes the sizes and the fetch time."""
    packaged = PackagedList.load(PACKAGE, name)
    assert packaged.param == name
    assert packaged.endpoint.startswith(("files/v1/app/reference/", "files/v1/app/apim/"))
    assert packaged.fetched.tzinfo is UTC
    assert packaged.fetched.microsecond == 0, "written to the second"
    assert packaged.records
    if name in PACKAGED_LISTS:
        # A value the reconciliation added from the spec has no text: the spec words none.
        added = {value for value, (decision, _) in _exceptions(name).items() if decision == "added"}
        for record in packaged.records:
            assert next(iter(record)) == name, "the value first, under the parameter's name"
            fields = () if record[name] in added else TEXT_FIELDS[name]
            assert tuple(record) == (name, *fields), record
            assert all(isinstance(value, str) and value for value in record.values()), record
        rows = packaged.parse(PACKAGED_LISTS[name], source="comtrade")
        assert [
            {key: value for key, value in row.dump_upstream().items() if value is not None}
            for row in rows
        ] == packaged.records, "every record is its model's, with upstream's names"
    else:
        model = PACKAGED_TABLES[name]
        for row, record in zip(
            packaged.parse(model, source="comtrade"), packaged.records, strict=True
        ):
            dumped = row.dump_upstream()
            assert set(record) <= set(dumped), "every key is a column of the row model"
            assert {key: dumped[key] for key in record} == record, "with the model's types"
        assert packaged.endpoint == f"files/v1/app/reference/{name}.json"


def test_the_spec_lists_name_the_operation_they_were_read_from() -> None:
    """Read from the spec snapshot: ``fetched`` is its row's time in ``FETCHED.md``."""
    row = re.search(
        r"^\| apidocs/comtrade\.json \| \S+ \| (\S+) \|",
        (UPSTREAM / "FETCHED.md").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert row is not None
    for name in ["typeCode", "breakdownMode", "aggregateBy"]:
        packaged = PackagedList.load(PACKAGE, name)
        assert packaged.endpoint == "files/v1/app/apim/comtrade.json", name
        assert packaged.fetched == datetime.fromisoformat(row.group(1)), name
        assert packaged.note is not None
        assert packaged.note.startswith(
            "Read from docs/upstream/apidocs/comtrade.json, the snapshot of "
            f"files/v1/app/apim/comtrade.json fetched {packaged.fetched:%Y-%m-%d}: operation "
            "get, the "
        ), name


def test_the_frequencies_are_upstreams_frequency_json() -> None:
    """``freqCode`` names its codes in the words of UN Comtrade's own ``Frequency.json``.

    ``ListofReferences.json`` lists the file as the list of the variable ``Frequency``. The
    list keeps its rows of ``A`` and ``M``, the values of the spec's ``freqCode`` enum, each
    with its ``text``, and its ``note`` names the file's row ``Q``, which it leaves out, by
    the maintainer's decision of 2026-11-27 (https://github.com/xippios/sdk-comtrade/issues/68).
    """
    frequency = PackagedList.load(PACKAGE, "freqCode")
    [listed] = [
        record["fileuri"]
        for record in PackagedList.load(PACKAGE, "ListofReferences").records
        if record["category"] == "freq"
    ]
    assert listed == "https://comtradeapi.un.org/files/v1/app/reference/Frequency.json"
    assert frequency.endpoint == "files/v1/app/reference/Frequency.json"
    assert frequency.note is not None
    assert frequency.note.startswith(
        "The ids of Frequency.json that the freqCode enum of docs/upstream/apidocs/comtrade.json"
    )
    assert "Q (Quarterly) left out: a row of Frequency.json" in frequency.note
    assert [record["freqCode"] for record in frequency.records] == ["A", "M"]
    assert all(record.get("text") for record in frequency.records)


@pytest.mark.parametrize(
    ("task", "arguments"),
    [
        (tasks.count_data, {"type_code": "C", "cl_code": "HS", "reporter_code": "757"}),
        (tasks.get_world_share, {"type_code": "C", "reporter_code": "757"}),
    ],
    ids=["keyed", "keyless"],
)
def test_a_quarterly_frequency_is_refused_before_any_request(
    respx_mock: respx.MockRouter, task: Callable[..., object], arguments: dict[str, Any]
) -> None:
    """``Q``, a row of ``Frequency.json``, is no value of the spec's ``freqCode`` enum.

    UN Comtrade refused it with HTTP 400 ("`Frequency.json` holds `Q`, which `getDA`
    refuses" in ``docs/upstream/OBSERVED.md``), so ``freq_code="Q"`` is refused as the
    other values that the spec does not list are, and nothing is sent.
    """
    with pytest.raises(UnknownCode) as info:
        task(freq_code="Q", period="2023", **arguments)
    assert (info.value.param, info.value.value, info.value.list_name) == (
        "freq_code",
        "Q",
        "freqCode",
    )
    assert "Nothing was sent." in str(info.value)
    assert _reason_text("freqCode") in str(info.value)
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_the_list_that_the_refusal_of_q_names_says_why_q_is_left_out(
    respx_mock: respx.MockRouter,
) -> None:
    """``list_codes('freqCode')`` carries the sentence of the list's note on the file's ``Q``.

    The refusal of ``freq_code="Q"`` sends the caller to that list, whose rows are ``A`` and
    ``M`` alone, so its answer says why ``Q`` is none of them
    (https://github.com/xippios/sdk-comtrade/issues/81). That sentence alone, one fact, is
    the note (conventions §4): the note's sentence on where the rows come from is the
    list's provenance, no fact of the answer. The other answers keep no note.
    """
    q_left_out = "Q (Quarterly) left out: a row of Frequency.json that the enum does not list."
    note = PackagedList.load(PACKAGE, "freqCode").note
    assert note is not None
    assert note.endswith(f". {q_left_out}")
    result = tasks.list_codes("freqCode")
    assert [row.model_dump() for row in result.data] == [
        {"freq_code": "A", "text": "Annual"},
        {"freq_code": "M", "text": "Monthly"},
    ]
    assert result.meta.notes == [q_left_out]
    payload = await mcp_call(server, "comtrade_list_codes", {"param": "freqCode"})
    assert payload["meta"]["notes"] == [q_left_out]
    assert tasks.list_codes("motCode").meta.notes == []
    assert not respx_mock.calls


def test_list_codes_has_core_check_the_notes_it_takes_from_a_list_s_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``list_codes`` builds its meta through ``ResultMeta``'s constructor, so core's check that
    a note is a sentence reads the notes it takes from a packaged list's note and refuses a
    blank one, where a copy of the meta would keep it unread (conventions §4;
    https://github.com/xippios/sdk-comtrade/issues/101).

    The pattern that finds a blank note is an input of the test, not an answer from UN Comtrade.
    """
    monkeypatch.setattr(tasks, "LEFT_OUT", re.compile(r" "))
    with pytest.raises(PydanticValidationError, match="a note is a sentence about the answer"):
        tasks.list_codes("freqCode")


def test_no_generated_module_repeats_the_packaged_lists() -> None:
    """``list_codes`` returns each packaged list with upstream's words: the one copy of it.

    ``enums.py``, ten ``StrEnum`` classes generated from the lists that no module of the
    package imported, left after 0.3.0 with the reference script's render of it.
    """
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("xippios.comtrade.enums")
    assert not (Path(tasks.__file__).parent / "enums.py").exists()


EXCEPTION = re.compile(r"(?:^|\. )([A-Z0-9]+) (added|left out|removed|kept): (.+?\))(?=\.(?: |$))")
"""One exception sentence of a reconciled list's ``note``: value, decision, evidence."""


def _exceptions(name: str) -> dict[str, tuple[str, str]]:
    note = PackagedList.load(PACKAGE, name).note or ""
    return {value: (decision, evidence) for value, decision, evidence in EXCEPTION.findall(note)}


def test_list_exceptions_rest_on_recorded_answers(fixtures_dir: Path) -> None:
    """Every clCode value rests on a recorded count; flowCode's spec additions too.

    clCode is ListofReferences plus what upstream accepted, minus what it refused, each
    exception a sentence of the list's note that says what the recordings showed, with each
    status and count: rows, no row, a refusal or HTTP 500. The HS editions answered HTTP 500,
    H6 to all six tries (two reporters, two cmdCodes), and stay, refused before the call
    (https://github.com/xippios/sdk-comtrade/issues/28 and #29).
    """
    cl_code = _exceptions("clCode")
    values = [record["clCode"] for record in PackagedList.load(PACKAGE, "clCode").records]
    decisions = {value: decision for value, (decision, _) in cl_code.items()}
    assert decisions == {
        "BE": "added", "BE5": "left out", "TM": "added",
        **{value: "kept" for value in values if value not in {"BE", "TM"}},
    }  # fmt: skip
    assert set(values) == set(decisions) - {"BE5"}
    assert "BE5" not in values
    flow_code = _exceptions("flowCode")
    assert {value: decision for value, (decision, _) in flow_code.items()} == {
        "MIF": "added",
        "XIF": "added",
    }
    cited = re.compile(r"tests/fixtures/get/(\S+?\.json), HTTP (\d+)(?:, count (\d+))?")
    failed: set[str] = set()
    for value, (decision, evidence) in [*cl_code.items(), *flow_code.items()]:
        recorded = cited.findall(evidence)
        assert recorded, value
        statuses = set()
        counts = []
        for name, status, count in recorded:
            fixture = load_fixture(fixtures_dir / "get" / name)
            assert fixture.response.status == int(status), name
            statuses.add(fixture.response.status)
            if fixture.response.status == 200:
                assert count, f"{name}: no count cited"
                assert json.loads(fixture.response.body)["count"] == int(count), name
                counts.append(int(count))
        if "upstream answered it with rows (" in evidence:
            assert any(counts), value
            assert decision in {"added", "kept"}, value
        elif "upstream accepted it and counted no row, so it is unproven (" in evidence:
            assert (statuses, set(counts)) == ({200}, {0}), value
            assert decision in {"added", "kept"}, value
        elif "upstream refused it (" in evidence:
            assert statuses == {400}, value
            assert decision in {"left out", "removed"}, value
        else:
            assert (
                "upstream answered it with HTTP 500, so count_data and get_data refuse it "
                "before the call (" in evidence
            ), value
            assert 500 in statuses, value
            assert not any(counts), value
            assert decision == "kept", value
            failed.add(value)
    assert failed == set(params.UNANSWERED_CL_CODES)
    assert len(cited.findall(cl_code["H6"][1])) == 6
    added = {value for value, (decision, _) in cl_code.items() if decision == "added"}
    assert set(CL_CODES_FROM_SPEC) == added, "classification_files drops exactly these"


@pytest.mark.anyio
async def test_spec_cl_codes_upstream_accepts(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "count_cl_code_tm", match_params=COUNT_ONLY)
    assert (await api.get_count_only("C", "A", "TM", **RECORDED_COUNT)).payload.count == 1
    assert validate_get("C", "A", "BE", cmd_code="TOTAL")["cl_code"] == "BE"


# The value sets written by hand from UN Comtrade's documents, each held against the snapshot
# under docs/upstream/ (sdk-core ADR-0061, decision 12).


def _parameter(spec: str, operation: str, name: str) -> dict[str, Any]:
    """The parameter ``name`` of the operation whose path starts with ``operation``."""
    document = json.loads((UPSTREAM / "apidocs" / spec).read_text(encoding="utf-8"))
    [path] = [path for path in document["paths"] if path.startswith(f"/{operation}/")]
    [found] = [
        parameter
        for method in document["paths"][path].values()
        for parameter in method.get("parameters", [])
        if parameter["name"] == name
    ]
    return dict(found)


def test_tools_flow_codes_are_the_mirror_operations_enum() -> None:
    """``TOOLS_FLOW_CODES`` is getBilateralData's ``flowCode`` enum in ``comtradeTools.json``."""
    flow = _parameter("comtradeTools.json", "getBilateralData", "flowCode")
    assert sorted(flow["schema"]["enum"]) == sorted(TOOLS_FLOW_CODES)


def test_the_classifications_from_the_spec_are_its_own_and_have_no_file() -> None:
    """``CL_CODES_FROM_SPEC`` stands in the spec's ``clCode`` enum and not in the index.

    The enum of ``data/v1/get`` in ``comtrade.json`` lists them, and the snapshot's
    ``reference/ListofReferences.json``, the index of the reference files, names no
    ``cmd:`` file of theirs, as ``classification_files`` leaves them out.
    """
    enum = _parameter("comtrade.json", "get", "clCode")["schema"]["enum"]
    index = json.loads((UPSTREAM / "reference" / "ListofReferences.json").read_text("utf-8"))
    files = {row["category"].removeprefix("cmd:") for row in index["results"]}
    for cl_code in CL_CODES_FROM_SPEC:
        assert cl_code in enum, cl_code
        assert cl_code not in files, cl_code
    assert set(classification_files()) <= files


def test_recent_is_the_one_word_of_the_world_shares_period() -> None:
    """``RECENT`` is the word that ``getWorldShare``'s ``period`` takes besides periods."""
    period = _parameter("public.json", "getWorldShare", "period")
    assert period["schema"]["pattern"].endswith(f"|{RECENT}\\b)")
    assert period["description"].endswith(f"or '{RECENT}'")


def test_the_product_code_shapes_rest_on_the_snapshot_and_the_recordings() -> None:
    """The wildcards, ``TOTAL`` and the levels that ``_CMD_SHAPES`` and ``_KEYWORD`` take.

    The Help Center's article names the two wildcards, the spec's example answer the code
    ``TOTAL``. Of the levels ``AG1`` to ``AG6``, which 0.3.0 took as well, ``AG6`` stands in
    the example answer of the async ``getDa`` in ``comtradeAsync.json``, and ``AG2`` and
    ``AG4`` in recorded queries that upstream answered with HTTP 200. ``AG1``, ``AG3`` and
    ``AG5`` stand in no page of the snapshot and no recording, though no page rules them out,
    so they stay admitted, for the maintainer to keep or to drop.
    """
    from xippios.comtrade import params

    article = (UPSTREAM / "help" / "how-do-i-use-wildcards-to-query-data.md").read_text("utf-8")
    assert "An asterisk (\\*) returns anything" in article
    assert "A question mark (?) for any single character" in article
    for shape, _ in params._CMD_SHAPES.values():
        assert shape.pattern.endswith(params._WILDCARD)
    assert params._WILDCARD == r"(\*|\?+)?"
    spec = (UPSTREAM / "apidocs" / "comtrade.json").read_text(encoding="utf-8")
    assert '"cmdCode": "TOTAL"' in spec
    asynchronous = (UPSTREAM / "apidocs" / "comtradeAsync.json").read_text(encoding="utf-8")
    assert '"cmdCode": "AG6"' in asynchronous
    recordings = {
        "count_ch_exports_2023_ag2": "AG2",
        "count_over_limit": "AG4",
        "over_limit_max_records": "AG4",
    }
    for name, level in recordings.items():
        recorded = load_fixture(GET / f"{name}.json")
        assert (recorded_query(recorded)["cmdCode"], recorded.response.status) == (level, 200)
    candidates = {"TOTAL", "AG", *(f"AG{n}" for n in range(10))}
    admitted = {code for code in candidates if params._KEYWORD.fullmatch(code)}
    assert admitted == {"TOTAL", "AG1", "AG2", "AG3", "AG4", "AG5", "AG6"}


@pytest.mark.anyio
async def test_a_server_error_is_retried_and_each_retry_is_a_call(
    replay_fixture: ReplayFixture,
) -> None:
    """Upstream answered a count on H6 with HTTP 500; core retries it, every attempt a call."""
    route = replay_fixture("get", "count_cl_code_h6", match_params=COUNT_ONLY)
    with pytest.raises(UpstreamError) as info:
        await api.get_count_only("C", "A", "H6", **RECORDED_COUNT)
    assert info.value.status == 500
    assert "Something went wrong" in str(info.value)
    assert route.call_count == config.retry.max_attempts == 4


def test_replay_never_sends_the_key_from_the_shell(
    replay_fixture: ReplayFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(API_KEY_ENV, "dummy-value-from-the-shell")
    route = replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    tasks.count_data(**CH_EXPORTS_2023)
    sent = route.calls.last.request.headers["Ocp-Apim-Subscription-Key"]
    assert sent == "placeholder-for-fixture-replay"


@pytest.mark.anyio
async def test_reference_files_are_fetched_without_the_key(respx_mock: respx.MockRouter) -> None:
    """Constructed route, not a fixture: what matters is the request, not upstream's answer.

    NOT RECORDED: one row of ``tradeRegimes.json``, which ``ListofReferences.json`` lists,
    composed in the shape the reference files were recorded answering, ``{"results": [...]}``;
    the test asserts what was sent (conventions §10, kind 2).
    """
    route = respx_mock.get(
        "https://comtradeapi.un.org/files/v1/app/reference/tradeRegimes.json"
    ).mock(return_value=httpx.Response(200, json={"results": [{"id": "X", "text": "Export"}]}))
    rows = (await api.reference("tradeRegimes.json", ReferenceCode)).payload
    assert [row.id for row in rows] == ["X"]
    assert "Ocp-Apim-Subscription-Key" not in route.calls.last.request.headers
    assert "subscription-key" not in sent_query(route)


def test_calls_are_spaced_one_and_a_half_seconds_apart() -> None:
    assert config.rate_limit is RATE_LIMIT
    assert (RATE_LIMIT.per_minute, RATE_LIMIT.capacity) == (40, 1)
    assert 1 / RATE_LIMIT.per_second == 1.5


@pytest.mark.anyio
async def test_upstreams_rate_limit_answer_is_a_rate_limit_error(
    replay_fixture: ReplayFixture,
) -> None:
    """Recorded when calls were spaced exactly 1.0 s apart; ``Retry-After`` names 1 s."""
    route = replay_fixture("get", "count_rate_limited", match_params=COUNT_ONLY)
    once = AsyncClient(dataclasses.replace(config, retry=RetryPolicy(max_attempts=1)), auth=auth)
    with pytest.raises(RateLimitError) as info:
        await once.get_answer(
            "/data/v1/get/C/A/H1",
            params={
                "reporterCode": "757", "period": "2023", "partnerCode": "0", "cmdCode": "TOTAL",
                "flowCode": "X", "countOnly": "true",
            },
        )  # fmt: skip
    assert info.value.retry_after == 1.0
    assert "Rate limit is exceeded" in str(info.value)
    assert route.call_count == 1


def test_read_timeout_is_three_minutes_the_rest_family_defaults() -> None:
    """One read timeout of 180 s; core's 10 s for the connection, the write and the pool.

    Core's retry policy stays but for its base: four attempts, with jitter, the first retry
    1.5 to 3 s after the answer or the time-out (``tests/test_client.py``).
    """
    assert READ_TIMEOUT == 180.0
    assert config.read_timeout == 180.0
    assert config.retry == RetryPolicy(backoff_base=3.0)
    assert (config.retry.max_attempts, config.retry.jitter) == (4, True)


def _response(status: int, body: object) -> httpx.Response:
    request = httpx.Request("GET", "https://comtradeapi.un.org/data/v1/get/C/A/HS")
    return httpx.Response(status, json=body, request=request)


def test_classify_maps_the_quota_answer_to_a_rate_limit() -> None:
    """Not observed (never provoked): API Management's standard quota text, per the spec's 403.

    NOT RECORDED: the 403 that the spec documents for a spent quota ("APIM quota / access
    denial"), composed in the shape of the recorded 401 and 429, ``statusCode`` and
    ``message`` (conventions §10, kind 2).
    """
    error = classify(
        _response(
            403,
            {
                "statusCode": 403,
                "message": "Out of call volume quota. Quota will be replenished in 05:12:34.",
            },
        )
    )
    assert isinstance(error, RateLimitError)
    assert error.retry_after == 5 * 3600 + 12 * 60 + 34
    assert "500 calls per day" in str(error)


def test_quota_reset_is_none_without_a_replenish_time() -> None:
    """NOT RECORDED: the spec's quota 403 without its replenish time (conventions §10, kind 2)."""
    assert _quota_reset("Out of call volume quota.") is None
    assert _quota_reset("Quota will be replenished in 00:00:07.") == 7.0
    error = classify(_response(403, {"statusCode": 403, "message": "Out of call volume quota."}))
    assert isinstance(error, RateLimitError)
    assert error.retry_after is None


def test_classify_leaves_other_answers_to_the_core_mapping() -> None:
    """``classify`` maps none of these, so core's mapping by status answers them.

    NOT RECORDED: the 403 "User not allowed" that the spec documents, a 401 and an empty 200
    in the shapes upstream was recorded answering (conventions §10, kind 2), and a 400 of no
    shape upstream sends, to show that the source leaves it to core (kind 5).
    """
    assert classify(_response(403, {"error": "User not allowed", "details": None})) is None
    assert classify(_response(401, {"statusCode": 401, "message": "Access denied"})) is None
    assert classify(_response(200, {"elapsedTime": "0.1 secs", "count": 0, "data": []})) is None
    assert classify(_response(400, "not an ErrorResponse")) is None


QUOTA_SPENT = {
    "statusCode": 403,
    "message": "Out of call volume quota. Quota will be replenished in 05:12:34.",
}
"""API Management's standard quota answer; not observed (never provoked)."""


PACE_REFUSED = {"statusCode": 429, "message": "Rate limit is exceeded. Try again in 7 seconds."}
"""Upstream's pace refusal with 7 for the recorded 1; sent here without ``Retry-After``."""


def test_the_policy_reads_the_quota_and_pace_answers_and_no_other() -> None:
    """The policy's ``spent`` hook: the 403's replenish time, a 429's seconds, nothing else.

    The client's ``observe`` composes the policy's with the gap's, and its ``before_request``
    too, as the refusal of the next test shows.

    NOT RECORDED: ``QUOTA_SPENT`` and the 403 "User not allowed", composed from the 403 the
    spec documents (conventions §10, kind 2); ``PACE_REFUSED`` and a 429 without its message,
    the recorded 429 changed in memory (kind 4); a 200 with a replenish time, of no shape
    upstream sends, to show that the hook reads no 200 (kind 5).
    """
    assert policy.spent is not None
    assert (policy.limit_header, policy.remaining_header, policy.window) == (None, None, 86_400.0)
    assert policy.spent(_response(403, QUOTA_SPENT)) == 5 * 3600 + 12 * 60 + 34
    assert policy.spent(_response(403, {"error": "User not allowed"})) is None
    assert policy.spent(_response(200, {"message": "replenished in 01:00:00"})) is None
    recorded = response_from_fixture(load_fixture(GET / "count_rate_limited.json"))
    assert recorded.headers["Retry-After"] == "1"
    assert policy.spent(recorded) is None, "Retry-After rules"
    assert policy.spent(_response(429, PACE_REFUSED)) == 7.0
    assert policy.spent(_response(429, {"statusCode": 429})) == 1.0, "never the day-long window"
    assert config.observe is not None
    config.observe(_response(429, PACE_REFUSED))
    snapshot = policy.snapshot()
    assert snapshot is not None
    assert snapshot.remaining == 0, "the client's hook hands each answer to the policy"


@pytest.mark.rate_limited
def test_a_spent_daily_quota_refuses_the_next_call_before_sending(
    respx_mock: respx.MockRouter,
) -> None:
    """After the quota answer the next call is refused unsent (sdk-core ADR-0033).

    Constructed route, not a fixture: the answer was never observed, and never provoked.
    Marked ``rate_limited``, since the plugin turns the policy's pause off otherwise.
    NOT RECORDED: ``QUOTA_SPENT``, the 403 the spec documents for a spent quota, composed in
    the recorded gateway shape (conventions §10, kind 2).
    """
    route = respx_mock.get(f"{BASE_URL}/data/v1/get/C/A/HS").mock(
        return_value=httpx.Response(403, json=QUOTA_SPENT)
    )
    with pytest.raises(RateLimitError) as answered:
        tasks.count_data(**CH_EXPORTS_2023)
    assert answered.value.retry_after == 5 * 3600 + 12 * 60 + 34
    snapshot = policy.snapshot()
    assert snapshot is not None
    assert snapshot.remaining == 0
    with pytest.raises(RateLimitError) as refused:
        tasks.count_data(**CH_EXPORTS_2023)
    assert "nothing was sent for GET /data/v1/get/C/A/HS" in str(refused.value)
    assert refused.value.retry_after is not None
    assert 5 * 3600 < refused.value.retry_after <= 5 * 3600 + 12 * 60 + 34
    assert route.call_count == 1


@pytest.mark.rate_limited
def test_a_spent_key_quota_holds_no_keyless_call_back(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """The public operations and the reference files send no key and spend none of its quota.

    Core 0.4.0's ``QuotaPolicy`` neither holds back nor reads a request sent with
    ``auth=None`` (https://github.com/xippios/sdk-core/issues/163), so once the key's quota is
    spent, the keyless calls still go out at the pace and the keyed ones wait. Constructed
    quota answer, as above; the keyless answers are the recordings. NOT RECORDED:
    ``QUOTA_SPENT``, the spec's documented 403 in the recorded gateway shape (conventions §10,
    kind 2).
    """
    respx_mock.get(f"{BASE_URL}/data/v1/get/C/A/HS").mock(
        return_value=httpx.Response(403, json=QUOTA_SPENT)
    )
    with pytest.raises(RateLimitError):
        tasks.count_data(**CH_EXPORTS_2023)
    releases = replay_fixture("get_comtrade_releases", "calendar")
    files = replay_fixture("reference", "b4")
    assert len(tasks.get_comtrade_releases().data) == 38
    assert len(tasks.list_commodities("B4").data) == 30
    assert releases.call_count == files.call_count == 1
    with pytest.raises(RateLimitError, match="nothing was sent for GET /data/v1/get/C/A/HS"):
        tasks.count_data(**CH_EXPORTS_2023)


@pytest.mark.rate_limited
@pytest.mark.anyio
async def test_a_pace_refusal_without_retry_after_holds_calls_back_seconds_not_a_day(
    respx_mock: respx.MockRouter,
) -> None:
    """A 429 without ``Retry-After`` marks the quota spent for its body's seconds.

    Constructed route, not a fixture: the recorded 429 carries ``Retry-After: 1``; without
    it, ``QuotaPolicy`` would hold calls back for ``window``, a day, unless ``spent`` names
    the time. NOT RECORDED: ``PACE_REFUSED``, the recorded 429 (``count_rate_limited.json``)
    changed in memory, its ``Retry-After`` removed and 7 seconds for its 1 (conventions §10,
    kind 4), served at the recording's path for a query of fewer parameters; the gateway
    refuses the pace alike whatever the query, as ``count_cl_code_h1_ch_2000_rate_limited.json``
    shows for another one (kind 3).
    """
    respx_mock.get(f"{BASE_URL}/data/v1/get/C/A/H1").mock(
        return_value=httpx.Response(429, json=PACE_REFUSED)
    )
    once = AsyncClient(dataclasses.replace(config, retry=RetryPolicy(max_attempts=1)), auth=auth)
    before = datetime.now(UTC)
    with pytest.raises(RateLimitError):
        await once.get_answer(
            "/data/v1/get/C/A/H1", params={"reporterCode": "757", "countOnly": "true"}
        )
    after = datetime.now(UTC)
    snapshot = policy.snapshot()
    assert snapshot is not None
    assert snapshot.remaining == 0
    assert snapshot.resumes_at is not None
    assert snapshot.resumes_at - snapshot.observed_at == timedelta(seconds=7)
    assert_time_between(snapshot.observed_at, before, after)


def test_the_list_tasks_have_caps_of_their_own() -> None:
    """sdk-core ADR-0038: the two tables whole, a classification with a note to search."""
    tables = ResultCap(max_rows=400, max_bytes=100_000)
    assert tasks.MCP_CAPS["list_reporters"] == tasks.MCP_CAPS["list_partners"] == tables
    commodities = tasks.MCP_CAPS["list_commodities"]
    assert (commodities.max_rows, commodities.max_bytes) == (400, 100_000)
    assert commodities.note is not None
    assert "search" in commodities.note
    assert set(tasks.MCP_CAPS) <= set(tasks.__all__)
    assert not tasks.BULK_TASKS


@pytest.mark.anyio
async def test_no_tool_is_paged_while_its_answer_can_pass_the_cache_bound(
    replay_fixture: ReplayFixture,
) -> None:
    """No tool takes ``offset``, so a cut answer is narrowed, never continued.

    The client keeps a body up to core's ``cache_max_bytes`` of 8 MiB, and an answer of
    ``get_data`` can hold 100,000 rows of about 900 bytes, so a continuation past the bound
    would send its data request again, while the cache keeps its count for 300 s:
    conventions §8 leave such a tool unpaged (sdk-core ADR-0061, decision 9). The default
    cap cuts the datasets of every reporter for one period at 92 of 169 rows, each with its
    times as printed beside their readings, and its note says to narrow the query.
    """
    assert config.cache_max_bytes == 8 * 1024 * 1024
    assert not [name for name, cap in tasks.MCP_CAPS.items() if cap.paged]
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    assert not [tool.name for tool in tools if "offset" in tool.input_schema["properties"]]
    datasets = replay_fixture("get_da", "all_reporters_2023", match_params=["period"])
    every_reporter = {"type_code": "C", "freq_code": "A", "cl_code": "HS", "period": "2023"}
    first = await mcp_call(server, "comtrade_get_data_availability", every_reporter)
    assert first["note"] == (
        "showing 92 of 169 rows (cap: 200 rows or 65536 bytes); narrow the query to see the rest"
    )
    assert datasets.call_count == 1


@pytest.mark.anyio
async def test_mcp_tool_call_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    replay_fixture("get", "ch_exports_2023")
    payload = await mcp_call(server, "comtrade_get_data", CH_EXPORTS_2023)
    assert len(payload["data"]) == 32
    total = next(
        row
        for row in payload["data"]
        if (row["customs_code"], row["mot_code"], row["partner2_code"]) == ("C00", 0, 0)
    )
    assert total["primary_value"] == 419922543423.509
    assert total["reporter_code"] == 757
    assert payload["meta"]["endpoint"] == "data/v1/get"
    assert payload["meta"]["request"] == CH_EXPORTS_2023
    assert payload["meta"]["published_at"] is None
    counted = await mcp_call(server, "comtrade_count_data", CH_EXPORTS_2023)
    assert counted["data"] == 32
    with pytest.raises(AssertionError, match=r"UnknownCode.*Did you mean X \(Export\)\?"):
        await mcp_call(server, "comtrade_count_data", {**CH_EXPORTS_2023, "flow_code": "XX"})
    listed = await mcp_call(
        server, "comtrade_count_data", {**CH_EXPORTS_2023, "reporter_code": [757]}
    )
    assert (listed["data"], listed["meta"]["request"]["reporter_code"]) == (32, [757])


def test_http_route_end_to_end(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    replay_fixture("get", "ch_exports_2023")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        answer = http.post("/comtrade/count_data", json=CH_EXPORTS_2023)
        assert answer.status_code == 200
        assert answer.json()["data"] == 32
        listed = {**CH_EXPORTS_2023, "reporter_code": [757]}
        rows = http.post("/comtrade/get_data", json=listed).json()["data"]
        assert len(rows) == 32
        assert rows[0]["primary_value"] == 5205025990.437
        assert rows[0]["customs_code"] == "C03"
        refused = http.post("/comtrade/count_data", json={**CH_EXPORTS_2023, "flow_code": "XX"})
        assert refused.status_code == 422
        assert http.get("/comtrade/get_data", params=CH_EXPORTS_2023).status_code == 405


# Reference lists: reporters and partners are packaged, commodities fetched keyless.


def _as_sent(rows: Sequence[UpstreamModel], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each row under upstream's names, with the keys its packaged record holds."""
    return [
        {key: value for key, value in row.dump_upstream().items() if key in record}
        for row, record in zip(rows, records, strict=True)
    ]


def test_list_reporters_returns_the_packaged_table(respx_mock: respx.MockRouter) -> None:
    result = tasks.list_reporters()
    assert not respx_mock.calls, "packaged: no upstream call"
    assert len(result.data) == 256
    assert result.meta.endpoint == "files/v1/app/reference/Reporters.json"
    assert result.meta.retrieved_at == PackagedList.load(PACKAGE, "Reporters").fetched
    assert result.meta.vintage is None
    assert result.meta.published_at is None
    assert result.meta.request == {}
    by_code = {row.reporter_code: row for row in result.data}
    switzerland = by_code[757]
    assert (switzerland.text, switzerland.reporter_note) == (
        "Switzerland",
        "Switzerland, Liechtenstein",
    )
    assert (switzerland.reporter_code_iso_alpha2, switzerland.reporter_code_iso_alpha3) == (
        "CH",
        "CHE",
    )
    assert switzerland.entry_effective_date == datetime(1900, 1, 1)
    assert switzerland.entry_expired_date is None
    assert switzerland.is_group is False
    assert 756 not in by_code
    assert {842, 276, 156} <= set(by_code)
    assert (by_code[238].text, by_code[238].reporter_code_iso_alpha3) == (
        "Falkland Isds (Malvinas)",
        "FLK",
    )
    assert sorted(code for code, row in by_code.items() if row.is_group) == [97, 490, 975]
    assert all(isinstance(row.entry_effective_date, datetime) for row in result.data)
    assert sum(row.entry_expired_date is not None for row in result.data) == 33
    assert all(row.id == row.reporter_code for row in result.data)
    # Every row as upstream sent it, against its packaged record: a value's padding is kept.
    records = PackagedList.load(PACKAGE, "Reporters").records
    assert _as_sent(result.data, records) == records


def test_list_partners_returns_the_packaged_table(respx_mock: respx.MockRouter) -> None:
    result = tasks.list_partners()
    assert not respx_mock.calls, "packaged: no upstream call"
    assert len(result.data) == 310
    assert result.meta.endpoint == "files/v1/app/reference/partnerAreas.json"
    assert result.meta.retrieved_at == PackagedList.load(PACKAGE, "partnerAreas").fetched
    assert result.meta.vintage is None
    assert result.meta.published_at is None
    by_code = {row.partner_code: row for row in result.data}
    world = by_code[0]
    assert (world.text, world.partner_code_iso_alpha3, world.is_group) == ("World", "W00", True)
    assert world.partner_code_iso_alpha2 is None
    assert by_code[757].partner_desc == "Switzerland"
    assert by_code[756].partner_desc == "Switzerland"
    assert by_code[756].partner_note is None
    # Every row as upstream sent it, against its packaged record: the trailing space of
    # some areas' texts is kept, whichever areas carry one.
    records = PackagedList.load(PACKAGE, "partnerAreas").records
    assert _as_sent(result.data, records) == records


def _table[M: UpstreamModel](name: str, model: type[M]) -> list[M]:
    return PackagedList.load(PACKAGE, name).parse(model, source="comtrade")


def test_reporters_and_partners_share_one_code_space() -> None:
    """A code in both tables is the same area; World and others are partners only."""
    reporters = {row.reporter_code: row for row in _table("Reporters", Reporter)}
    partners = {row.partner_code: row for row in _table("partnerAreas", PartnerArea)}
    assert set(reporters) - set(partners) == {97, 975}
    assert len(set(partners) - set(reporters)) == 56
    assert {0, 756, 899} <= set(partners) - set(reporters)
    for code in set(reporters) & set(partners):
        assert reporters[code].reporter_code_iso_alpha3 == partners[code].partner_code_iso_alpha3
    iso = {row.country_area_code: row.iso3 for row in _table(
        "country_area_code_iso", CountryAreaCodeIso)}  # fmt: skip
    assert set(iso) == set(reporters) | set(partners)
    assert (iso[756], iso[757], iso[0]) == ("CHE", "CHE", "W00")


def test_trade_data_items_describe_the_record_columns() -> None:
    items = {row.data_item: row for row in _table("TradeDataItems", TradeDataItem)}
    assert len(items) == 50
    primary = items["primaryValue"]
    assert primary.description.startswith("Primary trade values")
    assert primary.is_in_data_api_commodity is True
    assert items["mosCode"].is_in_data_api_services is True


def test_classification_files_are_the_cmd_categories_of_list_of_references() -> None:
    index = json.loads((UPSTREAM / "reference" / "ListofReferences.json").read_text("utf-8-sig"))
    categories = [row["category"] for row in index["results"]]
    expected = [name.removeprefix("cmd:") for name in categories if name.startswith("cmd:")]
    assert list(classification_files()) == expected
    assert "BE" not in classification_files()
    assert "TM" not in classification_files()


def test_list_commodities_fetches_the_file_without_the_key(
    replay_fixture: ReplayFixture,
) -> None:
    route = replay_fixture("reference", "b4")
    before = datetime.now(UTC)
    result = tasks.list_commodities("B4")
    after = datetime.now(UTC)
    assert len(result.data) == 30
    assert result.meta.endpoint == "files/v1/app/reference/B4.json"
    assert result.meta.request == {"cl_code": "B4"}
    assert_time_between(result.meta.retrieved_at, before, after)
    assert result.meta.published_at is None
    assert result.meta.vintage is None
    total = result.data[0]
    assert (total.id, total.parent, total.is_leaf, total.aggr_level) == ("TOTAL", "#", False, 0)
    assert total.text == "Total of all BEC4 categories"
    leaves = [row for row in result.data if row.is_leaf]
    assert leaves
    assert all(row.aggr_level and row.aggr_level > 0 for row in leaves)
    assert all(row.standard_unit_abbr is None and row.cmd_code is None for row in result.data)
    sent = route.calls.last.request
    assert "Ocp-Apim-Subscription-Key" not in sent.headers


def test_list_commodities_keeps_the_file_for_the_process(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("reference", "b4")
    first = tasks.list_commodities("B4")
    second = tasks.list_commodities("B4")
    assert route.call_count == 1
    assert second.data == first.data
    assert second.meta.retrieved_at == first.meta.retrieved_at, "one time, read once"


def test_a_cached_reference_file_was_retrieved_when_it_was_stored(
    replay_fixture: ReplayFixture,
) -> None:
    """On a cache hit ``retrieved_at`` is when the entry was stored (sdk-core ADR-0037,
    decision 5).

    The plugin empties every ``MemoryCache`` around an offline test, so the first call
    fills it here; every later call answers from it with the one stored time, not its own.
    """
    route = replay_fixture("reference", "b4")
    before = datetime.now(UTC)
    first = tasks.list_commodities("B4")
    after = datetime.now(UTC)
    second = tasks.list_commodities("B4")
    third = tasks.list_commodities("B4", search="food")
    assert route.call_count == 1, "answered from the cache"
    assert second.meta.retrieved_at == third.meta.retrieved_at, "the stored time, not now"
    for answer in (first, second):
        assert_time_between(answer.meta.retrieved_at, before, after)


def test_the_cache_keeps_the_reference_files_and_the_keyed_reads_for_five_minutes(
    replay_fixture: ReplayFixture,
) -> None:
    """One client, one cache by path prefix (sdk-core ADR-0040; ADR-0061, decision 11).

    The reference files for the life of the process, the keyed reads under ``data/v1`` and
    ``tools/v1`` for core's 300 s, so a repeated call spends no call of the daily 500, and
    nothing under ``public/v1``, which no prefix matches.
    """
    assert CACHE_LIFETIMES == {
        "/files/v1/app/reference/": None,
        "/data/v1/": 300.0,
        "/tools/v1/": 300.0,
    }
    assert isinstance(config.cache, MemoryCache)
    assert dict(config.cache.lifetimes) == CACHE_LIFETIMES
    route = replay_fixture("get", "count_ch_exports_2023", match_params=COUNT_ONLY)
    first = tasks.count_data(**CH_EXPORTS_2023)
    again = tasks.count_data(**CH_EXPORTS_2023)
    assert route.call_count == 1, "the repeated count is answered from the cache"
    assert again.data == first.data == 32
    assert again.meta.retrieved_at == first.meta.retrieved_at


def test_services_classifications_have_no_leaf_or_level(replay_fixture: ReplayFixture) -> None:
    replay_fixture("reference", "eb10s")
    rows = tasks.list_commodities("EB10S").data
    assert len(rows) == 152
    assert (rows[0].id, rows[0].text, rows[0].parent) == (
        "S",
        "Total EBOPS 2010 SDMX Services",
        "#",
    )
    assert all(row.is_leaf is None and row.aggr_level is None for row in rows)


def test_hs_spells_the_level_aggr_level_the_other_files_aggrlevel() -> None:
    """Model check: HS.json (2 MB, not recorded) spells it ``aggrLevel``; the live test reads it.

    The two rows are an input of the test, not an answer from UN Comtrade.
    """
    hs = Commodity.model_validate(
        {"id": "0901", "text": "0901 - Coffee", "parent": "09", "isLeaf": "0", "aggrLevel": 4,
         "standardUnitAbbr": "n/a"}
    )  # fmt: skip
    b4 = Commodity.model_validate(
        {"id": "1", "text": "1 - Food", "parent": "TOTAL", "isLeaf": "0", "aggrlevel": 1}
    )
    assert (hs.aggr_level, b4.aggr_level) == (4, 1)


def test_a_classification_without_a_file_is_refused(respx_mock: respx.MockRouter) -> None:
    with pytest.raises(InvalidRequestError) as info:
        tasks.list_commodities("BE")
    assert not respx_mock.calls
    message = str(info.value)
    assert not isinstance(info.value, UnknownCode)
    assert message.startswith(
        "cl_code 'BE' has no classification file at UN Comtrade. Nothing was sent. The "
        "classifications with a file: B4, B5, EB02, EB10, EB10S, EB, H0,"
    )
    with pytest.raises(UnknownCode, match="Did you mean HS"):
        tasks.list_commodities("hs")


@pytest.mark.anyio
async def test_a_reference_file_is_core_s_typed_answer(replay_fixture: ReplayFixture) -> None:
    """Both wrappers return ``Answer``: the rows as ``payload``, and when they arrived.

    Core's ``Answer`` (https://github.com/xippios/sdk-core/issues/123) replaces the pair the
    package kept of its own, so ``api`` exports no ``ReferenceFile``. The second call is
    the cache's, with the stored time.
    """
    route = replay_fixture("reference", "b4")
    rows = await api.reference_rows("B4.json")
    models = await api.reference("B4.json", Commodity)
    assert isinstance(rows, Answer)
    assert isinstance(models, Answer)
    assert route.call_count == 1
    assert [row["id"] for row in rows.payload] == [model.id for model in models.payload]
    assert len(models.payload) == 30
    assert models.retrieved_at == rows.retrieved_at
    assert not hasattr(api, "ReferenceFile")
    assert "ReferenceFile" not in api.__all__


def test_a_reference_file_whose_answer_fails_is_asked_for_again(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """A file whose answer the wrapper cannot read is not kept: the next call asks again.

    NOT RECORDED: the first answer is the recorded ``reference/b4.json`` with its
    ``results`` key renamed in memory, a form upstream was not seen to send (conventions
    §10, kind 4); the second is the recording. ``get_answer`` parses before the cache
    stores, so the cache, which keeps a file for the life of the process, never keeps a body
    that failed.
    """
    recorded = response_from_fixture(load_fixture(FIXTURES / "reference" / "b4.json"))
    body = json.loads(recorded.content)
    broken = httpx.Response(200, json={"rows": body["results"]})
    route = respx_mock.get(f"{BASE_URL}/files/v1/app/reference/B4.json").mock(
        side_effect=[broken, recorded]
    )
    with pytest.raises(ValidationError):
        tasks.list_commodities("B4")
    assert len(tasks.list_commodities("B4").data) == 30
    assert route.call_count == 2


@pytest.mark.anyio
async def test_a_missing_reference_file_is_not_found(replay_fixture: ReplayFixture) -> None:
    """Layer 1: upstream's blob store answers 404 BlobNotFound for BE.json."""
    replay_fixture("reference", "be_absent")
    with pytest.raises(NotFoundError, match="BlobNotFound"):
        await api.reference("BE.json", Commodity)


@pytest.mark.anyio
async def test_list_tools_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("reference", "b4")
    payload = await mcp_call(server, "comtrade_list_commodities", {"cl_code": "B4"})
    assert len(payload["data"]) == 30
    assert payload["data"][0] == {
        "id": "TOTAL", "text": "Total of all BEC4 categories", "parent": "#", "is_leaf": False,
        "aggr_level": 0, "standard_unit_abbr": None, "cmd_code": None,
        "description_original": None,
    }  # fmt: skip
    assert payload["meta"]["endpoint"] == "files/v1/app/reference/B4.json"
    assert payload["meta"]["request"] == {"cl_code": "B4"}
    # MCP_CAPS: both tables reach an agent whole, Switzerland (757) and the USA (842) among
    # them, which the default cap of 200 rows cut off in upstream's alphabetical order.
    reporters = await mcp_call(server, "comtrade_list_reporters", {})
    fetched = PackagedList.load(PACKAGE, "Reporters").fetched
    assert reporters["meta"]["retrieved_at"] == f"{fetched:%Y-%m-%dT%H:%M:%SZ}"
    assert reporters["meta"]["vintage"] is None
    assert len(reporters["data"]) == 256
    assert "note" not in reporters
    assert reporters["data"][0]["text"] == "Afghanistan"
    assert reporters["data"][0]["entry_effective_date"] == "1900-01-01T00:00:00"
    assert {757, 842} <= {row["reporter_code"] for row in reporters["data"]}
    partners = await mcp_call(server, "comtrade_list_partners", {})
    assert len(partners["data"]) == 310
    assert "note" not in partners
    assert partners["data"][0]["partner_code"] == 4
    with pytest.raises(AssertionError, match=r"InvalidRequestError.*no classification file"):
        await mcp_call(server, "comtrade_list_commodities", {"cl_code": "TM"})


def test_list_routes_end_to_end(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    replay_fixture("reference", "b4")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        answer = http.get("/comtrade/list_commodities", params={"cl_code": "B4"})
        assert answer.status_code == 200
        assert len(answer.json()["data"]) == 30
        reporters = http.get("/comtrade/list_reporters").json()
        assert len(reporters["data"]) == 256, "HTTP results are not capped"
        partners = http.get("/comtrade/list_partners").json()["meta"]
        fetched = PackagedList.load(PACKAGE, "partnerAreas").fetched
        assert (partners["retrieved_at"], partners["vintage"]) == (
            f"{fetched:%Y-%m-%dT%H:%M:%SZ}",
            None,
        )
        refused = http.get("/comtrade/list_commodities", params={"cl_code": "BE"})
        assert refused.status_code == 422


# The packaged lists and the index of the reference files, with upstream's words.


@pytest.mark.parametrize("name", list(PACKAGED_LISTS))
def test_list_codes_returns_the_packaged_list(respx_mock: respx.MockRouter, name: str) -> None:
    """Every record, its value under the parameter's name, upstream's words where it has them."""
    packaged = PackagedList.load(PACKAGE, name)
    result = tasks.list_codes(name)
    assert not respx_mock.calls, "packaged: no upstream call"
    model = PACKAGED_LISTS[name]
    assert all(isinstance(row, model) for row in result.data)
    assert [
        {key: value for key, value in row.dump_upstream().items() if value is not None}
        for row in result.data
    ] == packaged.records
    # A value from the reference file carries the file's words; one the spec adds, none.
    added = {value for value, (decision, _) in _exceptions(name).items() if decision == "added"}
    for row in result.data:
        upstream = row.dump_upstream()
        words = [upstream[field] for field in TEXT_FIELDS[name]]
        assert all(words) if upstream[name] not in added else not any(words), upstream
    assert result.meta.endpoint == packaged.endpoint
    assert result.meta.retrieved_at == packaged.fetched
    assert (result.meta.vintage, result.meta.published_at, result.meta.total) == (None, None, None)
    assert result.meta.request == {"param": name}


def test_list_codes_carries_upstreams_words(respx_mock: respx.MockRouter) -> None:
    """``text`` and its kin under upstream's names; a value the spec adds stands alone."""

    def by_value(name: str) -> dict[str, dict[str, Any]]:
        rows = [row.model_dump() for row in tasks.list_codes(name).data]
        return {row.pop(next(iter(row))): row for row in rows}

    assert by_value("flowCode")["X"] == {"text": "Export"}
    assert by_value("flowCode")["MIF"] == {"text": None}, "added from the spec's description"
    assert by_value("motCode")["2100"] == {"text": "Sea"}
    assert by_value("customsCode")["C00"] == {"text": "TOTAL customs procedure codes"}
    assert by_value("mosCode")["Mode 1"] == {"text": "Cross-border"}
    assert by_value("qtyUnitCode")["8"] == {
        "qty_abbr": "kg",
        "qty_description": "Weight in kilograms",
    }
    assert by_value("clCode")["H6"]["variable"] == "Product [HS 2022]"
    assert by_value("clCode")["BE"] == {"variable": None, "description": None}
    assert by_value("typeCode") == {"C": {}, "S": {}}, "no file of upstream's words them"
    assert by_value("freqCode") == {"A": {"text": "Annual"}, "M": {"text": "Monthly"}}
    assert by_value("breakdownMode") == {"classic": {}, "plus": {}}
    assert list(by_value("aggregateBy"))[:2] == ["cmdCode", "period"]
    assert not respx_mock.calls


def test_list_codes_refuses_a_list_the_package_lacks(respx_mock: respx.MockRouter) -> None:
    """A parameter name, not an upstream code: ``InvalidRequestError``, not ``UnknownCode``."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.list_codes("flow_code")
    assert not isinstance(info.value, UnknownCode)
    message = str(info.value)
    assert message.startswith(
        "param 'flow_code' is not a list the package carries. Nothing was sent. Did you mean "
        "flowCode"
    )
    assert message.endswith(f"? It carries: {', '.join(PACKAGED_LISTS)}.")
    assert not respx_mock.calls


def test_list_classifications_returns_the_packaged_index(respx_mock: respx.MockRouter) -> None:
    packaged = PackagedList.load(PACKAGE, "ListofReferences")
    whole = tasks.list_classifications()
    assert not respx_mock.calls, "packaged: no upstream call"
    assert [row.dump_upstream() for row in whole.data] == packaged.records
    assert whole.meta.endpoint == "files/v1/app/reference/ListofReferences.json"
    assert whole.meta.retrieved_at == packaged.fetched
    assert (whole.meta.vintage, whole.meta.request) == (None, {})
    categories = [row.category for row in whole.data]
    assert {"flow", "reporter", "partner", "qtyunit", "mos", "customs", "mot"} <= set(categories)
    classifications = [c.removeprefix("cmd:") for c in categories if c.startswith("cmd:")]
    assert classifications == list(classification_files())
    [hs] = tasks.list_classifications(category="cmd:HS").data
    assert (hs.variable, hs.fileuri) == (
        "Product [HS]",
        "https://comtradeapi.un.org/files/v1/app/reference/HS.json",
    )
    flow = tasks.list_classifications(category="flow")
    assert [row.fileuri.rsplit("/", 1)[-1] for row in flow.data] == ["tradeRegimes.json"]
    assert flow.meta.request == {"category": "flow"}


def test_list_classifications_refuses_an_unknown_category(respx_mock: respx.MockRouter) -> None:
    with pytest.raises(UnknownCode) as info:
        tasks.list_classifications(category="cmd:hs")
    message = str(info.value)
    assert message.startswith(
        "'cmd:hs' is not a category in the packaged ListofReferences list (fetched "
        f"{_day('ListofReferences')}). Nothing was sent. Did you mean cmd:HS"
    )
    assert "list_classifications lists every category (over MCP, the tool" in message
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_list_codes_and_classifications_tools_end_to_end() -> None:
    """Snake_case on the tool, whole lists under the default cap: no cap of their own."""
    assert {"list_codes", "list_classifications"}.isdisjoint(tasks.MCP_CAPS)
    motion = json.loads(await mcp_call_text(server, "comtrade_list_codes", {"param": "motCode"}))
    assert motion["data"][:2] == [
        {"mot_code": "0", "text": "TOTAL modes of transport"},
        {"mot_code": "1000", "text": "Air"},
    ]
    assert motion["meta"]["endpoint"] == "files/v1/app/reference/ModeOfTransportCodes.json"
    assert motion["meta"]["request"] == {"param": "motCode"}
    assert "note" not in motion
    for name in PACKAGED_LISTS:
        whole = json.loads(await mcp_call_text(server, "comtrade_list_codes", {"param": name}))
        assert "note" not in whole, f"{name} reaches the agent whole"
        assert len(whole["data"]) == len(PackagedList.load(PACKAGE, name).records)
    refused = await mcp_call_text(server, "comtrade_list_codes", {"param": "flow_code"})
    assert refused.startswith("error: InvalidRequestError: param 'flow_code' is not a list")
    index = json.loads(await mcp_call_text(server, "comtrade_list_classifications", {}))
    assert "note" not in index
    assert len(index["data"]) == len(PackagedList.load(PACKAGE, "ListofReferences").records)
    h6 = json.loads(
        await mcp_call_text(server, "comtrade_list_classifications", {"category": "cmd:H6"})
    )
    assert [row["variable"] for row in h6["data"]] == ["Product [HS 2022]"]
    assert h6["meta"]["vintage"] is None


def test_list_codes_and_classifications_routes_end_to_end() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        units = http.get("/comtrade/list_codes", params={"param": "qtyUnitCode"})
        assert units.status_code == 200
        assert units.json()["data"][0] == {
            "qty_unit_code": "-1",
            "qty_abbr": "N/A",
            "qty_description": "Not available or not specified or no quantity.",
        }
        fetched = PackagedList.load(PACKAGE, "qtyUnitCode").fetched
        assert units.json()["meta"]["retrieved_at"] == f"{fetched:%Y-%m-%dT%H:%M:%SZ}"
        flows = http.get("/comtrade/list_codes", params={"param": "flowCode"}).json()["data"]
        assert {"flow_code": "XIF", "text": None} in flows
        assert http.get("/comtrade/list_codes", params={"param": "flows"}).status_code == 422
        customs = http.get("/comtrade/list_classifications", params={"category": "customs"})
        assert customs.status_code == 200
        assert [row["variable"] for row in customs.json()["data"]] == ["Customs Procedure Code"]
        refused = http.get("/comtrade/list_classifications", params={"category": "cmd"})
        assert refused.status_code == 422


# Datasets: getDa, getMetadata, getLiveUpdate. One call each, no count first.


def test_get_data_availability_for_one_reporter_and_period(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    route = replay_fixture("get_da", "ch_2023")
    result = tasks.get_data_availability("C", "A", "HS", reporter_code="757", period="2023")
    assert route.calls.last.request.url.path == "/data/v1/getDa/C/A/HS"
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_da" / "ch_2023.json")
    )
    assert result.meta.endpoint == "data/v1/getDa"
    assert result.meta.request == {
        "type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
        "period": "2023",
    }  # fmt: skip
    assert result.meta.published_at is None
    [dataset] = result.data
    assert dataset.dataset_code == 20757202301202100
    assert (dataset.reporter_code, dataset.period, dataset.reporter_iso) == (757, 2023, "CHE")
    assert (dataset.classification_code, dataset.classification_search_code) == ("H6", "HS")
    assert dataset.first_released == datetime(2024, 2, 2, 4, 52, 35, 216666)
    assert dataset.last_released == datetime(2024, 6, 7, 17, 13, 50, 536666)
    assert dataset.first_released.tzinfo is None
    assert dataset.total_records == 2_530_737
    assert dataset.is_extended_partner_code is True
    assert dataset.is_extended_flow_code is False


def test_get_data_availability_for_every_reporter(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_da", "all_reporters_2023")
    result = tasks.get_data_availability("C", "A", "HS", period="2023")
    assert len(result.data) == 169
    assert len({row.reporter_code for row in result.data}) == 169
    assert {row.period for row in result.data} == {2023}
    assert 757 in {row.reporter_code for row in result.data}
    assert all(isinstance(row.last_released, datetime) for row in result.data)


def test_a_period_nobody_reported_has_no_datasets(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_da", "nobody_1900")
    nobody = tasks.get_data_availability("C", "A", "HS", period="1900")
    assert (nobody.data, nobody.meta.names) == ([], {"freq_code": {"A": "Annual"}})


def test_get_data_availability_by_publication_date(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    route = replay_fixture("get_da", "ch_published_2024")
    result = tasks.get_data_availability(
        "C", "A", "HS", reporter_code="757", published_date_from="2024-01-01",
        published_date_to="2024-12-31",
    )  # fmt: skip
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_da" / "ch_published_2024.json")
    )
    released = [
        (row.period, row.first_released.year, row.last_released.year) for row in result.data
    ]
    assert released == [(2022, 2023, 2024), (2023, 2024, 2024)]


def test_get_data_availability_takes_more_than_12_periods(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    replay_fixture("get_da", "ch_13_periods")
    periods = list(range(2010, 2023))
    result = tasks.get_data_availability("C", "A", "HS", reporter_code="757", period=periods)
    assert sorted(row.period for row in result.data) == list(range(2010, 2023))
    assert len(respx_mock.calls) == 1


def test_dataset_arguments_are_checked_before_the_call(respx_mock: respx.MockRouter) -> None:
    """Each check in the order of the arguments, and the first problem is the refusal."""
    wrong = {
        "cl_code": "EBSDMX", "period": "2023-01", "published_date_from": "2024/01/01",
        "published_date_to": "2024-02-30",
    }  # fmt: skip
    first = [
        "'EBSDMX' is not a cl_code in the packaged clCode list",
        "period '2023-01' is neither a year",
        "published_date_from '2024/01/01' is not a day as YYYY-MM-DD",
        "published_date_to '2024-02-30' is not a day as YYYY-MM-DD",
    ]
    arguments: dict[str, Any] = {"cl_code": "HS", "reporter_code": "757"}
    for position in range(len(wrong)):
        given = {**arguments, **dict(list(wrong.items())[position:])}
        with pytest.raises(InvalidRequestError) as info:
            tasks.get_data_availability("C", "A", **given)
        message = str(info.value)
        assert message.startswith(first[position]), message
        assert message.count("Nothing was sent.") == 1
        for later in first[position + 1 :]:
            assert later not in message
    with pytest.raises(UnknownCode) as unknown:
        tasks.get_data_availability("C", "A", "HS", reporter_code="756", period="2023")
    assert str(unknown.value) == REFUSED_756
    with pytest.raises(UnknownCode, match="0 is not a reporter_code in the packaged Reporters"):
        tasks.get_metadata("C", "A", "HS", reporter_code="0")
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_get_da_refuses_the_specs_ebsdmx(replay_fixture: ReplayFixture) -> None:
    """Layer 1: EBSDMX is in the spec's clCode enum for getDa; upstream answers HTTP 400."""
    replay_fixture("get_da", "services_ebsdmx")
    with pytest.raises(InvalidRequestError, match="The field clCode is invalid"):
        await api.get_da("S", "A", "EBSDMX", reporter_code="757", period="2023")


def test_get_metadata_for_one_reporter_and_period(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    route = replay_fixture("get_metadata", "ch_2023")
    result = tasks.get_metadata("C", "A", "HS", reporter_code="757", period="2023")
    assert route.calls.last.request.url.path == "/data/v1/getMetadata/C/A/HS"
    assert sent_query(route) == {"reporterCode": "757", "period": "2023"}
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_metadata" / "ch_2023.json")
    )
    assert result.meta.endpoint == "data/v1/getMetadata"
    assert result.meta.request["reporter_code"] == "757"
    assert result.meta.published_at is None
    [dataset] = result.data
    assert (dataset.reporter_code, dataset.period, dataset.dataset_code) == (
        757,
        2023,
        20757202301202100,
    )
    first, revised = dataset.notes
    assert first.publication_note is not None
    assert first.publication_note.startswith("New Data")
    assert revised.publication_note is not None
    assert revised.publication_note.startswith("Revised Data")
    assert first.publication_date == datetime(2024, 2, 2, 5, 18, 25, 780000)
    assert revised.publication_date == datetime(2024, 6, 7, 18, 14, 53, 432741)
    assert revised.publication_date_short == date(2024, 6, 7)
    assert first.import_conv_factor == first.export_conv_factor == Decimal("1.11256298")
    assert (first.currency, first.trade_system, first.classification_code) == (
        "CHF",
        "Special",
        "H6",
    )
    assert (first.import_valuation, first.export_valuation) == ("CIF", "FOB")


def test_get_metadata_without_a_period_answers_every_period(
    replay_fixture: ReplayFixture,
) -> None:
    """reporterCode is honoured: only Switzerland's datasets come back."""
    route = replay_fixture("get_metadata", "ch_all_periods")
    result = tasks.get_metadata("C", "A", "HS", reporter_code="757")
    assert sent_query(route) == {"reporterCode": "757"}
    assert len(result.data) == 38
    assert {dataset.reporter_code for dataset in result.data} == {757}
    assert min(dataset.period for dataset in result.data) == 1988
    assert sum(len(dataset.notes) for dataset in result.data) == 42
    factors = [note.import_conv_factor for dataset in result.data for note in dataset.notes]
    assert all(isinstance(factor, Decimal) for factor in factors)


def test_get_metadata_answers_h6_as_hs(replay_fixture: ReplayFixture, fixtures_dir: Path) -> None:
    """H6 is not in the spec's clCode enum for getMetadata; upstream answers it like HS."""
    route = replay_fixture("get_metadata", "ch_2023_h6")
    h6 = tasks.get_metadata("C", "A", "H6", reporter_code="757", period="2023").data
    assert route.calls.last.request.url.path == "/data/v1/getMetadata/C/A/H6"
    fixture = load_fixture(fixtures_dir / "get_metadata" / "ch_2023.json")
    hs = json.loads(fixture.response.body)["data"]
    assert [MetadataDataset.model_validate(row) for row in hs] == h6


def test_get_live_update(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get_live_update", "latest")
    result = tasks.get_live_update()
    assert route.calls.last.request.url.path == "/data/v1/getLiveUpdate"
    assert not sent_query(route)
    assert result.meta.endpoint == "data/v1/getLiveUpdate"
    assert result.meta.request == {}
    assert result.meta.published_at is None
    assert len(result.data) == 50
    newest = result.data[0]
    assert newest.started_at == datetime(2026, 10, 22, 21, 27, 39, tzinfo=UTC)
    assert newest.completed_at == datetime(2026, 10, 22, 21, 24, 18, tzinfo=UTC)
    assert newest.last_updated == date(2026, 10, 22)
    assert newest.queued_at == datetime(2026, 10, 22, 23, 18, 33)
    assert (newest.reporter_code, newest.period, newest.size) == ("234", 202604, 21_285_480)
    assert (newest.status, newest.release_status) == ("Success", "Released")
    started = [row.started_at for row in result.data]
    assert started == sorted(started, reverse=True)  # type: ignore[type-var]
    assert "published_date" not in type(newest).model_fields


def _live_update_row(fixtures_dir: Path) -> dict[str, Any]:
    body = load_fixture(fixtures_dir / "get_live_update" / "latest.json").response.body
    row: dict[str, Any] = json.loads(body)["data"][0]
    return row


@pytest.mark.parametrize(
    ("field", "printed"),
    [
        ("startedAt", ""),
        ("completedAt", "soon"),
        ("lastUpdated", "Donnerstag, 22. Oktober 2026"),
        ("lastUpdated", "Friday, October 22, 2026"),
        ("queuedAt", "22.10.2026 23:18:33"),
        ("queuedAt", "13/22/2026 01:00:00 PM"),
    ],
)
def test_a_live_update_time_that_no_reading_keeps_fails_the_read(
    fixtures_dir: Path, field: str, printed: str
) -> None:
    """Each of the four times is read strictly: none turns into ``None`` where it does not parse.

    https://github.com/xippios/sdk-usda-esr/issues/60, part 3: a printed time is read into
    the type that keeps all it sends, and conventions §14, sentence 1, returns each value as
    upstream states it. The recorded row with one time changed is an input of the test, not
    an answer from UN Comtrade: no route serves it, and the model reads it.
    """
    row = _live_update_row(fixtures_dir)
    with pytest.raises(PydanticValidationError) as info:
        LiveUpdateRecord.model_validate({**row, field: printed})
    assert info.value.errors()[0]["loc"] == (field,)


def test_a_live_update_time_upstream_sent_null_stays_none(fixtures_dir: Path) -> None:
    """A time that upstream sends as null is no time, and reads as ``None``.

    The recorded row with its times set to null is an input of the test, not an answer from
    UN Comtrade: no route serves it, and the model reads it.
    """
    row = _live_update_row(fixtures_dir)
    nulls = dict.fromkeys(("startedAt", "completedAt", "lastUpdated", "queuedAt"))
    record = LiveUpdateRecord.model_validate({**row, **nulls})
    times = (record.started_at, record.completed_at, record.last_updated, record.queued_at)
    assert times == (None, None, None, None)
    assert (record.reporter_code, record.period, record.size) == ("234", 202604, 21_285_480)


@pytest.mark.anyio
async def test_a_live_update_answer_with_an_unread_time_names_the_operation(
    fixtures_dir: Path, respx_mock: respx.MockRouter
) -> None:
    """Core's parse error names ``data/v1/getLiveUpdate`` and carries the body.

    NOT RECORDED: the recorded ``get_live_update/latest.json`` with the first row's
    ``queuedAt`` in a German form, changed in memory, a form upstream was not seen to send
    (conventions §10, kind 4).
    """
    recorded = response_from_fixture(load_fixture(fixtures_dir / "get_live_update" / "latest.json"))
    body = json.loads(recorded.content)
    body["data"][0]["queuedAt"] = "22.10.2026 23:18:33"
    respx_mock.get(f"{BASE_URL}/data/v1/getLiveUpdate").mock(
        return_value=httpx.Response(200, json=body)
    )
    with pytest.raises(ValidationError) as info:
        await tasks.get_live_update_async()
    assert "data/v1/getLiveUpdate" in str(info.value)
    assert info.value.raw is not None


def test_the_live_update_times_read_their_recorded_forms(fixtures_dir: Path) -> None:
    """The twelve-hour clock of ``queuedAt`` around midnight and noon.

    The recorded row with ``queuedAt`` changed is an input of the test, not an answer from UN
    Comtrade: no route serves it, and the model reads it.
    """
    row = _live_update_row(fixtures_dir)
    midnight = LiveUpdateRecord.model_validate({**row, "queuedAt": "10/22/2026 12:05:00 AM"})
    noon = LiveUpdateRecord.model_validate({**row, "queuedAt": "10/22/2026 12:05:00 PM"})
    assert midnight.queued_at == datetime(2026, 10, 22, 0, 5)
    assert noon.queued_at == datetime(2026, 10, 22, 12, 5)


def test_live_update_times_do_not_depend_on_the_locale(fixtures_dir: Path) -> None:
    """Parsed from fixed English tables; checked under a German LC_TIME where one exists."""
    import locale

    previous = locale.setlocale(locale.LC_TIME)
    for name in ("de_DE.UTF-8", "de_DE.utf8", "de_CH.UTF-8", "fr_FR.UTF-8"):
        try:
            locale.setlocale(locale.LC_TIME, name)
            break
        except locale.Error:
            continue
    else:
        pytest.skip("no non-English LC_TIME locale is installed")
    try:
        record = LiveUpdateRecord.model_validate(_live_update_row(fixtures_dir))
    finally:
        locale.setlocale(locale.LC_TIME, previous)
    assert record.last_updated == date(2026, 10, 22)
    assert record.queued_at == datetime(2026, 10, 22, 23, 18, 33)


@pytest.mark.anyio
async def test_live_updates_count_is_not_the_number_of_rows(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_live_update", "latest")
    response = (await api.get_live_update()).payload
    assert (response.count, len(response.data)) == (174, 50)


@pytest.mark.anyio
async def test_dataset_tools_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_da", "ch_2023")
    replay_fixture("get_metadata", "ch_2023")
    replay_fixture("get_live_update", "latest")
    query = {"type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
             "period": "2023"}  # fmt: skip
    availability = await mcp_call(server, "comtrade_get_data_availability", query)
    [dataset] = availability["data"]
    assert dataset["dataset_code"] == 20757202301202100
    assert dataset["first_released"] == "2024-02-02T04:52:35.216666"
    assert dataset["first_released_text"] == "2024-02-02T04:52:35.2166667"
    assert availability["meta"]["endpoint"] == "data/v1/getDa"
    metadata = await mcp_call(server, "comtrade_get_metadata", query)
    assert metadata["data"][0]["notes"][0]["import_conv_factor"] == 1.11256298
    assert metadata["data"][0]["notes"][1]["publication_date_short"] == "2024-06-07"
    assert metadata["data"][0]["notes"][1]["publication_date_text"] == "2024-06-07T18:14:53.4327411"
    live = await mcp_call(server, "comtrade_get_live_update", {})
    assert len(live["data"]) == 50
    assert live["data"][0]["started_at"] == "2026-10-22T21:27:39Z"
    assert live["data"][0]["last_updated"] == "2026-10-22"
    refused = await mcp_call_text(
        server, "comtrade_get_data_availability", {**query, "reporter_code": "756"}
    )
    assert refused == f"error: UnknownCode: {REFUSED_756}"


def test_dataset_routes_end_to_end(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    replay_fixture("get_da", "ch_2023")
    replay_fixture("get_live_update", "latest")
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        query = {"type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
                 "period": "2023"}  # fmt: skip
        answer = http.post("/comtrade/get_data_availability", json=query)
        assert answer.status_code == 200
        assert answer.json()["data"][0]["total_records"] == 2530737
        assert len(http.get("/comtrade/get_live_update").json()["data"]) == 50
        refused = http.post("/comtrade/get_metadata", json={**query, "period": "2023-01"})
        assert refused.status_code == 422


# The list tasks' search: by code, ISO alpha-3 or text, in the packaged tables or a fetched file.


def test_the_list_tasks_search_code_iso3_and_text(respx_mock: respx.MockRouter) -> None:
    assert [row.reporter_code for row in tasks.list_reporters(search="switz").data] == [757]
    assert [row.reporter_code for row in tasks.list_reporters(search="757").data] == [757]
    by_iso3 = tasks.list_reporters(search="che")
    assert [row.reporter_code for row in by_iso3.data] == [690, 757], "Seychelles by its name"
    assert by_iso3.meta.request == {"search": "che"}
    assert (by_iso3.meta.retrieved_at, by_iso3.meta.vintage) == (
        PackagedList.load(PACKAGE, "Reporters").fetched,
        None,
    )
    germany = tasks.list_reporters(search="GERMANY").data
    assert sorted(row.reporter_code for row in germany) == [276, 278, 280]
    world = tasks.list_partners(search="W00")
    assert [row.partner_code for row in world.data] == [0]
    assert world.meta.request == {"search": "W00"}
    usa = tasks.list_partners(search="usa").data
    assert sorted(row.partner_code for row in usa) == [840, 841, 842]
    assert tasks.list_partners(search="no such area").data == []
    whole = tasks.list_reporters()
    assert (len(whole.data), whole.meta.request) == (256, {})
    assert len(tasks.list_partners().data) == 310
    assert not respx_mock.calls, "packaged: no upstream call"


def test_list_commodities_searches_the_fetched_file(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("reference", "b4")
    food = tasks.list_commodities("B4", search="FOOD")
    assert [row.id for row in food.data] == ["1", "11", "12", "111", "112", "121", "122"]
    assert food.meta.request == {"cl_code": "B4", "search": "FOOD"}
    by_code = tasks.list_commodities("B4", search="52")
    assert [row.id for row in by_code.data] == ["52", "521", "522"]
    assert len(tasks.list_commodities("B4").data) == 30
    assert route.call_count == 1, "one fetch, kept for the process"


@pytest.mark.anyio
async def test_list_search_tools_end_to_end(respx_mock: respx.MockRouter) -> None:
    reporters = await mcp_call(server, "comtrade_list_reporters", {"search": "switz"})
    assert [row["reporter_code"] for row in reporters["data"]] == [757]
    assert reporters["meta"]["request"] == {"search": "switz"}
    assert "note" not in reporters
    assert not respx_mock.calls, "packaged: no upstream call"


def test_list_search_route_end_to_end() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        answer = http.get("/comtrade/list_partners", params={"search": "world"}).json()
        assert [row["partner_code"] for row in answer["data"]] == [0]
        assert answer["meta"]["request"] == {"search": "world"}


# The Tools operations, tools/v1/getTradeBalance and tools/v1/getBilateralData, recorded
# on 2026-10-28 under tests/fixtures/get_trade_balance/ and get_bilateral_data/.

FIXTURES = Path(__file__).resolve().parent / "fixtures"

BY_QUERY = ["reporterCode", "period", "partnerCode", "cmdCode"]
"""``match_params`` of a Tools fixture: the areas, periods and product the test sends."""

CH_WORLD_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "HS",
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": "TOTAL",
}
"""Switzerland's trade with the World in 2023, all goods, as ``get_trade_balance`` takes it."""

CH_US_EXPORTS_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "HS",
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "842",
    "cmd_code": "TOTAL",
    "flow_code": "X",
}
"""Switzerland's 2023 exports to the USA, all goods, as ``get_bilateral_data`` takes it."""


def _tools_body(wrapper: str, case: str) -> dict[str, Any]:
    """The decoded body of a recorded Tools answer."""
    body: dict[str, Any] = json.loads(
        load_fixture(FIXTURES / wrapper / f"{case}.json").response.body
    )
    return body


def _recorded(wrapper: str, case: str) -> dict[str, str]:
    return recorded_query(load_fixture(FIXTURES / wrapper / f"{case}.json"))


def _total_row[R: (TradeBalanceRecord, TradeDataRecord)](rows: list[R]) -> R:
    return next(
        row for row in rows if (row.customs_code, row.mot_code, row.partner2_code) == TOTAL_ROW
    )


def test_get_trade_balance_puts_exports_beside_imports(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get_trade_balance", "ch_world_2023_include_desc", match_params=BY_QUERY)
    result = tasks.get_trade_balance(**CH_WORLD_2023, include_desc=True)
    assert route.call_count == 1
    assert httpx.URL(sent_urls(route)[-1]).path == "/tools/v1/getTradeBalance/C/A/HS"
    assert sent_query(route) == _recorded("get_trade_balance", "ch_world_2023_include_desc")
    assert result.meta.source == "comtrade"
    assert result.meta.endpoint == "tools/v1/getTradeBalance"
    assert result.meta.request == {**CH_WORLD_2023, "include_desc": True}
    assert result.meta.total == len(result.data) == 48
    assert (result.meta.published_at, result.meta.vintage) == (None, None)
    raw = _tools_body("get_trade_balance", "ch_world_2023_include_desc")["data"]
    for row, record in zip(result.data, raw, strict=True):
        assert isinstance(row, TradeBalanceRecord)
        assert_projection(row, TradeBalanceRecord.model_validate(record))
    total = _total_row(result.data)
    assert total.primary_value_x == total.fobvalue_x == Decimal("419922543423.509")
    assert total.primary_value_m == total.cifvalue_m == Decimal("365372487609.004")
    assert (total.cifvalue_x, total.fobvalue_m) == (None, None)
    assert total.primary_value_bal == Decimal("54550055814.504944")
    assert total.primary_value_bal != total.primary_value_x - total.primary_value_m, (
        "upstream's value, passed through, not computed"
    )
    assert (total.reporter_iso, total.reporter_desc) == ("CHE", "Switzerland")
    assert (total.partner_desc, total.cmd_desc, total.customs_desc) == (
        "World",
        "All Commodities",
        "TOTAL CPC",
    )
    assert (total.is_reported, total.is_aggregate) == (False, True)
    assert "flow_code" not in TradeBalanceRecord.model_fields


def test_trade_balance_exports_are_get_datas_exports(fixtures_dir: Path) -> None:
    """Same query, same reporter: the X column is ``data/v1/get``'s export total."""
    tools = [
        TradeBalanceRecord.model_validate(row)
        for row in _tools_body("get_trade_balance", "ch_world_2023_include_desc")["data"]
    ]
    exports = _total_row(_records(fixtures_dir, "ch_exports_2023"))
    assert _total_row(tools).primary_value_x == exports.primary_value


def test_trade_balance_without_breakdown_mode_gives_every_breakdown(
    replay_fixture: ReplayFixture,
) -> None:
    classic = replay_fixture(
        "get_trade_balance",
        "ch_world_2023_include_desc_breakdown_mode_classic",
        match_params=["breakdownMode"],
    )
    default = replay_fixture(
        "get_trade_balance", "ch_world_2023_include_desc", match_params=BY_QUERY
    )
    every = tasks.get_trade_balance(**CH_WORLD_2023, include_desc=True).data
    [total] = tasks.get_trade_balance(
        **CH_WORLD_2023, breakdown_mode="classic", include_desc=True
    ).data
    assert classic.call_count == default.call_count == 1
    assert "breakdownMode" not in sent_query(default)
    assert sent_query(classic)["breakdownMode"] == "classic"
    assert len({(row.customs_code, row.mot_code, row.partner2_code) for row in every}) == 48
    assert (total.customs_code, total.mot_code, total.partner2_code) == TOTAL_ROW
    assert total == _total_row(every)


def test_trade_balance_nothing_matches_is_an_empty_list(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get_trade_balance", "ch_world_1900_empty", match_params=BY_QUERY)
    result = tasks.get_trade_balance(**{**CH_WORLD_2023, "period": "1900"})
    assert (result.data, result.meta.total) == ([], 0)
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}
    assert result.meta.names["partner_code"] == {"0": "World"}
    assert sent_query(route) == _recorded("get_trade_balance", "ch_world_1900_empty")


def _tools_refused(respx_mock: respx.MockRouter, call: Callable[[], object]) -> str:
    with pytest.raises(InvalidRequestError) as info:
        call()
    assert not respx_mock.calls, "refused before any call"
    return str(info.value)


THIRTEEN = [str(year) for year in range(2010, 2023)]


def test_trade_balance_takes_12_periods(respx_mock: respx.MockRouter) -> None:
    message = _tools_refused(
        respx_mock, lambda: tasks.get_trade_balance(**{**CH_WORLD_2023, "period": THIRTEEN})
    )
    assert message.startswith("period lists 13 periods; UN Comtrade takes at most 12 per call")


@pytest.mark.anyio
async def test_upstream_refuses_13_periods_on_trade_balance(replay_fixture: ReplayFixture) -> None:
    """Layer 1, past the task's check: HTTP 400, as ``data/v1/get`` answers."""
    replay_fixture("get_trade_balance", "ch_world_13_periods", match_params=["period"])
    with pytest.raises(InvalidRequestError, match="Maximum number of periods is 12"):
        await api.get_trade_balance(
            "C", "A", "HS", reporter_code="757", period=",".join(THIRTEEN), partner_code="0",
            cmd_code="TOTAL", breakdown_mode="classic",
        )  # fmt: skip


def test_count_only_counts_nothing_on_the_tools() -> None:
    """``countOnly``, which the Tools spec does not list: no count on either operation."""
    counted = _tools_body("get_trade_balance", "count_only_ch_world_2023")
    rows = _tools_body("get_trade_balance", "ch_world_2023_include_desc")
    assert _recorded("get_trade_balance", "count_only_ch_world_2023")["countOnly"] == "true"
    assert (counted["count"], counted["error"]) == (0, "")
    assert isinstance(counted["data"], dict), "a placeholder record, as data/v1/get's count"
    assert rows["count"] == 48, "the same query answers 48 rows"
    ignored = _tools_body("get_bilateral_data", "count_only_ch_us_exports_2023")
    plain = _tools_body("get_bilateral_data", "ch_us_exports_2023")
    assert _recorded("get_bilateral_data", "count_only_ch_us_exports_2023")["countOnly"] == "true"
    assert (ignored["count"], ignored["data"]) == (plain["count"], plain["data"])


def test_tools_queries_name_an_area_and_a_product(respx_mock: respx.MockRouter) -> None:
    """No count to check a query's size first, so the arguments bound it."""
    balance = _tools_refused(
        respx_mock, lambda: tasks.get_trade_balance("C", "A", "HS", period="2023", cmd_code="TOTAL")
    )
    assert balance.startswith("get_trade_balance needs reporter_code or partner_code, and cmd_code")
    assert "countOnly answered 0 for a query of 48 rows" in balance
    bilateral = _tools_refused(
        respx_mock, lambda: tasks.get_bilateral_data("C", "A", "HS", reporter_code="757")
    )
    assert bilateral.startswith("get_bilateral_data needs reporter_code or partner_code")
    by_partner = validate_bilateral_data(**{**CH_US_EXPORTS_2023, "reporter_code": None})
    assert "reporter_code" not in by_partner, "a partner bounds it too"


@pytest.mark.parametrize(
    ("argument", "value", "list_name"),
    [
        ("customs_code", ["C00", "C16"], "customsCode"),
        ("mot_code", ["0", "9"], "motCode"),
        ("partner2_code", ["0", "9999"], "partnerAreas"),
    ],
)
def test_trade_balance_refuses_an_unknown_dimension_code(
    argument: str, value: list[str], list_name: str
) -> None:
    """``validate_get``'s ``UnknownCode`` for the breakdowns getTradeBalance takes too."""
    with pytest.raises(UnknownCode) as info:
        validate_trade_balance(**{**CH_WORLD_2023, argument: value})
    last = value[-1]
    unknown = int(last) if list_name == "partnerAreas" else last
    assert (info.value.param, info.value.value, info.value.list_name) == (
        argument,
        unknown,
        list_name,
    )
    assert info.value.fetched == PackagedList.load(PACKAGE, list_name).fetched


def test_tools_refuse_an_unknown_area_before_the_call(respx_mock: respx.MockRouter) -> None:
    with pytest.raises(UnknownCode) as balance:
        tasks.get_trade_balance(**{**CH_WORLD_2023, "reporter_code": "756"})
    assert str(balance.value) == REFUSED_756
    with pytest.raises(UnknownCode) as bilateral:
        tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "partner_code": [842, 9999]})
    assert (bilateral.value.param, bilateral.value.value, bilateral.value.list_name) == (
        "partner_code",
        9999,
        "partnerAreas",
    )
    assert not respx_mock.calls


@pytest.mark.parametrize("cl_code", ["BE4", "BE5", "EBSDMX"])
def test_tools_check_the_classification_against_the_packaged_list(cl_code: str) -> None:
    """In the Tools spec's enum, not in the package's list: refused before the call."""
    for validate in (validate_trade_balance, validate_bilateral_data):
        with pytest.raises(UnknownCode, match=f"'{cl_code}' is not a cl_code in the packaged"):
            validate(**{**CH_WORLD_2023, "cl_code": cl_code})


def test_tools_take_the_editions_the_tools_spec_does_not_list() -> None:
    assert validate_trade_balance(**{**CH_WORLD_2023, "cl_code": "H6"})["cl_code"] == "H6"
    assert validate_bilateral_data(**{**CH_US_EXPORTS_2023, "cl_code": "B5"})["cl_code"] == "B5"


def test_get_bilateral_data_puts_the_mirror_beside_the_reported_figures(
    replay_fixture: ReplayFixture,
) -> None:
    route = replay_fixture(
        "get_bilateral_data",
        "ch_us_exports_2023_include_desc",
        match_params=[*BY_QUERY, "flowCode"],
    )
    result = tasks.get_bilateral_data(**CH_US_EXPORTS_2023, include_desc=True)
    assert httpx.URL(sent_urls(route)[-1]).path == "/tools/v1/getBilateralData/C/A/HS"
    assert sent_query(route) == _recorded("get_bilateral_data", "ch_us_exports_2023_include_desc")
    assert result.meta.endpoint == "tools/v1/getBilateralData"
    assert result.meta.request == {**CH_US_EXPORTS_2023, "include_desc": True}
    assert result.meta.total == 1
    assert (result.meta.published_at, result.meta.vintage) == (None, None)
    body = _tools_body("get_bilateral_data", "ch_us_exports_2023_include_desc")
    assert isinstance(result.data, BilateralData), "not a list: the note travels with the rows"
    assert_projection(result.data, BilateralDataResponse.model_validate(body))
    assert result.data.timestamp_requested == datetime(2026, 10, 28, 16, 14, 25, 593000, tzinfo=UTC)
    assert result.data.note == body["note"]
    assert result.data.note is not None
    assert result.data.note.startswith("EXPERIMENTAL: We have good news! There is no data gap")
    [row] = result.data.data
    [raw] = body["data"]
    assert isinstance(row, BilateralDataRecord)
    assert_projection(row, BilateralDataRecord.model_validate(raw))
    assert (row.reporter_code, row.partner_code, row.flow_code, row.period) == (
        757,
        842,
        "X",
        "2023",
    )
    assert row.primary_value == row.fobvalue == Decimal("62852531481.607")
    assert row.mirror_primary_value == Decimal("52815436548.0")
    assert row.primary_value_disc == Decimal("-0.15969277126959047")
    relative = (row.mirror_primary_value - row.primary_value) / row.primary_value
    assert float(row.primary_value_disc) == pytest.approx(float(relative), rel=1e-12), (
        "observed, not stated: a relative difference, passed through"
    )
    assert (row.mirror2_primary_value, row.mirror2_qty, row.mirror2_qty_unit_code) == (
        Decimal(0),
        None,
        None,
    )
    assert (row.customs_code, row.mot_code) == ("C00", 0), "classic mode only"
    assert (row.reporter_iso, row.reporter_desc, row.partner_desc) == (None, None, None)
    assert (row.is_extended_partner_code, row.is_extended_partner2_code) == (True, False)


def test_bilateral_include_desc_changes_nothing(replay_fixture: ReplayFixture) -> None:
    with_desc = replay_fixture(
        "get_bilateral_data", "ch_us_exports_2023_include_desc", match_params=["includeDesc"]
    )
    without = replay_fixture(
        "get_bilateral_data", "ch_us_exports_2023", match_params=[*BY_QUERY, "flowCode"]
    )
    described = tasks.get_bilateral_data(**CH_US_EXPORTS_2023, include_desc=True).data
    plain = tasks.get_bilateral_data(**CH_US_EXPORTS_2023).data
    assert with_desc.call_count == without.call_count == 1
    assert sent_query(without) == _recorded("get_bilateral_data", "ch_us_exports_2023")
    assert (described.data, described.note) == (plain.data, plain.note)
    assert described.timestamp_requested != plain.timestamp_requested, "two answers"


def test_a_partner_with_a_data_gap_has_a_mirror_of_zero(replay_fixture: ReplayFixture) -> None:
    """The note counts the partners with a gap and names none; the mirror of 0 shows one.

    That Afghanistan is one of the two is inferred from the counts, not stated: DPRK alone
    counts 1, the USA alone none.
    """
    replay_fixture("get_bilateral_data", "ch_us_kp_af_exports_2023", match_params=BY_QUERY)
    result = tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "partner_code": [842, 408, 4]})
    assert result.data.note is not None
    assert "we've identified a data gap for 2 partner(s)" in result.data.note
    assert "Afghanistan" not in result.data.note, "no partner named"
    kp_alone = _tools_body("get_bilateral_data", "ch_kp_exports_2023_include_desc")["note"]
    us_alone = _tools_body("get_bilateral_data", "ch_us_exports_2023")["note"]
    assert "a data gap for 1 partner(s)" in kp_alone
    assert "There is no data gap" in us_alone
    assert [row.partner_code for row in result.data.data] == [842, 4], "no row for 408"
    afghanistan = result.data.data[1]
    assert afghanistan.primary_value == Decimal("5718328.953")
    assert afghanistan.mirror_primary_value == 0
    assert afghanistan.primary_value_disc == -1
    assert (afghanistan.mirror_qty, afghanistan.mirror_qty_unit_code) == (None, None)
    assert afghanistan.is_extended_partner_code is False


def test_a_pair_without_data_has_no_row(replay_fixture: ReplayFixture, fixtures_dir: Path) -> None:
    """Switzerland reported no 2023 exports to DPRK (408): ``data/v1/get`` answers none too."""
    route = replay_fixture(
        "get_bilateral_data", "ch_kp_exports_2023_include_desc", match_params=BY_QUERY
    )
    result = tasks.get_bilateral_data(
        **{**CH_US_EXPORTS_2023, "partner_code": "408"}, include_desc=True
    )
    assert (result.data.data, result.meta.total) == ([], 0)
    assert result.meta.names["partner_code"] == {"408": "Dem. People's Rep. of Korea"}
    assert result.meta.names["flow_code"] == {"X": "Export"}
    assert result.data.note is not None
    assert "we've identified a data gap for 1 partner(s)" in result.data.note
    assert sent_query(route) == _recorded("get_bilateral_data", "ch_kp_exports_2023_include_desc")
    assert _rows(fixtures_dir, "ch_kp_exports_2023_totals") == []


def test_bilateral_data_takes_more_than_12_periods(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture(
        "get_bilateral_data", "ch_us_exports_13_periods", match_params=["period"]
    )
    result = tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "period": THIRTEEN})
    assert route.call_count == 1
    assert [row.period for row in result.data.data] == THIRTEEN
    assert result.meta.total == 13
    assert {row.classification_code for row in result.data.data} == {"H3", "H4", "H5", "H6"}
    assert result.data.note is not None
    assert result.data.note.startswith("EXPERIMENTAL: We have good news!")


@pytest.mark.anyio
async def test_a_bilateral_answer_over_its_cap_keeps_the_note_beside_the_rows_that_fit(
    replay_fixture: ReplayFixture,
) -> None:
    """Over MCP, a ``BilateralData`` over its byte cap is cut by its rows, its note kept.

    Core 0.4.0 cuts the rows of a result whose data is a model holding one list
    (https://github.com/xippios/sdk-core/issues/131), where 0.3.0 sent such an answer as a
    note and a text preview. The thirteen recorded periods fit the default 64 KB, so a
    server built from ``build()`` with an 8 KB cap on the tool shows the cut.
    """
    replay_fixture("get_bilateral_data", "ch_us_exports_13_periods", match_params=["period"])
    cap = ResultCap(max_rows=200, max_bytes=8_000)
    small = dataclasses.replace(build(), caps={**tasks.MCP_CAPS, "get_bilateral_data": cap})
    arguments = {**CH_US_EXPORTS_2023, "period": THIRTEEN}
    answer = json.loads(
        await mcp_call_text(build_server(small), "comtrade_get_bilateral_data", arguments)
    )
    assert set(answer["data"]) == {"timestamp_requested", "note", "data"}
    assert answer["data"]["note"].startswith("EXPERIMENTAL: We have good news!")
    shown = len(answer["data"]["data"])
    assert 0 < shown < 13
    assert answer["note"].startswith(f"showing {shown} of 13 rows (cap: 200 rows or 8000 bytes)")


def test_bilateral_data_takes_one_flow(respx_mock: respx.MockRouter) -> None:
    both = _tools_refused(
        respx_mock,
        lambda: tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "flow_code": "M,X"}),
    )
    assert "flow_code 'M,X' must be one flow, 'M' or 'X'" in both
    listed = _tools_refused(
        respx_mock,
        lambda: tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "flow_code": ["M", "X"]}),
    )
    assert listed.startswith("flow_code ['M', 'X'] must be one flow, 'M' or 'X'")
    re_exports = _tools_refused(
        respx_mock,
        lambda: tasks.get_bilateral_data(**{**CH_US_EXPORTS_2023, "flow_code": "RX"}),
    )
    assert re_exports == (
        "flow_code 'RX' is not a flowCode getBilateralData takes: it takes 'M' or 'X'. "
        "Nothing was sent."
    )


@pytest.mark.anyio
async def test_upstream_refuses_two_flows_on_bilateral_data(replay_fixture: ReplayFixture) -> None:
    """Layer 1: the spec's description reads csv, its enum and upstream take one flow."""
    replay_fixture("get_bilateral_data", "ch_us_2023_flow_code_m_x", match_params=["flowCode"])
    with pytest.raises(InvalidRequestError) as info:
        await api.get_bilateral_data(
            "C", "A", "HS", reporter_code="757", period="2023", partner_code="842",
            cmd_code="TOTAL", flow_code="M,X",
        )  # fmt: skip
    assert "Invalid parameter value" in str(info.value)
    assert "The field flowCode is invalid" in str(info.value)


@pytest.mark.anyio
async def test_the_bilateral_envelope_has_a_utc_timestamp_and_a_note(
    replay_fixture: ReplayFixture,
) -> None:
    """Layer 1: ``timestampRequested`` is UTC per the spec; the note's wording varies."""
    replay_fixture("get_bilateral_data", "ch_us_kp_af_exports_2023", match_params=BY_QUERY)
    gap = (await api.get_bilateral_data(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="842,408,4",
        cmd_code="TOTAL", flow_code="X",
    )).payload  # fmt: skip
    assert gap.timestamp_requested == datetime(2026, 10, 28, 16, 17, 21, 134000, tzinfo=UTC)
    assert gap.note is not None
    assert gap.note.startswith(
        "EXPERIMENTAL: In reviewing the selection criteria, we've identified a data gap for "
        "2 partner(s)"
    )
    assert (gap.count, len(gap.data), gap.error) == (2, 2, "")
    no_gap = _tools_body("get_bilateral_data", "ch_us_exports_2023")
    assert no_gap["note"].startswith("EXPERIMENTAL: We have good news! There is no data gap")
    assert no_gap["timestampRequested"] == "2026-10-28 16:15:58.965"


def test_a_bilateral_answer_without_note_or_timestamp_reads_none() -> None:
    """Constructed, not recorded: every recorded answer carried both; the spec requires neither."""
    body = _tools_body("get_bilateral_data", "ch_us_exports_2023")
    bare = {key: value for key, value in body.items() if key not in {"note", "timestampRequested"}}
    projected = BilateralData.project(BilateralDataResponse.model_validate(bare))
    assert (projected.note, projected.timestamp_requested) == (None, None)
    assert len(projected.data) == 1
    assert set(BilateralData.model_fields) == {"timestamp_requested", "note", "data"}


@pytest.mark.anyio
async def test_tools_end_to_end_over_mcp(replay_fixture: ReplayFixture) -> None:
    replay_fixture(
        "get_trade_balance",
        "ch_world_2023_include_desc_breakdown_mode_classic",
        match_params=["breakdownMode"],
    )
    replay_fixture("get_bilateral_data", "ch_us_exports_2023", match_params=BY_QUERY)
    balance = json.loads(
        await mcp_call_text(
            server,
            "comtrade_get_trade_balance",
            {**CH_WORLD_2023, "breakdown_mode": "classic", "include_desc": True},
        )
    )
    [total] = balance["data"]
    assert total["primary_value_x"] == 419922543423.509
    assert total["primary_value_bal"] == 54550055814.504944
    assert (balance["meta"]["endpoint"], balance["meta"]["total"]) == (
        "tools/v1/getTradeBalance",
        1,
    )
    bilateral = json.loads(
        await mcp_call_text(server, "comtrade_get_bilateral_data", CH_US_EXPORTS_2023)
    )
    assert set(bilateral["data"]) == {"timestamp_requested", "note", "data"}
    assert bilateral["data"]["note"].startswith("EXPERIMENTAL: We have good news!")
    assert bilateral["data"]["timestamp_requested"] == "2026-10-28T16:15:58.965000Z"
    [row] = bilateral["data"]["data"]
    assert (row["primary_value"], row["mirror_primary_value"]) == (62852531481.607, 52815436548.0)
    assert bilateral["meta"]["request"] == CH_US_EXPORTS_2023
    assert "note" not in bilateral, "within the cap: nothing cut"
    refused = await mcp_call_text(
        server, "comtrade_get_trade_balance", {**CH_WORLD_2023, "reporter_code": "756"}
    )
    assert refused == f"error: UnknownCode: {REFUSED_756}"
    two_flows = await mcp_call_text(
        server, "comtrade_get_bilateral_data", {**CH_US_EXPORTS_2023, "flow_code": "M,X"}
    )
    assert two_flows.startswith("error: InvalidRequestError: flow_code 'M,X' must be one flow")


def test_tools_routes_end_to_end(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    balance_route = replay_fixture(
        "get_trade_balance",
        "ch_world_2023_include_desc_breakdown_mode_classic",
        match_params=["breakdownMode"],
    )
    bilateral_route = replay_fixture(
        "get_bilateral_data", "ch_us_exports_2023", match_params=BY_QUERY
    )
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        balance = http.post(
            "/comtrade/get_trade_balance",
            json={**CH_WORLD_2023, "breakdown_mode": "classic", "include_desc": True},
        )
        assert balance.status_code == 200
        [total] = balance.json()["data"]
        assert (total["primary_value_m"], total["reporter_desc"]) == (
            365372487609.004,
            "Switzerland",
        )
        bilateral = http.post("/comtrade/get_bilateral_data", json=CH_US_EXPORTS_2023)
        assert bilateral.status_code == 200
        body = bilateral.json()
        assert body["data"]["data"][0]["primary_value_disc"] == -0.15969277126959047
        assert body["data"]["note"].startswith("EXPERIMENTAL: We have good news!")
        assert body["data"]["timestamp_requested"] == "2026-10-28T16:15:58.965000Z"
        assert body["meta"]["total"] == 1
        refused = http.post(
            "/comtrade/get_bilateral_data", json={**CH_US_EXPORTS_2023, "flow_code": "M,X"}
        )
        assert refused.status_code == 422
    assert balance_route.call_count == bilateral_route.call_count == 1


# Public operations: getComtradeReleases and getWorldShare. Keyless (auth=None), uncached.

BY_WORLD_SHARE = ["period", "reporterCode"]
"""``match_params`` of a world share fixture for one reporter: several share one path."""

CH_WORLD_SHARE_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "period": "2023",
    "reporter_code": "757",
}
"""Switzerland's share of world goods trade in 2023, ``get_world_share/ch_2023.json``."""

KEY_HEADER = "Ocp-Apim-Subscription-Key"


def _raw_rows(fixtures_dir: Path, endpoint: str, case: str) -> list[dict[str, Any]]:
    body = load_fixture(fixtures_dir / endpoint / f"{case}.json").response.body
    rows: list[dict[str, Any]] = json.loads(body)["data"]
    return rows


def test_get_comtrade_releases(replay_fixture: ReplayFixture, fixtures_dir: Path) -> None:
    route = replay_fixture("get_comtrade_releases", "calendar")
    result = tasks.get_comtrade_releases()
    assert route.calls.last.request.url.path == "/public/v1/getComtradeReleases"
    assert not sent_query(route)
    assert KEY_HEADER not in route.calls.last.request.headers
    assert result.meta.endpoint == "public/v1/getComtradeReleases"
    assert result.meta.request == {}
    assert result.meta.total == len(result.data) == 38
    assert (result.meta.published_at, result.meta.vintage) == (None, None)
    raw = _raw_rows(fixtures_dir, "get_comtrade_releases", "calendar")
    for row, upstream in zip(result.data, raw, strict=True):
        assert_projection(row, ComtradeRelease.model_validate(upstream))
    newest = result.data[0]
    assert (newest.reporter_code, newest.flag_code, newest.nr) == (51, "AM", "N")
    assert newest.dataset_desc == "Armenia CM 202607"
    assert newest.date_release == datetime(2026, 10, 28)
    assert newest.date_release.tzinfo is None
    released = [row.date_release for row in result.data]
    assert released == sorted(released, reverse=True), "newest first"
    assert (released[-1], released[0]) == (datetime(2026, 10, 22), datetime(2026, 10, 28))
    assert all((day.hour, day.minute, day.second) == (0, 0, 0) for day in released)
    assert {row.nr for row in result.data} == {"N", "R"}
    switzerland = [row.dataset_desc for row in result.data if row.reporter_code == 757]
    assert switzerland == ["Switzerland CM 202601", "Switzerland CM 202602"]
    assert {row.flag_code for row in result.data if row.reporter_code == 757} == {"CH"}


def test_public_answers_are_never_cached(replay_fixture: ReplayFixture) -> None:
    """The cache keeps the reference files only: a calendar always comes from upstream."""
    releases = replay_fixture("get_comtrade_releases", "calendar")
    share = replay_fixture("get_world_share", "ch_2023", match_params=BY_WORLD_SHARE)
    for _ in range(2):
        tasks.get_comtrade_releases()
        tasks.get_world_share(**CH_WORLD_SHARE_2023)
    assert (releases.call_count, share.call_count) == (2, 2)


def test_the_public_operations_send_no_key(replay_fixture: ReplayFixture) -> None:
    """auth=None: a keyed call sends the placeholder, these send no key at all."""
    releases = replay_fixture("get_comtrade_releases", "calendar")
    share = replay_fixture("get_world_share", "ch_2023", match_params=BY_WORLD_SHARE)
    tasks.get_comtrade_releases()
    tasks.get_world_share(**CH_WORLD_SHARE_2023)
    for route in (releases, share):
        assert KEY_HEADER not in route.calls.last.request.headers
        assert "subscription-key" not in sent_query(route)


def test_get_world_share_for_one_reporter_and_period(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    route = replay_fixture("get_world_share", "ch_2023", match_params=BY_WORLD_SHARE)
    result = tasks.get_world_share("C", "A", period="2023", reporter_code="757")
    assert route.calls.last.request.url.path == "/public/v1/getWorldShare/C/A"
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_world_share" / "ch_2023.json")
    )
    assert KEY_HEADER not in route.calls.last.request.headers
    assert result.meta.endpoint == "public/v1/getWorldShare"
    assert result.meta.request == CH_WORLD_SHARE_2023
    assert result.meta.total == 1
    assert (result.meta.published_at, result.meta.vintage) == (None, None)
    [row] = result.data
    [upstream] = _raw_rows(fixtures_dir, "get_world_share", "ch_2023")
    assert_projection(row, WorldShare.model_validate(upstream))
    assert (row.type_code, row.freq_code, row.period, row.year, row.month) == (
        "C", "A", 2023, 2023, 52,
    )  # fmt: skip
    assert (row.reporter_code, row.reporter_iso, row.reporter_desc) == (757, "CHE", "Switzerland")
    assert row.dataset_desc == "Switzerland CA 2023"
    assert isinstance(row.world_share, Decimal)
    assert row.world_share == Decimal("0.01651852126450239")
    assert (row.is_available, row.data_count) == (True, 1)
    assert row.first_released == datetime(2024, 2, 2, 4, 52, 35, 216666)
    assert row.last_released == datetime(2024, 6, 7, 17, 13, 50, 536666)
    assert row.created == datetime(2024, 5, 13, 21, 12, 45, 566666)
    assert row.updated == datetime(2026, 7, 28, 18, 4, 8, 320000)
    times = (row.first_released, row.last_released, row.created, row.updated)
    assert all(time.tzinfo is None for time in times), "no zone stated, none attached"


def test_world_shares_release_times_are_get_das(fixtures_dir: Path) -> None:
    """Recorded five days apart, getWorldShare and getDa give Switzerland 2023 the same times."""
    [share] = _raw_rows(fixtures_dir, "get_world_share", "ch_2023")
    [dataset] = _raw_rows(fixtures_dir, "get_da", "ch_2023")
    row, availability = WorldShare.model_validate(share), DataAvailability.model_validate(dataset)
    assert (row.first_released, row.last_released) == (
        availability.first_released, availability.last_released,
    )  # fmt: skip


PRINTED_TIMES: list[tuple[type[UpstreamModel], tuple[str, ...], dict[str, str]]] = [
    (DataAvailability, ("get_da", "public_get_da"),
     {"first_released": "firstReleased", "last_released": "lastReleased"}),
    (DataAvailabilityTariffline, ("get_da_tariffline", "public_get_da_tariffline"),
     {"first_released": "firstReleased", "last_released": "lastReleased"}),
    (MetadataNote, ("get_metadata", "public_get_metadata"),
     {"publication_date": "publicationDate"}),
    (WorldShare, ("get_world_share",),
     {"first_released": "firstReleased", "last_released": "lastReleased", "created": "created",
      "updated": "updated"}),
]  # fmt: skip
"""Each model that reads a time UN Comtrade prints with up to seven fractional digits, the
recordings that answer it and its times, each by its field and its upstream name."""


def _recorded_records(fixtures_dir: Path, wrapper: str) -> Iterator[dict[str, Any]]:
    """Each record of every recording of ``wrapper`` answered with HTTP 200, as upstream sent
    it: a dataset's or a row's, and for ``getMetadata`` each note of a dataset."""
    for path in sorted((fixtures_dir / wrapper).glob("*.json")):
        response = load_fixture(path).response
        if response.status != 200:
            continue
        for row in json.loads(response.body or "")["data"]:
            yield from row.get("notes", [row])


@pytest.mark.parametrize(
    ("model", "wrappers", "times"),
    PRINTED_TIMES,
    ids=[model.__name__ for model, *_ in PRINTED_TIMES],
)
def test_each_time_keeps_its_printed_text_beside_its_reading(
    fixtures_dir: Path, model: type[UpstreamModel], wrappers: tuple[str, ...], times: dict[str, str]
) -> None:
    """UN Comtrade prints these times with up to seven fractional digits, of which a
    ``datetime`` keeps six, so each reading stands beside its text as upstream printed it,
    ``<stem>_text``, in every recorded record (conventions §3; sdk-core ADR-0060, decision 1;
    https://github.com/xippios/sdk-comtrade/issues/99).

    Each recorded record below is an input of the test, not an answer from UN Comtrade.
    """
    records = [
        record for wrapper in wrappers for record in _recorded_records(fixtures_dir, wrapper)
    ]
    assert records
    printed = []
    for record in records:
        read = model.model_validate(record)
        for name, upstream in times.items():
            printed.append(record[upstream])
            assert getattr(read, f"{name}_text") == record[upstream]
            assert getattr(read, name) == datetime.fromisoformat(record[upstream])
    assert any(re.search(r"\.\d{7}$", text) for text in printed), "a time of seven digits"


def test_world_share_for_every_reporter(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get_world_share", "all_reporters_2023", match_params=["period"])
    result = tasks.get_world_share("C", "A", period="2023")
    assert sent_query(route) == {"period": "2023"}
    assert result.meta.request == {"type_code": "C", "freq_code": "A", "period": "2023"}
    assert result.meta.total == len(result.data) == 214
    assert len({row.reporter_code for row in result.data}) == 214
    shares = [row.world_share for row in result.data if row.world_share is not None]
    assert len(shares) == 214
    assert abs(sum(shares, Decimal(0)) - 1) < Decimal("1e-12"), "one period's shares sum to 1"
    missing = [row for row in result.data if not row.is_available]
    assert len(missing) == 47
    assert all(row.first_released == row.last_released == datetime(1, 1, 1) for row in missing)
    assert all(row.first_released.year > 1 for row in result.data if row.is_available)
    assert [row.is_available for row in result.data] == [True] * 167 + [False] * 47


def test_world_share_for_every_period(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get_world_share", "ch_every_period", match_params=["reporterCode"])
    result = tasks.get_world_share("C", "A", reporter_code="757")
    assert sent_query(route) == {"reporterCode": "757"}
    assert [row.period for row in result.data] == list(range(1962, 2026))
    assert {row.reporter_code for row in result.data} == {757}
    assert result.meta.total == 64


def test_monthly_world_share(replay_fixture: ReplayFixture, fixtures_dir: Path) -> None:
    route = replay_fixture("get_world_share", "ch_202301", match_params=BY_WORLD_SHARE)
    result = tasks.get_world_share("C", "M", period="202301", reporter_code="757")
    assert route.calls.last.request.url.path == "/public/v1/getWorldShare/C/M"
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_world_share" / "ch_202301.json")
    )
    [row] = result.data
    assert (row.freq_code, row.period, row.year, row.month) == ("M", 202301, 2023, 1)
    assert row.dataset_desc == "Switzerland CM 2023-01"


def test_a_period_nobody_reported_has_no_world_share(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_world_share", "ch_1900_empty", match_params=BY_WORLD_SHARE)
    result = tasks.get_world_share("C", "A", reporter_code="757", period="1900")
    assert result.data == []
    assert result.meta.total == 0
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}


@pytest.mark.anyio
async def test_recent_is_answered_with_a_server_error(replay_fixture: ReplayFixture) -> None:
    """The spec lists 'recent'; upstream answered HTTP 500 to all three tries (2026-10-28),
    each reached through the wrapper, which the client tries four times."""
    route = replay_fixture("get_world_share", "ch_recent", match_params=BY_WORLD_SHARE)
    with pytest.raises(UpstreamError) as info:
        await api.get_world_share("C", "A", period=RECENT, reporter_code="757")
    assert info.value.status == 500
    assert "Something went wrong" in str(info.value)
    assert route.call_count == config.retry.max_attempts == 4
    assert sent_query(route) == {"period": "recent", "reporterCode": "757"}
    everyone = replay_fixture("get_world_share", "all_reporters_recent", match_params=["period"])
    with pytest.raises(UpstreamError, match="Something went wrong"):
        await api.get_world_share("C", "A", period=RECENT)
    assert sent_query(everyone) == {"period": "recent"}


@pytest.mark.anyio
async def test_get_world_share_refuses_a_malformed_period_upstream(
    replay_fixture: ReplayFixture,
) -> None:
    """Layer 1: upstream's 400 spells its detail ErrorMessage; the refusal names the field."""
    replay_fixture("get_world_share", "period_malformed")
    with pytest.raises(InvalidRequestError, match=r"\(The field period is invalid\)"):
        await api.get_world_share("C", "A", period="2023-01", reporter_code="757")


def test_classify_reads_both_spellings_of_the_refusals_detail(fixtures_dir: Path) -> None:
    public = load_fixture(fixtures_dir / "get_world_share" / "period_malformed.json")
    data = load_fixture(fixtures_dir / "get" / "count_period_malformed.json")
    refusals = [classify(response_from_fixture(fixture)) for fixture in (public, data)]
    assert all(isinstance(refusal, InvalidRequestError) for refusal in refusals)
    expected = (
        "UN Comtrade refused the request (HTTP 400): Invalid parameter value "
        "(The field period is invalid)"
    )
    assert [str(refusal) for refusal in refusals] == [expected, expected]


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        (
            {"period": "2023-01"},
            "period '2023-01' is neither a year (YYYY, e.g. '2023') nor a month (YYYYMM, "
            "e.g. '202305'). Nothing was sent.",
        ),
        ({"period": "Recent"}, "period 'Recent' is neither a year"),
        ({"period": ["recent", "2023"]}, "period 'recent' is neither a year"),
        ({"period": "202313"}, "period '202313' is neither a year"),
        ({"period": "2022, 2023"}, 'period takes several codes as a list, ["2022", "2023"], not'),
        ({"period": []}, "period lists no code: give one code or a list of codes"),
        ({"type_code": "X"}, "'X' is not a type_code in the packaged typeCode list"),
        ({"freq_code": "Q"}, "'Q' is not a freq_code in the packaged freqCode list"),
        ({"reporter_code": "CHE"}, "'CHE' is not an integer code: reporter_code takes"),
    ],
)
def test_world_share_arguments_are_checked_before_the_call(
    respx_mock: respx.MockRouter, arguments: dict[str, Any], fragment: str
) -> None:
    query = {"type_code": "C", "freq_code": "A", **arguments}
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_world_share(**query)
    assert str(info.value).startswith(fragment)
    assert str(info.value).count("Nothing was sent.") == 1
    assert not respx_mock.calls


def test_an_unknown_reporter_is_refused_before_the_world_share_call(
    respx_mock: respx.MockRouter,
) -> None:
    with pytest.raises(UnknownCode) as info:
        tasks.get_world_share("C", "A", reporter_code=[757, 756], period="2023")
    assert str(info.value) == REFUSED_756
    assert not respx_mock.calls


def test_world_share_takes_any_number_of_periods() -> None:
    years = list(range(2000, 2024))
    assert validate_world_share("C", "A", period=years)["period"] == years
    assert validate_world_share("C", "A", reporter_code=["757", "842"], period=years) == {
        "type_code": "C", "freq_code": "A", "reporter_code": ["757", "842"], "period": years,
    }  # fmt: skip
    assert validate_world_share("S", "M") == {"type_code": "S", "freq_code": "M"}


@pytest.mark.anyio
async def test_public_tools_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_comtrade_releases", "calendar")
    replay_fixture("get_world_share", "ch_2023", match_params=BY_WORLD_SHARE)
    replay_fixture("get_world_share", "all_reporters_2023", match_params=["period"])
    releases = await mcp_call(server, "comtrade_get_comtrade_releases", {})
    assert len(releases["data"]) == releases["meta"]["total"] == 38
    assert releases["data"][0]["date_release"] == "2026-10-28T00:00:00"
    assert "note" not in releases, "the calendar fits the default cap"
    share = await mcp_call(server, "comtrade_get_world_share", CH_WORLD_SHARE_2023)
    [row] = share["data"]
    assert row["world_share"] == 0.01651852126450239
    assert row["first_released"] == "2024-02-02T04:52:35.216666"
    assert row["created_text"] == "2024-05-13T21:12:45.5666667"
    assert share["meta"]["endpoint"] == "public/v1/getWorldShare"
    assert share["meta"]["published_at"] is None
    refused = await mcp_call_text(
        server, "comtrade_get_world_share", {**CH_WORLD_SHARE_2023, "reporter_code": "756"}
    )
    assert refused == f"error: UnknownCode: {REFUSED_756}"


def test_world_share_has_a_cap_of_its_own() -> None:
    """sdk-core ADR-0038: one period for every reporter (214 rows, 131 KB with each time's
    printed text beside its reading) reaches an agent."""
    cap = tasks.MCP_CAPS["get_world_share"]
    assert (cap.max_rows, cap.max_bytes) == (400, 150_000)
    assert cap.note is not None
    assert "reporter_code" in cap.note
    assert "period" in cap.note
    assert "get_comtrade_releases" not in tasks.MCP_CAPS, "the calendar fits the default cap"


@pytest.mark.anyio
async def test_one_period_for_every_reporter_reaches_an_agent_whole(
    replay_fixture: ReplayFixture,
) -> None:
    """The default cap cuts it at 102 rows, dropping the USA (842); the tool's own cap does not."""
    replay_fixture("get_world_share", "all_reporters_2023", match_params=["period"])
    text = await mcp_call_text(
        server, "comtrade_get_world_share", {"type_code": "C", "freq_code": "A", "period": "2023"}
    )
    payload = json.loads(text)
    assert "note" not in payload, "no cap note: nothing was cut"
    assert len(payload["data"]) == payload["meta"]["total"] == 214
    assert 842 in {row["reporter_code"] for row in payload["data"]}
    assert len(text.encode()) <= tasks.MCP_CAPS["get_world_share"].max_bytes
    cut = json.loads(cap_result(payload, ResultCap()))
    assert len(cut["data"]) == 102, "the figure that CLAUDE.md and MCP_CAPS's comment give"
    assert 842 not in {row["reporter_code"] for row in cut["data"]}


def test_public_routes_end_to_end(replay_fixture: ReplayFixture) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from xippios.comtrade.http import router

    replay_fixture("get_comtrade_releases", "calendar")
    replay_fixture("get_world_share", "ch_2023", match_params=BY_WORLD_SHARE)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as http:
        releases = http.get("/comtrade/get_comtrade_releases")
        assert releases.status_code == 200
        assert releases.json()["meta"]["total"] == 38
        share = http.post("/comtrade/get_world_share", json=CH_WORLD_SHARE_2023)
        assert share.status_code == 200
        assert share.json()["data"][0]["world_share"] == 0.01651852126450239
        assert share.json()["data"][0]["updated"] == "2026-07-28T18:04:08.320000"
        refused = http.post(
            "/comtrade/get_world_share", json={**CH_WORLD_SHARE_2023, "period": "2023-01"}
        )
        assert refused.status_code == 422


NOT_WRAPPED_YET: dict[int, tuple[str, ...]] = {
    44: (
        "bulk/v1/get",
        "bulk/v1/file",
        "bulk/v1/getTariffline",
        "bulk/v1/fileTariffline",
        "bulk/v1/getClassic",
        "bulk/v1/fileClassic",
        "bulk/v1/fileTradeMatrix",
        "async/v1/get",
        "async/v1/getTariffline",
        "async/v1/getDa",
    ),
}
"""The operations of the five API products that no task wraps yet, by their public issue."""


def _spec_operations() -> list[str]:
    """Every operation of ``docs/upstream/apidocs/``, by its server's path and its own up to
    its first path parameter: ``data/v1/get``, ``bulk/v1/file``."""
    found = []
    for spec in sorted((UPSTREAM / "apidocs").glob("*.json")):
        document = json.loads(spec.read_text(encoding="utf-8"))
        (server,) = document["servers"]
        base = server["url"].removeprefix("https://comtradeapi.un.org/")
        for path, operations in document["paths"].items():
            found += [f"{base}{path.split('/{')[0]}" for method in operations if method == "get"]
    return found


def test_the_readme_scope_names_every_operation_once() -> None:
    """The README's ``## Scope`` names each of the 29 operations of UN Comtrade's five API
    products once, by its path: the nineteen that the package wraps, the six keyless ones that
    the ``_preview`` tasks call and the two of tariff lines among them, and each that it does not
    wrap yet in a bullet with its public issue. Each documented choice of a wrapped operation
    that a caller cannot make stands in a bullet of its own with its public issue,
    ``format`` of the Help Center and the 13th period that three tasks refuse without a
    recording among them, and so does the two Tools tasks'
    requirement of an area and a product code, which the package keeps until UN Comtrade
    counts a Tools query first (https://github.com/xippios/sdk-faostat/issues/58, part 2;
    https://github.com/xippios/sdk-comtrade/issues/72). ``maxRecords`` stands in none, since
    ``get_data`` takes it as ``max_records`` (https://github.com/xippios/sdk-comtrade/issues/26)."""
    readme = (UPSTREAM.parents[1] / "README.md").read_text(encoding="utf-8")
    assert "\n## Scope\n" in readme
    scope = readme.split("\n## Scope\n", 1)[1].split("\n## ", 1)[0]
    operations = _spec_operations()
    wrapped = {
        importlib.import_module(f"xippios.comtrade.api.{module}").ENDPOINT
        for module in (
            "get",
            "get_da",
            "get_metadata",
            "get_live_update",
            "get_comtrade_releases",
            "get_world_share",
            "get_trade_balance",
            "get_bilateral_data",
            "preview",
            "preview_tariffline",
            "get_tariffline",
            "get_da_tariffline",
            "get_suv",
            "get_trade_matrix",
            "get_mbs",
        )
    } | {
        api.public.GET_METADATA,
        api.public.GET_DA,
        api.public.GET_DA_TARIFFLINE,
        api.public.GET_MBS,
    }
    not_wrapped = {operation for names in NOT_WRAPPED_YET.values() for operation in names}
    assert len(operations) == len(set(operations)) == 29
    assert set(operations) == wrapped | not_wrapped
    assert len(wrapped) == 19
    words = " ".join(scope.split())
    assert "the package wraps nineteen of the 29 operations" in words
    assert "The ten operations that no task wraps yet" in words
    assert not wrapped & not_wrapped
    spans = re.findall(r"`([^`\n]+)`", scope)
    for operation in operations:
        assert spans.count(operation) == 1, operation
    bullets = [" ".join(item.split()) for item in scope.split("\n- ")[1:]]
    issue = "https://github.com/xippios/sdk-comtrade/issues/"
    for number, names in NOT_WRAPPED_YET.items():
        (bullet,) = [item for item in bullets if f"`{names[0]}`" in item]
        assert all(f"`{name}`" in bullet for name in names), number
        assert f"{issue}{number})" in bullet, number
    (bullet,) = [item for item in bullets if "`format`" in item]
    assert f"{issue}45)" in bullet
    (bullet,) = [item for item in bullets if f"{issue}132)" in item]
    for name in ("`period`", "`get_tariffline_data`", "`get_suv`", "`get_trade_matrix`"):
        assert name in bullet, name
    assert not [item for item in bullets if f"{issue}24)" in item], "both are wrapped"
    assert not [item for item in bullets if "`maxRecords`" in item]
    (tools,) = [item for item in bullets if "`get_trade_balance`" in item]
    for name in ("`get_bilateral_data`", "`reporter_code`", "`partner_code`", "`cmd_code`"):
        assert name in tools, name
    assert f"{issue}72)" in tools


# What upstream answers to the values the package accepts: max_records and mos_code
# (https://github.com/xippios/sdk-comtrade/issues/26), and the refusals that the recordings of
# #28, #29, #31 and #75 settle.


def test_get_data_takes_max_records_and_returns_a_sample_of_a_query_over_the_limit(
    replay_fixture: ReplayFixture,
) -> None:
    """With ``max_records`` the count still comes first and gives ``meta.total``, a count above
    100,000 is no refusal, and a note says that the rows are a sample of the query
    (https://github.com/xippios/sdk-comtrade/issues/26)."""
    counted = replay_fixture("get", "count_over_limit", match_params=COUNT_ONLY)
    fetched = replay_fixture("get", "over_limit_max_records")
    result = tasks.get_data(
        "C", "A", "HS", period="2022", partner_code="0", cmd_code="AG4", flow_code="M",
        max_records=5,
    )  # fmt: skip
    assert len(result.data) == 5
    assert result.meta.total == 5_006_385
    assert result.meta.request["max_records"] == 5
    assert result.meta.notes == [
        "UN Comtrade counted 5,006,385 records for the query, and max_records=5 returned 5 of "
        "them: a sample, not the whole query."
    ]
    assert sent_query(counted) == recorded_query(load_fixture(GET / "count_over_limit.json"))
    assert "maxRecords" not in sent_query(counted)
    assert sent_query(fetched) == recorded_query(load_fixture(GET / "over_limit_max_records.json"))
    assert "max_records" not in inspect.signature(tasks.count_data).parameters


@pytest.mark.parametrize("max_records", [0, 100_001, True, "5"])
def test_max_records_is_checked_before_any_request(
    max_records: object, respx_mock: respx.MockRouter
) -> None:
    """A number of rows from 1 to 100,000, the most UN Comtrade serves in one call."""
    message = _refused(respx_mock, max_records=max_records)
    assert message == (
        f"max_records {max_records!r} is not a number of rows from 1 to 100,000, the most UN "
        "Comtrade serves in one call. Nothing was sent."
    )


SERVICES_EB10: dict[str, Any] = {
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "0",
    "cmd_code": "200",
    "flow_code": "X",
}
"""Switzerland's 2023 service exports to the World, the query of the recorded ``mosCode``."""


@pytest.mark.anyio
async def test_the_wrapper_sends_mos_code(replay_fixture: ReplayFixture) -> None:
    route = replay_fixture("get", "count_services_eb10_mos_code_1", match_params=COUNT_ONLY)
    answer = await api.get_count_only("S", "A", "EB10", **SERVICES_EB10, mos_code="1")
    assert answer.payload.count == 0
    recorded = load_fixture(GET / "count_services_eb10_mos_code_1.json")
    assert sent_query(route) == recorded_query(recorded)


def test_count_data_and_get_data_take_mos_code(replay_fixture: ReplayFixture) -> None:
    """``mos_code`` reaches upstream as ``mosCode``, and the task returns upstream's count.

    NOT RECORDED at this query: the count of ``mosCode=0`` for the product code ``200`` served
    at ``TOTAL``, which reads no classification file; the test asserts only what was sent and
    that the count reaches the caller (conventions §10, kind 3).
    """
    route = replay_fixture("get", "count_services_eb10_mos_code_0", match_params=COUNT_ONLY)
    query = {**SERVICES_EB10, "cmd_code": "TOTAL"}
    result = tasks.count_data("S", "A", "EB10", **query, mos_code="0")
    assert result.data == 1
    assert sent_query(route)["mosCode"] == "0"
    assert result.meta.request["mos_code"] == "0"
    assert "mos_code" in inspect.signature(tasks.get_data).parameters


@pytest.mark.parametrize(
    ("mos_code", "first"),
    [
        (
            "Mode 1",
            "mos_code 'Mode 1' is not a mode of supply that UN Comtrade was recorded filtering "
            "by, '0', '1', '2', '3' or '4'",
        ),
        ("9", "mos_code '9' is not a mode of supply that UN Comtrade was recorded filtering by"),
        (["0", "1"], "mos_code takes one mode of supply, not a list: ['0', '1']"),
    ],
    ids=["mode_1", "unknown", "list"],
)
@pytest.mark.parametrize("task", ["count_data", "get_data"])
def test_a_mos_code_no_recording_shows_filtering_is_refused_before_the_call(
    task: str, mos_code: object, first: str, respx_mock: respx.MockRouter
) -> None:
    """``ModeOfSupply.json``'s ``Mode 1`` drew HTTP 400, and a value that no recording shows
    filtering is refused before the call (https://github.com/xippios/sdk-comtrade/issues/26)."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)("S", "A", "EB10", **SERVICES_EB10, mos_code=mos_code)
    assert not respx_mock.calls
    assert str(info.value).startswith(f"{first}")
    assert ". Nothing was sent." in str(info.value)


SEVEN_TASKS: dict[str, dict[str, Any]] = {
    "count_data": {**CH_EXPORTS_2023},
    "get_data": {**CH_EXPORTS_2023},
    "get_data_availability": {
        "type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
    },
    "get_metadata": {
        "type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
    },
    "get_trade_balance": {**CH_WORLD_2023},
    "get_bilateral_data": {
        **CH_WORLD_2023, "partner_code": "842", "flow_code": "X",
    },
    "get_world_share": {"type_code": "C", "freq_code": "A", "reporter_code": "757"},
}  # fmt: skip
"""The seven tasks that take ``freq_code`` and ``period``, each with a query of its own."""


@pytest.mark.parametrize(
    ("freq_code", "period", "refusal"),
    [
        ("A", "202301", "period '202301' is a month, which implies freq_code 'M', not 'A'"),
        ("M", ["2023"], "period '2023' is a year, which implies freq_code 'A', not 'M'"),
    ],
    ids=["month_with_a", "year_with_m"],
)
@pytest.mark.parametrize("task", list(SEVEN_TASKS))
def test_a_period_that_upstream_does_not_answer_with_its_frequency_is_refused(
    task: str,
    freq_code: str,
    period: object,
    refusal: str,
    respx_mock: respx.MockRouter,
) -> None:
    """Each of the seven tasks refuses before the call a pair that UN Comtrade does not answer
    with data, naming the frequency the period implies
    (https://github.com/xippios/sdk-comtrade/issues/31). The pairs are those that every
    operation behind them answered with no row, ``params.UNANSWERED_FREQUENCIES``."""
    assert frozenset({("A", "M"), ("M", "A")}) == params.UNANSWERED_FREQUENCIES
    arguments = {**SEVEN_TASKS[task], "freq_code": freq_code, "period": period}
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**arguments)
    assert not respx_mock.calls
    assert str(info.value) == f"{refusal}. Nothing was sent."


def test_a_classification_upstream_answers_with_a_server_error_is_refused(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A classification that ``data/v1/get`` answers with HTTP 500 is refused before the call,
    naming the one to ask instead, ``params.UNANSWERED_CL_CODES``; ``getMetadata``, which
    answered ``H6`` as ``HS``, takes it (https://github.com/xippios/sdk-comtrade/issues/28)."""
    monkeypatch.setattr(params, "UNANSWERED_CL_CODES", {"H6": "HS"})
    for task in ("count_data", "get_data"):
        with pytest.raises(InvalidRequestError) as info:
            getattr(tasks, task)(**{**CH_EXPORTS_2023, "cl_code": "H6"})
        assert str(info.value) == (
            "cl_code 'H6' is answered with HTTP 500 by UN Comtrade's data/v1/get. Nothing was "
            "sent. Ask for 'HS' instead: its rows name the edition each reporter used in "
            "classification_code."
        )
    assert not respx_mock.calls
    assert params.validate_datasets("C", "A", "H6", reporter_code="757")["cl_code"] == "H6"


def test_a_period_word_upstream_answers_with_a_server_error_is_refused(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``recent``, the one word of ``getWorldShare``'s ``period``, is refused before the call
    where it is answered with HTTP 500, ``params.UNANSWERED_PERIODS``
    (https://github.com/xippios/sdk-comtrade/issues/28)."""
    monkeypatch.setattr(params, "UNANSWERED_PERIODS", (RECENT,))
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_world_share("C", "A", reporter_code="757", period=RECENT)
    assert not respx_mock.calls
    assert str(info.value) == (
        "period 'recent' is answered with HTTP 500 by UN Comtrade's public/v1/getWorldShare. "
        "Nothing was sent. Name the periods, e.g. '2023', or leave period out for every period."
    )


@pytest.mark.parametrize("cl_code", ["BE4", "BE5", "EBSDMX"])
def test_a_classification_the_tools_answer_is_taken_there_alone(
    cl_code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A classification of the Tools spec that the packaged list lacks is taken by both Tools
    where they answered it, ``params.TOOLS_CL_CODES``, and still refused elsewhere; it has no
    classification file, so its product codes keep the check by shape
    (https://github.com/xippios/sdk-comtrade/issues/29)."""
    monkeypatch.setattr(params, "TOOLS_CL_CODES", ("BE4", "BE5", "EBSDMX"))
    type_code, cmd_code = ("S", "S") if cl_code == "EBSDMX" else ("C", "0901")
    tools = {**CH_WORLD_2023, "type_code": type_code, "cl_code": cl_code, "cmd_code": cmd_code}
    assert validate_trade_balance(**tools)["cl_code"] == cl_code
    assert validate_bilateral_data(**{**tools, "flow_code": "X"})["cl_code"] == cl_code
    assert params.file_cmd_codes(cl_code, cmd_code) == []
    with pytest.raises(UnknownCode):
        validate_get(type_code, "A", cl_code, cmd_code=cmd_code)


def test_every_reporter_and_period_is_refused_where_the_world_share_is_cut(
    respx_mock: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where a recording shows ``getWorldShare`` cutting an answer of every reporter and every
    period, ``params.WORLD_SHARE_CUT``, a call without ``reporter_code`` and ``period`` is
    refused before it is sent (https://github.com/xippios/sdk-comtrade/issues/75)."""
    monkeypatch.setattr(params, "WORLD_SHARE_CUT", 500)
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_world_share("C", "A")
    assert not respx_mock.calls
    assert str(info.value) == (
        "get_world_share needs reporter_code or period: UN Comtrade cuts its answer for every "
        "reporter and every period at 500 rows. Nothing was sent. Name a period for every "
        "reporter, e.g. period='2023', or a reporter for every period, e.g. "
        "reporter_code='757'."
    )
    assert validate_world_share("C", "A", period="2023") == {
        "type_code": "C", "freq_code": "A", "period": "2023",
    }  # fmt: skip


# What the first recording turn answered (https://github.com/xippios/sdk-comtrade/issues/26,
# #28, #29, #31 and #76).


@pytest.mark.anyio
async def test_data_v1_get_answers_no_row_to_a_month_with_a_or_a_year_with_m(
    replay_fixture: ReplayFixture,
) -> None:
    """A month with ``A`` and a year with ``M`` answer HTTP 200 and no row, where ``A`` with
    the year answers Switzerland's row, so ``count_data`` and ``get_data`` refuse both before
    the call; ``getWorldShare``'s own recordings stand in the third turn's test
    (https://github.com/xippios/sdk-comtrade/issues/31)."""
    classic = {**RECORDED_COUNT, "breakdown_mode": "classic"}
    for freq_code, period, case in [
        ("A", "202301", "ch_exports_freq_code_a_period_202301"),
        ("M", "2023", "ch_exports_freq_code_m_period_2023"),
    ]:
        route = replay_fixture("get", case)
        answer = await api.get("C", freq_code, "HS", **{**classic, "period": period})
        assert (answer.payload.count, answer.payload.data) == (0, [])
        assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json"))
    assert frozenset({("A", "M"), ("M", "A")}) == params.UNANSWERED_FREQUENCIES
    with pytest.raises(InvalidRequestError, match="implies freq_code 'M', not 'A'"):
        validate_get("C", "A", "HS", period="202301")


@pytest.mark.anyio
async def test_h6_is_refused_before_the_call_after_its_sixth_http_500(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``H6`` answered HTTP 500 once more, so ``count_data`` and ``get_data`` refuse it before
    the call and name ``HS`` (https://github.com/xippios/sdk-comtrade/issues/28)."""
    route = replay_fixture("get", "count_cl_code_h6_tried_again", match_params=COUNT_ONLY)
    with pytest.raises(UpstreamError) as info:
        await api.get_count_only("C", "A", "H6", **RECORDED_COUNT)
    assert info.value.status == 500
    sent = route.call_count
    assert params.UNANSWERED_CL_CODES["H6"] == "HS"
    for task in (tasks.count_data_async, tasks.get_data_async):
        with pytest.raises(InvalidRequestError, match=r"^cl_code 'H6' is answered with HTTP 500"):
            await task(**{**CH_EXPORTS_2023, "cl_code": "H6"})
    assert len(respx_mock.calls) == sent


@pytest.mark.anyio
async def test_h0_is_refused_after_http_500_for_one_reporter_as_for_every_reporter(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``H0`` answered HTTP 500 for every reporter and for Switzerland alone in 1995, its last
    year before ``H1``: the classification fails, not the breadth, so ``count_data`` and
    ``get_data`` refuse it before the call as they refuse ``H6``, naming ``HS``
    (https://github.com/xippios/sdk-comtrade/issues/29)."""
    year: dict[str, Any] = {"period": "1995", "partner_code": "0", "cmd_code": "TOTAL"}
    # The count for Switzerland alone is mounted first, the only one that names a reporter.
    one = replay_fixture("get", "count_cl_code_h0_ch_1995", match_params=["reporterCode"])
    every = replay_fixture("get", "count_cl_code_h0_1995", match_params=COUNT_ONLY)
    for route, case, query in [
        (every, "count_cl_code_h0_1995", {**year, "flow_code": "X"}),
        (one, "count_cl_code_h0_ch_1995", {**year, "reporter_code": "757"}),
    ]:
        with pytest.raises(UpstreamError) as info:
            await api.get_count_only("C", "A", "H0", **query)
        assert info.value.status == 500
        assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json"))
    sent = len(respx_mock.calls)
    assert params.UNANSWERED_CL_CODES["H0"] == "HS"
    for task in (tasks.count_data_async, tasks.get_data_async):
        with pytest.raises(InvalidRequestError) as refused:
            await task(**{**CH_EXPORTS_2023, "cl_code": "H0", "period": "1995"})
        assert str(refused.value) == (
            "cl_code 'H0' is answered with HTTP 500 by UN Comtrade's data/v1/get. Nothing was "
            "sent. Ask for 'HS' instead: its rows name the edition each reporter used in "
            "classification_code."
        )
    assert len(respx_mock.calls) == sent


def test_cmd_code_all_is_counted_without_a_classification_file(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``ALL`` counts 50,644 records of Switzerland's 2023 exports where ``TOTAL`` counts 32,
    so ``count_data`` and ``get_data`` take it and read no file for it; the Tools, which were
    not asked, still refuse it (https://github.com/xippios/sdk-comtrade/issues/76)."""
    route = replay_fixture("get", "count_ch_exports_2023_cmd_code_all", match_params=COUNT_ONLY)
    assert tasks.count_data(**{**CH_EXPORTS_2023, "cmd_code": "ALL"}).data == 50_644
    assert _paths(respx_mock) == ["/data/v1/get/C/A/HS"]
    assert sent_query(route) == recorded_query(
        load_fixture(GET / "count_ch_exports_2023_cmd_code_all.json")
    )
    with pytest.raises(InvalidRequestError, match=r"^cmd_code 'ALL' is not a HS product code"):
        validate_trade_balance(**{**CH_WORLD_2023, "cmd_code": "ALL"})


@pytest.mark.anyio
@pytest.mark.parametrize("mos_code", ["2", "3", "4"])
async def test_mos_code_2_3_and_4_are_answered_and_taken(
    replay_fixture: ReplayFixture, mos_code: str
) -> None:
    """``mosCode`` ``2``, ``3`` and ``4`` count none of Switzerland's 2023 service exports, as
    ``1`` does, where ``0`` counts its row, so ``mos_code`` takes them
    (https://github.com/xippios/sdk-comtrade/issues/26)."""
    case = f"count_services_eb10_mos_code_{mos_code}"
    route = replay_fixture("get", case, match_params=COUNT_ONLY)
    answer = await api.get_count_only("S", "A", "EB10", **SERVICES_EB10, mos_code=mos_code)
    assert answer.payload.count == 0
    assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json"))
    assert params.FILTERING_MOS_CODES == ("0", "1", "2", "3", "4")
    assert validate_get("S", "A", "EB10", mos_code=mos_code)["mos_code"] == mos_code


# What the third recording turn answered (https://github.com/xippios/sdk-comtrade/issues/28,
# #29, #30, #31 and #75).


def _args(task: Callable[..., Any]) -> str:
    """The task's docstring on one line, its words as a reader of the tool sees them."""
    return " ".join((inspect.getdoc(task) or "").split())


EDITION_COUNTS: list[tuple[str, str, dict[str, Any]]] = [
    ("H1", "count_cl_code_h1_ch_2000", {"reporter_code": "757", "period": "2000"}),
    ("H2", "count_cl_code_h2_iq_2023", {"reporter_code": "368", "period": "2023"}),
    ("H3", "count_cl_code_h3_ch_2010", {"reporter_code": "757", "period": "2010"}),
    ("H4", "count_cl_code_h4_ch_2015", {"reporter_code": "757", "period": "2015"}),
    ("H5", "count_cl_code_h5_ch_2020", {"reporter_code": "757", "period": "2020"}),
]
"""The counts of the HS editions in a year their reporter used them, each with its query."""


@pytest.mark.anyio
async def test_every_hs_edition_is_refused_after_http_500_where_a_reporter_used_it(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``H1`` to ``H5``, each counted for a reporter in a year it reported in that edition,
    answered HTTP 500, as ``H0`` and ``H6`` did, where they counted 0 for Switzerland's 2023
    with HTTP 200: an edition answers no data on ``data/v1/get``, so ``count_data`` and
    ``get_data`` refuse every one before the call and name ``HS``
    (https://github.com/xippios/sdk-comtrade/issues/29)."""
    for cl_code, case, query in EDITION_COUNTS:
        route = replay_fixture("get", case, match_params=COUNT_ONLY)
        with pytest.raises(UpstreamError) as info:
            await api.get_count_only("C", "A", cl_code, **query, partner_code="0", cmd_code="TOTAL")
        assert info.value.status == 500
        assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json"))
    sent = len(respx_mock.calls)
    editions = {f"H{edition}": "HS" for edition in range(7)}
    assert dict(params.UNANSWERED_CL_CODES) == editions
    for cl_code in editions:
        for task in (tasks.count_data_async, tasks.get_data_async):
            with pytest.raises(InvalidRequestError, match=rf"^cl_code '{cl_code}' is answered"):
                await task(**{**CH_EXPORTS_2023, "cl_code": cl_code})
    assert len(respx_mock.calls) == sent
    for sync in (tasks.count_data, tasks.get_data):
        assert (
            'An HS edition, ``"H0"`` to ``"H6"``, is refused before the call, since upstream '
            "answered each with HTTP 500 where a reporter used it"
        ) in _args(sync)


FOUR_REPORTERS_2020: dict[str, Any] = {
    "reporter_code": "757,842,276,156",
    "period": "2020",
    "partner_code": "0",
}
"""Switzerland, the USA, Germany and China in 2020, the query of the counts of a value that no
recording ties to a reporter."""


@pytest.mark.anyio
async def test_sitc_revisions_and_eb_count_rows_and_four_values_stay_unproven(
    replay_fixture: ReplayFixture,
) -> None:
    """``S1``, ``S2`` and ``S3`` count rows for Switzerland in a year of each revision and
    ``EB`` for four reporters in 2020, while ``BE``, ``EB10S``, ``MIF`` and ``XIF`` count 0
    for those four too: the docstrings call the four unproven
    (https://github.com/xippios/sdk-comtrade/issues/29)."""
    counts: list[tuple[str, str, str, dict[str, Any], int]] = [
        ("C", "S1", "count_cl_code_s1_ch_1970", {"reporter_code": "757", "period": "1970"}, 2),
        ("C", "S2", "count_cl_code_s2_ch_1980", {"reporter_code": "757", "period": "1980"}, 2),
        ("C", "S3", "count_cl_code_s3_ch_1990", {"reporter_code": "757", "period": "1990"}, 2),
        ("S", "EB", "count_cl_code_eb_four_reporters_2020", {"cmd_code": "200"}, 4),
        ("C", "BE", "count_cl_code_be_four_reporters_2020", {}, 0),
        ("S", "EB10S", "count_cl_code_eb10s_four_reporters_2020", {"cmd_code": "S"}, 0),
        ("C", "HS", "count_flow_code_mif_four_reporters_2020", {"flow_code": "MIF"}, 0),
        ("C", "HS", "count_flow_code_xif_four_reporters_2020", {"flow_code": "XIF"}, 0),
    ]
    for type_code, cl_code, case, query, count in counts:
        one = "reporter_code" in query
        sent = {"partner_code": "0", "cmd_code": "TOTAL", **({} if one else FOUR_REPORTERS_2020)}
        route = replay_fixture("get", case, match_params=COUNT_ONLY)
        answer = await api.get_count_only(type_code, "A", cl_code, **{**sent, **query})
        assert answer.payload.count == count, case
        assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json"))
    for task in (tasks.count_data, tasks.get_data):
        words = _args(task)
        assert (
            '``"BE"`` and ``"EB10S"`` are unproven: no recorded count found a row in them.'
        ) in words
        assert (
            '``"MIF"`` and ``"XIF"`` are unproven: no recorded count found a row in them.'
        ) in words


TOOLS_REFUSALS = [
    ("get_trade_balance", "C", "BE4", "TOTAL"),
    ("get_trade_balance", "C", "BE5", "TOTAL"),
    ("get_trade_balance", "S", "EBSDMX", "S"),
    ("get_bilateral_data", "C", "BE4", "TOTAL"),
    ("get_bilateral_data", "C", "BE5", "TOTAL"),
    ("get_bilateral_data", "S", "EBSDMX", "S"),
]
"""The classifications of the Tools spec that the packaged list lacks, tried on both Tools."""


@pytest.mark.anyio
async def test_the_tools_and_get_da_refuse_be4_be5_and_ebsdmx(
    replay_fixture: ReplayFixture,
) -> None:
    """Both Tools answered ``BE4``, ``BE5`` and ``EBSDMX`` with HTTP 400 "The field clCode is
    invalid", and ``getDa`` ``BE5`` too, so the package's list keeps them out and the tasks
    refuse them before the call (https://github.com/xippios/sdk-comtrade/issues/29)."""
    for wrapper, type_code, cl_code, total in TOOLS_REFUSALS:
        partner = "842" if wrapper == "get_bilateral_data" else "0"
        word = "us_exports" if partner == "842" else "world"
        case = f"ch_{word}_2023_cl_code_{cl_code.lower()}"
        route = replay_fixture(wrapper, case, match_params=BY_QUERY)
        query: dict[str, Any] = {
            "reporter_code": "757", "period": "2023", "partner_code": partner, "cmd_code": total,
        }  # fmt: skip
        if wrapper == "get_bilateral_data":
            query["flow_code"] = "X"
        else:
            query["breakdown_mode"] = "classic"
        with pytest.raises(InvalidRequestError, match=r"The field clCode is invalid"):
            await getattr(api, wrapper)(type_code, "A", cl_code, **query)
        assert sent_query(route) == recorded_query(
            load_fixture(FIXTURES / wrapper / f"{case}.json")
        )
    route = replay_fixture("get_da", "ch_2023_cl_code_be5", match_params=["reporterCode"])
    with pytest.raises(InvalidRequestError, match=r"The field clCode is invalid"):
        await api.get_da("C", "A", "BE5", reporter_code="757", period="2023")
    assert params.TOOLS_CL_CODES == ()
    for task in (tasks.get_trade_balance, tasks.get_bilateral_data):
        assert (
            'both Tools answered each with HTTP 400, "The field clCode is invalid", so they '
            "are refused before the call."
        ) in _args(task)


@pytest.mark.anyio
async def test_get_bilateral_data_answers_imports_with_their_mirror(
    replay_fixture: ReplayFixture,
) -> None:
    """``flowCode=M`` answers Switzerland's 2023 imports from the USA, one total row with
    its mirror, as ``X`` answers its exports (https://github.com/xippios/sdk-comtrade/issues/30)."""
    route = replay_fixture("get_bilateral_data", "ch_us_imports_2023", match_params=BY_QUERY)
    result = await tasks.get_bilateral_data_async(**{**CH_US_EXPORTS_2023, "flow_code": "M"})
    [row] = result.data.data
    assert (row.flow_code, row.customs_code, row.mot_code) == ("M", "C00", 0)
    assert row.primary_value == Decimal("33040039793.519")
    assert row.mirror_primary_value == Decimal("27872814191.0")
    assert sent_query(route)["flowCode"] == "M"
    assert "each answered with its mirror" in _args(tasks.get_bilateral_data)


@pytest.mark.anyio
async def test_get_trade_balance_by_aggregate_by_answers_a_row_per_chapter(
    replay_fixture: ReplayFixture,
) -> None:
    """``aggregateBy=cmdCode`` with ``AG2`` answers one row for each chapter, 96, whose values
    sum to the total, not one aggregated row with the product code ``-2`` as on
    ``data/v1/get`` (https://github.com/xippios/sdk-comtrade/issues/30)."""
    case = "ch_world_2023_ag2_aggregate_by_cmd_code"
    route = replay_fixture(
        "get_trade_balance", case, match_params=[*BY_QUERY, "aggregateBy", "breakdownMode"]
    )
    result = await tasks.get_trade_balance_async(
        **{**CH_WORLD_2023, "cmd_code": "AG2"}, aggregate_by="cmdCode", breakdown_mode="classic"
    )
    assert len(result.data) == result.meta.total == 96
    assert "-2" not in {row.cmd_code for row in result.data}
    assert {row.cmd_code for row in result.data} >= {"01", "27", "71", "97"}
    exports = sum((row.primary_value_x or Decimal(0)) for row in result.data)
    assert round(exports) == round(Decimal("419922543423.509"))
    assert sent_query(route)["aggregateBy"] == "cmdCode"
    assert "upstream answered one row for each chapter" in _args(tasks.get_trade_balance)


@pytest.mark.anyio
async def test_get_trade_balance_plus_answers_the_default_rows(
    replay_fixture: ReplayFixture,
) -> None:
    """``breakdownMode=plus`` answers the 48 rows that the default answers, every customs
    procedure and mode of transport (https://github.com/xippios/sdk-comtrade/issues/30)."""
    case = "ch_world_2023_breakdown_mode_plus"
    replay_fixture("get_trade_balance", case, match_params=[*BY_QUERY, "breakdownMode"])
    result = await tasks.get_trade_balance_async(**CH_WORLD_2023, breakdown_mode="plus")
    default = load_fixture(FIXTURES / "get_trade_balance" / "ch_world_2023.json")
    rows = json.loads(default.response.body or "")["data"]
    assert len(result.data) == len(rows) == 48
    breakdowns = {(row.customs_code, row.mot_code) for row in result.data}
    assert breakdowns == {(row["customsCode"], row["motCode"]) for row in rows}
    assert '``"plus"``, the spec\'s other value, answers the same rows as the default.' in _args(
        tasks.get_trade_balance
    )


@pytest.mark.anyio
async def test_get_trade_balance_without_include_desc_answers_the_same_values(
    replay_fixture: ReplayFixture,
) -> None:
    """Without ``includeDesc`` the 48 rows carry the values that it answers with, their
    descriptions and ISO codes ``None`` (https://github.com/xippios/sdk-comtrade/issues/30)."""
    replay_fixture("get_trade_balance", "ch_world_2023", match_params=BY_QUERY)
    result = await tasks.get_trade_balance_async(**CH_WORLD_2023)
    described = load_fixture(FIXTURES / "get_trade_balance" / "ch_world_2023_include_desc.json")
    rows = json.loads(described.response.body or "")["data"]
    values = {(row.customs_code, row.mot_code): row.primary_value_x for row in result.data}
    assert values == {
        (row["customsCode"], row["motCode"]): (
            None if row["primaryValueX"] is None else Decimal(str(row["primaryValueX"]))
        )
        for row in rows
    }
    assert {row.reporter_desc for row in result.data} == {None}
    assert {row.reporter_iso for row in result.data} == {None}
    assert "without it the same rows and values come back with those fields ``None``." in _args(
        tasks.get_trade_balance
    )


@pytest.mark.anyio
async def test_get_world_share_refuses_a_month_with_a_and_a_year_with_m(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``getWorldShare`` answers a month with ``A`` and a year with ``M`` with HTTP 200 and no
    row, where ``A`` with the year answers Switzerland's row, so ``get_world_share`` refuses
    both before the call (https://github.com/xippios/sdk-comtrade/issues/31)."""
    for freq_code, period, case in [
        ("A", "202301", "ch_freq_code_a_period_202301"),
        ("M", "2023", "ch_freq_code_m_period_2023"),
    ]:
        route = replay_fixture("get_world_share", case, match_params=BY_WORLD_SHARE)
        answer = await api.get_world_share("C", freq_code, period=period, reporter_code="757")
        assert (answer.payload.count, answer.payload.data) == (0, [])
        assert route.calls.last.request.url.path.endswith(f"/C/{freq_code}")
    sent = len(respx_mock.calls)
    assert frozenset({("A", "M"), ("M", "A")}) == params.UNANSWERED_FREQUENCIES
    with pytest.raises(InvalidRequestError, match="implies freq_code 'M', not 'A'"):
        await tasks.get_world_share_async("C", "A", reporter_code="757", period="202301")
    with pytest.raises(InvalidRequestError, match="implies freq_code 'A', not 'M'"):
        await tasks.get_world_share_async("C", "M", reporter_code="757", period="2023")
    assert len(respx_mock.calls) == sent
    assert (
        'A month with ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call'
        in _args(tasks.get_world_share)
    )


MISMATCHES: dict[str, tuple[str, str, dict[str, Any]]] = {
    "get_data_availability": ("get_da", "ch", {"cl_code": "HS", "reporter_code": "757"}),
    "get_metadata": ("get_metadata", "ch", {"cl_code": "HS", "reporter_code": "757"}),
    "get_trade_balance": (
        "get_trade_balance",
        "ch_world",
        {"cl_code": "HS", "reporter_code": "757", "partner_code": "0", "cmd_code": "TOTAL",
         "breakdown_mode": "classic"},
    ),
    "get_bilateral_data": (
        "get_bilateral_data",
        "ch_us_exports",
        {"cl_code": "HS", "reporter_code": "757", "partner_code": "842", "cmd_code": "TOTAL",
         "flow_code": "X"},
    ),
}  # fmt: skip
"""The four tasks behind ``getDa``, ``getMetadata`` and the Tools: each task's wrapper, the
prefix of its two recordings of a month with ``A`` and a year with ``M``, and the rest of
their query, Switzerland's."""


@pytest.mark.anyio
@pytest.mark.parametrize("task", list(MISMATCHES))
async def test_every_operation_answers_no_row_to_a_month_with_a_or_a_year_with_m(
    task: str, replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``getDa``, ``getMetadata``, ``getTradeBalance`` and ``getBilateralData`` answer a month
    with ``A`` and a year with ``M`` with HTTP 200 and no row for Switzerland, where ``A``
    with the year answers its rows, so each task refuses both before the call and its
    docstring says so (https://github.com/xippios/sdk-comtrade/issues/31)."""
    wrapper, prefix, query = MISMATCHES[task]
    for freq_code, period, pair in [
        ("A", "202301", "a_period_202301"),
        ("M", "2023", "m_period_2023"),
    ]:
        case = f"{prefix}_freq_code_{pair}"
        route = replay_fixture(wrapper, case)
        answer = await getattr(api, wrapper)("C", freq_code, **query, period=period)
        assert (answer.payload.count, answer.payload.data) == (0, []), case
        assert sent_query(route) == recorded_query(
            load_fixture(FIXTURES / wrapper / f"{case}.json")
        )
    sent = len(respx_mock.calls)
    for freq_code, period, implied in [("A", "202301", "M"), ("M", "2023", "A")]:
        arguments = {**SEVEN_TASKS[task], "freq_code": freq_code, "period": period}
        refusal = f"implies freq_code '{implied}', not '{freq_code}'"
        with pytest.raises(InvalidRequestError, match=refusal):
            await getattr(tasks, f"{task}_async")(**arguments)
    assert len(respx_mock.calls) == sent
    assert (
        'A month with ``freq_code`` ``"A"`` or a year with ``"M"`` is refused before the call'
        in _args(getattr(tasks, task))
    )


@pytest.mark.anyio
async def test_recent_is_refused_after_its_fourth_http_500(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """``period=recent`` answered HTTP 500 once more, so ``get_world_share`` refuses it before
    the call and names the periods (https://github.com/xippios/sdk-comtrade/issues/28)."""
    route = replay_fixture("get_world_share", "ch_recent_tried_again", match_params=BY_WORLD_SHARE)
    with pytest.raises(UpstreamError) as info:
        await api.get_world_share("C", "A", period=RECENT, reporter_code="757")
    assert info.value.status == 500
    assert sent_query(route) == {"period": "recent", "reporterCode": "757"}
    sent = len(respx_mock.calls)
    assert params.UNANSWERED_PERIODS == (RECENT,)
    with pytest.raises(InvalidRequestError, match=r"^period 'recent' is answered with HTTP 500"):
        await tasks.get_world_share_async("C", "A", reporter_code="757", period=RECENT)
    assert len(respx_mock.calls) == sent
    assert '``"recent"``, which the spec lists, is refused before the call' in _args(
        tasks.get_world_share
    )


def test_every_reporter_and_period_is_answered_uncut() -> None:
    """Without ``reporterCode`` and ``period`` ``getWorldShare`` answered 12,575 rows, about
    5 MB, uncut at 500 rows, so the call stays allowed; the answer is too large to keep as a
    recording, and its note gives its row count (https://github.com/xippios/sdk-comtrade/issues/75)."""
    assert params.WORLD_SHARE_CUT is None
    assert validate_world_share("C", "A") == {"type_code": "C", "freq_code": "A"}
    assert "every reporter and every period, 12,575 rows" in _args(tasks.get_world_share)


# The findings of the review of the third turn's head
# (https://github.com/xippios/sdk-comtrade/pull/95).


def test_list_classifications_names_the_hs_editions_that_get_data_refuses() -> None:
    """The ``cmd:<clCode>`` categories name every classification, while ``count_data`` and
    ``get_data`` refuse the HS editions and take ``HS`` (https://github.com/xippios/sdk-comtrade/issues/29)."""
    words = _args(tasks.list_classifications)
    assert '``get_data`` and ``list_commodities`` take (``"cmd:H6"`` is ``"H6"``' not in words
    assert (
        '``count_data`` and ``get_data`` refuse the HS editions, ``"H0"`` to ``"H6"``, and '
        'take ``"HS"``'
    ) in words


def test_a_malformed_world_share_period_is_refused_without_offering_recent(
    respx_mock: respx.MockRouter,
) -> None:
    """``recent`` is refused, so the refusal of a malformed period names years and months
    alone (https://github.com/xippios/sdk-comtrade/issues/28)."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_world_share("C", "A", reporter_code="757", period="2023x")
    assert not respx_mock.calls
    assert str(info.value) == (
        "period '2023x' is neither a year (YYYY, e.g. '2023') nor a month (YYYYMM, e.g. "
        "'202305'). Nothing was sent."
    )


# get_data past 12 periods (https://github.com/xippios/sdk-comtrade/issues/36): its calls of
# 12, the ceiling of core's Ceiling with the MCP server's --split-periods, and the arguments
# that one call alone answers.


@pytest.fixture
def restore_the_ceiling() -> Iterator[None]:
    """The ceiling is process-wide: a test that sets it leaves the Python API's, 120, for the
    tests after it."""
    yield
    SERIES.set(SERIES.most)


PLAIN = {"PYTHON_COLORS": "0", "COLUMNS": "100"}
"""No colors, which Python 3.14's argparse adds under ``FORCE_COLOR``, and a width that
keeps argparse's text in the lines a test compares."""


@pytest.fixture
def plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin ``PLAIN`` for a test that compares argparse's text, whatever terminal the suite
    runs in; argparse reads both when it prints."""
    for name, value in PLAIN.items():
        monkeypatch.setenv(name, value)


def test_the_periods_go_in_calls_of_12_in_the_order_given() -> None:
    """``calls_of`` splits a list in the caller's order and form: 25 periods are three calls,
    12 are one, one period is one call and none is no call."""
    years: list[str | int] = [*range(2000, 2012), *map(str, range(2012, 2025))]
    assert [len(call) for call in calls_of(years)] == [12, 12, 1]
    assert calls_of(years)[0][0] == 2000
    assert calls_of(years)[2] == ["2024"]
    assert calls_of(years[:12]) == [years[:12]]
    assert calls_of("2023") == [["2023"]]
    assert calls_of(None) == []


@pytest.mark.usefixtures("plain_terminal")
def test_the_ceiling_of_get_data_and_its_option() -> None:
    """120 periods for the Python API and the HTTP router, the ceiling in force while no MCP
    server applied its options, and ``--split-periods`` on core's parser, 24 by default: two
    calls of 12, at most 5 requests a tool call. The ceiling is core's ``Ceiling``, whose two
    hooks ``tasks.py`` declares for the tool set (sdk-core ADR-0054, ADR-0063 decision 7)."""
    from xippios.core import Ceiling

    assert isinstance(SERIES, Ceiling)
    assert (SERIES.most, SERIES.mcp, SERIES.option, SERIES.unit) == (
        120,
        24,
        "--split-periods",
        "periods",
    )
    assert SERIES.value == 120
    assert tasks.mcp_add_options == SERIES.add_options
    assert tasks.mcp_apply_options == SERIES.apply_options
    tools = build()
    assert tools.option_defaults().split_periods == MCP_SERIES_PERIODS == 24
    parser = build_parser(server.name, add_options=tasks.mcp_add_options)
    assert parser.parse_args(["--split-periods", "36"]).split_periods == 36
    assert (
        "--split-periods PERIODS most periods one tool call fetches, 1 to 120 (default 24); "
        "comtrade_get_data sends a keyed count and a keyed data request for each 12 periods, "
        "so 24 periods take at most 5 requests"
    ) in " ".join(parser.format_help().split())


SPLIT_REFUSAL = (
    "the series ceiling, --split-periods on the MCP server, must be a whole number of periods "
    "from 1 to 120, got {!r}."
)
"""Core's ``Ceiling`` words the refusal of a ceiling outside 1 to 120 (sdk-core ADR-0054)."""


@pytest.mark.usefixtures("restore_the_ceiling", "plain_terminal")
def test_the_entry_point_applies_split_periods_or_exits_with_status_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``mcp.run`` hands the tool set to core's ``main``: without the option the MCP server
    starts with 24, ``--split-periods 36`` sets 36 before the server runs, and 121 ends the
    process with exit status 2 and the refusal on stderr, before anything is served, the
    ceiling unchanged. ``MCPServer.run`` is replaced on the class, so nothing is served."""
    from mcp.server.mcpserver import MCPServer

    served: list[dict[str, object]] = []
    monkeypatch.setattr(MCPServer, "run", lambda self, **kwargs: served.append(kwargs))
    monkeypatch.setattr(sys, "argv", ["xippios-comtrade-mcp"])
    run()
    assert SERIES.value == 24
    monkeypatch.setattr(sys, "argv", ["xippios-comtrade-mcp", "--split-periods", "36"])
    run()
    assert SERIES.value == 36
    assert served == [{"transport": "stdio"}, {"transport": "stdio"}]
    with pytest.raises(SystemExit) as refused:
        main(build, argv=["--split-periods", "121"])
    assert refused.value.code == 2
    assert capsys.readouterr().err.endswith(f"error: {SPLIT_REFUSAL.format(121)}\n")
    assert len(served) == 2, "nothing served after a refusal"
    assert SERIES.value == 36


@pytest.mark.anyio
@pytest.mark.usefixtures("restore_the_ceiling")
async def test_the_mcp_server_refuses_25_periods_naming_split_periods(
    respx_mock: respx.MockRouter,
) -> None:
    """With the MCP server's default, 24, 25 periods are refused before any call, in core's
    words naming the ceiling set for this process and ``--split-periods``; the ceiling is
    process-wide, so a Python call in that process meets it too."""
    tasks.mcp_apply_options(argparse.Namespace(split_periods=MCP_SERIES_PERIODS))
    periods = [str(year) for year in range(2000, 2025)]
    refusal = (
        "25 periods asked; one call fetches at most 24 periods, the ceiling set for this "
        "process (the MCP server starts with 24 by default; --split-periods raises it, up to "
        "120). Nothing was sent. Ask for fewer periods."
    )
    text = await mcp_call_text(server, "comtrade_get_data", {**CH_EXPORTS_2023, "period": periods})
    assert text == f"error: InvalidRequestError: {refusal}"
    with pytest.raises(InvalidRequestError) as python:
        await tasks.get_data_async(**{**CH_EXPORTS_2023, "period": periods})
    assert str(python.value) == refusal
    assert not respx_mock.calls, "refused before any call"


THIRTEEN_YEARS = [str(year) for year in range(2010, 2023)]
"""Thirteen years, two calls of ``get_data``: 12, then 1."""


def test_past_12_periods_aggregate_by_period_and_max_records_are_refused(
    respx_mock: respx.MockRouter,
) -> None:
    """One call alone answers ``aggregate_by`` naming ``period`` and ``max_records``: past 12
    periods each would act on every call of 12 apart, so each is refused before any call,
    naming the calls; with 12 periods both pass, and ``aggregate_by`` without ``period`` passes
    past 12."""
    summed = _refused(respx_mock, period=THIRTEEN_YEARS, aggregate_by=["cmdCode", "period"])
    assert summed == (
        "aggregate_by ['cmdCode', 'period'] names period, which UN Comtrade would sum within "
        "each call apart, and 13 periods go in 2 calls of at most 12. Nothing was sent. Ask "
        "for at most 12 periods, or leave period out of it."
    )
    capped = _refused(respx_mock, period=THIRTEEN_YEARS, max_records=500)
    assert capped == (
        "max_records 500 would cap the rows of each call apart, and 13 periods go in 2 calls "
        "of at most 12. Nothing was sent. Ask for at most 12 periods, or leave it out."
    )
    twelve = THIRTEEN_YEARS[:12]
    checked = validate_get(
        "C", "A", "HS", period=twelve, aggregate_by="period", max_records=500, series=True
    )
    assert (checked["aggregate_by"], checked["max_records"]) == ("period", 500)
    other = validate_get("C", "A", "HS", period=THIRTEEN_YEARS, aggregate_by="cmdCode", series=True)
    assert other["period"] == THIRTEEN_YEARS


def test_a_series_whose_calls_count_0_sends_no_data_request(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Thirteen years go in two calls, 12 and 1, each counted; both count 0, so no data
    request is sent, and the answer is the empty list with the note of a count of 0 and no
    ``meta.total``, since no count of UN Comtrade's counts the whole request (conventions §4).

    NOT RECORDED at these periods: ``count_zero_ch_1900.json``, Switzerland's count of 0 for
    1900, answers both counts at its own path; UN Comtrade answers alike for every year before
    1962, since it covers annual trade from 1962
    (``docs/upstream/help/read-me-first-disclaimer.md``) (conventions §10, kind 3).
    """
    counted = replay_fixture("get", "count_zero_ch_1900", match_params=COUNT_ONLY)
    years = [str(year) for year in range(1900, 1913)]
    result = tasks.get_data(**{**CH_EXPORTS_2023, "period": years})
    assert result.data == []
    assert result.meta.total is None
    assert result.meta.notes == [tasks.COUNTED_NONE]
    assert result.meta.request["period"] == years
    assert [query["period"] for query in sent_query_all(counted)] == [",".join(years[:12]), "1912"]
    assert len(respx_mock.calls) == counted.call_count == 2


def sent_query_all(route: respx.Route) -> list[dict[str, str]]:
    """The query of each request that ``route`` received, in order, credentials redacted."""
    return [dict(httpx.URL(url).params.multi_items()) for url in sent_urls(route)]


FOURTEEN_YEARS = [str(year) for year in range(2010, 2024)]
"""Fourteen years, two calls of ``get_data``: 2010 to 2021, then 2022 and 2023."""

CH_EXPORTS_14_YEARS: dict[str, Any] = {
    **CH_EXPORTS_2023,
    "period": FOURTEEN_YEARS,
    "breakdown_mode": "classic",
}
"""Switzerland's exports to the World over 14 years, the total row alone, as recorded."""

SERIES_COUNTS = ("count_ch_exports_2010_to_2021_classic", "count_ch_exports_2022_to_2023_classic")
SERIES_DATA = ("ch_exports_2010_to_2021_classic", "ch_exports_2022_to_2023_classic")
COUNT_BY_PERIOD = [*COUNT_ONLY, "period"]
BY_PERIOD = ["period"]


def _recorded_url(case: str) -> str:
    """The URL that the recording ``get/<case>.json`` was answered at."""
    return load_fixture(GET / f"{case}.json").request.url


def test_fourteen_years_are_counted_in_two_calls_then_fetched_in_order(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """Both calls are counted before either is fetched, each request as recorded, and the
    rows come call after call, one total row a year; ``meta.total`` is ``None``, since no
    count of UN Comtrade's counts the whole list (conventions §4), and no note names a period,
    since every year holds a row (https://github.com/xippios/sdk-comtrade/issues/36)."""
    routes = {
        **{
            case: replay_fixture("get", case, match_params=COUNT_BY_PERIOD)
            for case in SERIES_COUNTS
        },
        **{case: replay_fixture("get", case, match_params=BY_PERIOD) for case in SERIES_DATA},
    }
    before = datetime.now(UTC)
    result = tasks.get_data(**CH_EXPORTS_14_YEARS)
    after = datetime.now(UTC)
    assert [row.period for row in result.data] == FOURTEEN_YEARS
    totals = {
        (row.reporter_code, row.partner_code, row.customs_code, row.mot_code) for row in result.data
    }
    assert totals == {(757, 0, "C00", 0)}
    assert all(isinstance(row.primary_value, Decimal) for row in result.data)
    assert result.meta.total is None
    assert result.meta.notes == []
    assert result.meta.request == CH_EXPORTS_14_YEARS
    assert_time_between(result.meta.retrieved_at, before, after)
    first, second = ",".join(FOURTEEN_YEARS[:12]), "2022,2023"
    queries = [call.request.url.params for call in respx_mock.calls]
    order = [(query.get("countOnly"), query["period"]) for query in queries]
    assert order == [("true", first), ("true", second), (None, first), (None, second)]
    for case, route in routes.items():
        assert route.call_count == 1, case
        assert sent_query(route) == recorded_query(load_fixture(GET / f"{case}.json")), case


@pytest.mark.parametrize("failing", ["count", "data"])
def test_a_failure_of_the_second_call_names_the_periods_answered_before_it(
    failing: str, replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """The second call's count, or its data, answers HTTP 500 to each of the client's four
    attempts: the caller receives core's ``UpstreamError`` with the status, naming the call it
    stopped at and the call answered before it, and no row; nothing is sent after it.

    NOT RECORDED for these periods: ``count_cl_code_h6.json``, an HTTP 500 of
    ``data/v1/get``, served for the second call's count or data request, an outage that
    the operation answers alike whatever its query (conventions §10, kind 3). The other
    answers are the recordings of 14 years.
    """
    replay_fixture("get", SERIES_COUNTS[0], match_params=COUNT_BY_PERIOD)
    if failing == "count":
        stopped = SERIES_COUNTS[1]
        match = COUNT_BY_PERIOD
    else:
        replay_fixture("get", SERIES_COUNTS[1], match_params=COUNT_BY_PERIOD)
        replay_fixture("get", SERIES_DATA[0], match_params=BY_PERIOD)
        stopped, match = SERIES_DATA[1], BY_PERIOD
    failed = replay_fixture(
        "get", "count_cl_code_h6", match_params=match, url=_recorded_url(stopped)
    )
    with pytest.raises(UpstreamError) as info:
        tasks.get_data(**CH_EXPORTS_14_YEARS)
    assert info.value.status == 500
    assert str(info.value).endswith(
        "The series stopped at 2022 to 2023 after 1 period answered, 2010 to 2021, and returns "
        "nothing."
    )
    assert failed.call_count == 4, "the client's attempts"
    assert len(respx_mock.calls) == {"count": 5, "data": 7}[failing]
    assert respx_mock.calls.last.request.url.params["period"] == "2022,2023"


def test_a_total_above_100000_over_the_calls_is_refused_before_any_data_request(
    respx_mock: respx.MockRouter,
) -> None:
    """Each call counts under 100,000 and both together above it: ``QueryTooLarge`` names
    each call's count after the counts, before any data request, since ``get_data`` returns
    at most 100,000 records over its calls, as one call does.

    NOT RECORDED: the recorded counts of the two calls of 14 years, 12 and 2, changed in
    memory to 99,999 and 2 (conventions §10, kind 4).
    """
    for case, count in zip(SERIES_COUNTS, (99_999, 2), strict=True):
        recorded = load_fixture(GET / f"{case}.json")
        body = json.loads(response_from_fixture(recorded).content)
        body["count"] = count
        period = httpx.URL(recorded.request.url).params["period"]
        respx_mock.get(
            f"{BASE_URL}/data/v1/get/C/A/HS", params={"countOnly": "true", "period": period}
        ).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(QueryTooLarge) as info:
        tasks.get_data(**CH_EXPORTS_14_YEARS)
    assert str(info.value) == (
        "query would return 100,001 records; upstream serves at most 100,000 per call. The "
        "counts of the 2 calls were sent, 2010 to 2021 counting 99,999, 2022 to 2023 counting "
        "2, and no data fetched. get_data returns at most 100,000 records over all its calls, "
        "as one call does: ask for fewer periods, then narrow by reporter or raise the "
        "aggregation level (for example cmd_code 'AG2' instead of 'AG6'), and check each part "
        "with count_data (over MCP, the tool comtrade_count_data)."
    )
    assert len(respx_mock.calls) == 2
    assert all(call.request.url.params.get("countOnly") == "true" for call in respx_mock.calls)


def test_the_periods_without_a_row_are_named_in_a_note(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter
) -> None:
    """1900 to 1911 count 0 as one call, which is not fetched, and 2022 and 2023 answer a row
    each: the note names the 12 periods without a row, and ``meta.total`` stays ``None``.

    NOT RECORDED at these periods: ``count_zero_ch_1900.json``, Switzerland's count of 0 for
    1900, answers the count of 1900 to 1911; UN Comtrade answers alike for every year before
    1962, since it covers annual trade from 1962
    (``docs/upstream/help/read-me-first-disclaimer.md``) (conventions §10, kind 3). The count
    and the data of 2022 and 2023 are the recordings of 14 years.
    """
    early = [str(year) for year in range(1900, 1912)]
    years = [*early, "2022", "2023"]
    zero = replay_fixture(
        "get",
        "count_zero_ch_1900",
        match_params=COUNT_BY_PERIOD,
        url=f"{BASE_URL}/data/v1/get/C/A/HS?period={','.join(early)}&countOnly=true",
    )
    counted = replay_fixture("get", SERIES_COUNTS[1], match_params=COUNT_BY_PERIOD)
    fetched = replay_fixture("get", SERIES_DATA[1], match_params=BY_PERIOD)
    result = tasks.get_data(**{**CH_EXPORTS_14_YEARS, "period": years})
    assert [row.period for row in result.data] == ["2022", "2023"]
    assert result.meta.total is None
    assert result.meta.notes == [
        f"UN Comtrade answered no row for 12 of the 14 periods: {', '.join(early)}."
    ]
    assert (zero.call_count, counted.call_count, fetched.call_count) == (1, 1, 1)
    assert len(respx_mock.calls) == 3


def test_get_data_refuses_a_period_listed_twice_before_any_call(
    respx_mock: respx.MockRouter,
) -> None:
    """Past 12 periods a period listed twice can fall into two calls, whose rows ``get_data``
    joins, so it would come back twice and count twice toward 100,000: ``get_data`` refuses
    it before any request, naming it, past 12 periods and within 12 alike, a year given as
    text and as a number being one period. ``count_data`` sends a list as given, in one call
    (https://github.com/xippios/sdk-comtrade/pull/96, finding 1)."""
    past_12 = _refused(respx_mock, period=[*FOURTEEN_YEARS[:12], "2010"])
    assert past_12 == "period '2010' is listed twice. Nothing was sent. Ask for each period once."
    within_12 = _refused(respx_mock, period=["2022", "2023", 2023])
    assert within_12 == "period 2023 is listed twice. Nothing was sent. Ask for each period once."
    assert validate_get("C", "A", "HS", period=["2023", "2023"])["period"] == ["2023", "2023"]


# Without a key: the two previews (https://github.com/xippios/sdk-comtrade/issues/23), the
# twins of getMetadata, getDa and getDaTariffline (#25), and the column descriptions (#27).

KEY = "Ocp-Apim-Subscription-Key"
"""The header that carries the key, which no keyless task sends."""

CH_COFFEE_FROM_BRAZIL_2023: dict[str, Any] = {
    "type_code": "C",
    "freq_code": "A",
    "cl_code": "HS",
    "reporter_code": "757",
    "period": "2023",
    "partner_code": "76",
    "cmd_code": "090111",
    "flow_code": "M",
}
"""Switzerland's 2023 imports of ``090111`` from Brazil, the query of the recorded tariff lines
of ``previewTariffline`` and of the keyed ``getTariffline``."""

CH_2023_DATASETS: dict[str, Any] = {
    "type_code": "C", "freq_code": "A", "cl_code": "HS", "reporter_code": "757",
    "period": "2023",
}  # fmt: skip
"""Switzerland's 2023 datasets, the query of each recorded twin and of its keyed operation."""


def _recorded_rows(fixtures_dir: Path, wrapper: str, case: str) -> list[dict[str, Any]]:
    """The rows of a recorded answer, as upstream sent them."""
    body = load_fixture(fixtures_dir / wrapper / f"{case}.json").response.body or ""
    rows: list[dict[str, Any]] = json.loads(body)["data"]
    return rows


def test_get_data_preview_answers_without_the_key(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``public/v1/preview`` answers Switzerland's 2023 exports to the World with the total row
    alone, the row of ``data/v1/get``'s 32 whose customs procedure, mode of transport and second
    partner are the totals, field for field."""
    route = replay_fixture("preview", "ch_exports_2023")
    result = tasks.get_data_preview(**CH_EXPORTS_2023)
    sent = route.calls.last.request
    assert sent.url.path == "/public/v1/preview/C/A/HS"
    assert KEY not in sent.headers
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "preview" / "ch_exports_2023.json")
    )
    assert result.meta.endpoint == "public/v1/preview"
    assert result.meta.request == CH_EXPORTS_2023
    assert result.meta.total is None
    assert result.meta.published_at is None
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}
    [row] = result.data
    assert isinstance(row, TradeDataRecord)
    assert (row.customs_code, row.mot_code, row.partner2_code) == ("C00", 0, 0)
    assert row.primary_value == Decimal("419922543423.509")
    [total] = [
        keyed
        for keyed in _recorded_rows(fixtures_dir, "get", "ch_exports_2023")
        if (keyed["customsCode"], keyed["motCode"], keyed["partner2Code"]) == ("C00", 0, 0)
    ]
    assert _recorded_rows(fixtures_dir, "preview", "ch_exports_2023") == [total]


def test_get_tariffline_data_preview_answers_the_tariff_lines_without_the_key(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``public/v1/previewTariffline`` answers the 47 tariff lines that the keyed
    ``data/v1/getTariffline`` answered for the query, in another order, each read into the
    row model of the 34 fields of ``TradeDataTarifflineRecord``."""
    route = replay_fixture("preview_tariffline", "ch_coffee_imports_from_brazil_2023")
    result = tasks.get_tariffline_data_preview(**CH_COFFEE_FROM_BRAZIL_2023)
    sent = route.calls.last.request
    assert sent.url.path == "/public/v1/previewTariffline/C/A/HS"
    assert KEY not in sent.headers
    assert result.meta.endpoint == "public/v1/previewTariffline"
    assert result.meta.request == CH_COFFEE_FROM_BRAZIL_2023
    assert len(TradeDataTarifflineRecord.model_fields) == 34
    assert len(result.data) == 47
    assert all(isinstance(row, TradeDataTarifflineRecord) for row in result.data)
    assert {(row.reporter_code, row.period, row.partner_code) for row in result.data} == {
        (757, 2023, 76)
    }
    assert {row.cmd_code for row in result.data} == {"090111"}
    assert {row.mot_code for row in result.data} == {1000, 2200, 3100, 3200}
    assert {(row.partner2_code, row.mos_code) for row in result.data} == {(-1, "-1")}
    for code in ("partner2_code -1", "mos_code -1"):
        assert any(code in note for note in result.meta.notes), code
    assert all(isinstance(row.primary_value, Decimal) for row in result.data)
    preview = _recorded_rows(
        fixtures_dir, "preview_tariffline", "ch_coffee_imports_from_brazil_2023"
    )
    keyed = _recorded_rows(fixtures_dir, "get_tariffline", "ch_coffee_imports_from_brazil_2023")
    assert sorted(map(json.dumps, preview)) == sorted(map(json.dumps, keyed))


def test_get_tariffline_data_preview_answers_a_year_without_a_row_with_an_empty_list(
    replay_fixture: ReplayFixture,
) -> None:
    """``public/v1/previewTariffline`` answers the query of the 47 tariff lines with HTTP 200 and
    no row for 2018 (``docs/upstream/OBSERVED.md``, "A preview 1.5 s after an answer of `preview`
    draws HTTP 429")."""
    replay_fixture(
        "preview_tariffline", "ch_coffee_imports_from_brazil_2018_after_preview_tariffline"
    )
    result = tasks.get_tariffline_data_preview(**{**CH_COFFEE_FROM_BRAZIL_2023, "period": "2018"})
    assert result.data == []
    assert result.meta.total is None


def test_the_twins_answer_what_their_keyed_operations_answer(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """Each twin honours ``reporterCode`` and ``period``, which its spec does not list: it
    answers Switzerland's 2023 alone, the rows its keyed operation answered."""
    for twin, keyed in (
        ("public_get_metadata", "get_metadata"),
        ("public_get_da", "get_da"),
        ("public_get_da_tariffline", "get_da_tariffline"),
    ):
        assert _recorded_rows(fixtures_dir, twin, "ch_2023") == _recorded_rows(
            fixtures_dir, keyed, "ch_2023"
        )
    replay_fixture("public_get_metadata", "ch_2023")
    replay_fixture("get_metadata", "ch_2023")
    preview = tasks.get_metadata_preview(**CH_2023_DATASETS)
    assert preview.data == tasks.get_metadata(**CH_2023_DATASETS).data
    replay_fixture("public_get_da", "ch_2023")
    replay_fixture("get_da", "ch_2023")
    availability = tasks.get_data_availability_preview(**CH_2023_DATASETS)
    assert availability.data == tasks.get_data_availability(**CH_2023_DATASETS).data


@pytest.mark.parametrize(
    ("task", "endpoint", "wrapper"),
    [
        ("get_metadata_preview", "public/v1/getMetadata", "public_get_metadata"),
        ("get_data_availability_preview", "public/v1/getDA", "public_get_da"),
        ("get_tariffline_availability_preview", "public/v1/getDATariffline",
         "public_get_da_tariffline"),
    ],
)  # fmt: skip
def test_a_twin_sends_no_key_and_names_its_operation(
    task: str, endpoint: str, wrapper: str, replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    route = replay_fixture(wrapper, "ch_2023")
    result = getattr(tasks, task)(**CH_2023_DATASETS)
    sent = route.calls.last.request
    assert sent.url.path == f"/{endpoint}/C/A/HS"
    assert KEY not in sent.headers
    assert sent_query(route) == {"reporterCode": "757", "period": "2023"}
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / wrapper / "ch_2023.json")
    )
    assert result.meta.endpoint == endpoint
    assert result.meta.request == CH_2023_DATASETS
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}
    [dataset] = result.data
    assert (dataset.reporter_code, dataset.period) == (757, 2023)


def test_get_tariffline_availability_preview_reads_the_tariff_line_datasets(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """One tariff-line dataset of Switzerland's 2023, as the twin and the keyed
    ``data/v1/getDaTariffline`` both answered it, read by one model."""
    replay_fixture("public_get_da_tariffline", "ch_2023")
    [dataset] = tasks.get_tariffline_availability_preview(**CH_2023_DATASETS).data
    assert isinstance(dataset, DataAvailabilityTariffline)
    assert dataset.dataset_code == 20757202301202100
    assert (dataset.classification_code, dataset.reporter_iso) == ("H6", "CHE")
    assert dataset.total_records == 2_955_451
    assert dataset.length_cmd_code == 6
    assert dataset.first_released == datetime(2024, 2, 2, 4, 55, 14, 93333)
    assert dataset.last_released.tzinfo is None
    keyed = load_fixture(fixtures_dir / "get_da_tariffline" / "ch_2023.json").response.body
    assert DataAvailabilityTarifflineResponse.model_validate_json(keyed or "").data == [dataset]


PREVIEWS = {
    "get_data_preview": CH_EXPORTS_2023,
    "get_tariffline_data_preview": CH_COFFEE_FROM_BRAZIL_2023,
}
"""Each preview and the recorded query it is called with."""


@pytest.mark.parametrize("task", list(PREVIEWS))
@pytest.mark.parametrize(
    ("argument", "value", "fragment"),
    [
        ("period", ["2022", "2023"], "period lists 2 periods; UN Comtrade's preview takes one"),
        ("period", FOURTEEN_YEARS[:13], "period lists 13 periods; UN Comtrade's preview takes"),
        ("cmd_code", ["0901", "090111"], "cmd_code lists 2 product codes; UN Comtrade's preview"),
        ("cmd_code", "ALL", "cmd_code 'ALL' is not a HS product code"),
    ],
)
def test_a_preview_refuses_a_second_period_or_product_code_before_the_call(
    task: str, argument: str, value: str | list[str], fragment: str, respx_mock: respx.MockRouter
) -> None:
    """The Help Center limits a preview to "1 single period and product per call"
    (``docs/upstream/help/subscriptions.md``), so a second is refused before the call, and
    thirteen periods by that limit, not by the 12 of ``data/v1/get``. ``"ALL"`` is refused by
    shape, as by every task but ``count_data`` and ``get_data``: only ``data/v1/get`` was
    recorded answering it (https://github.com/xippios/sdk-comtrade/pull/97, finding 1)."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**{**PREVIEWS[task], argument: value})
    assert str(info.value).startswith(fragment)
    assert str(info.value).count("Nothing was sent.") == 1
    assert not respx_mock.calls


KEYED_TWINS = {"get_data_preview": "get_data", "get_tariffline_data_preview": "get_tariffline_data"}
"""Each preview and the keyed task of its own operation, which takes more than one period and
product code a call."""


@pytest.mark.anyio
@pytest.mark.parametrize("task", list(PREVIEWS))
@pytest.mark.parametrize(
    ("argument", "value", "what"),
    [("period", ["2022", "2023"], "period"), ("cmd_code", ["0901", "090111"], "product code")],
)
async def test_a_preview_s_refusal_names_the_keyed_task_of_its_own_operation_and_its_tool(
    task: str, argument: str, value: list[str], what: str, respx_mock: respx.MockRouter
) -> None:
    """A preview refused for a second period or product code sends the caller to the keyed
    task of the same data, ``get_data`` or ``get_tariffline_data``, and names its MCP tool,
    in Python and over MCP (conventions §8; https://github.com/xippios/sdk-comtrade/issues/100).
    """
    keyed = KEYED_TWINS[task]
    advice = (
        f"Call it once for each {what}, or call {keyed} (over MCP, the tool comtrade_{keyed}) "
        "with the key."
    )
    query = {**PREVIEWS[task], argument: value}
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**query)
    assert str(info.value).endswith(advice)
    refused = await mcp_call_text(server, f"comtrade_{task}", query)
    assert refused.endswith(advice)
    assert not respx_mock.calls


@pytest.mark.parametrize("task", list(PREVIEWS))
def test_a_preview_takes_one_period_and_one_product_code_as_a_list(
    task: str, respx_mock: respx.MockRouter
) -> None:
    """One code as a list of one, as every other task takes it.

    NOT RECORDED: an empty answer in the recorded envelope's shape, ``count`` 0 and no row,
    the request alone being asserted (conventions §10, kind 2).
    """
    route = respx_mock.get(url__startswith=BASE_URL).mock(
        return_value=httpx.Response(
            200, json={"elapsedTime": "0.01 secs", "count": 0, "data": [], "error": ""}
        )
    )
    query = {**PREVIEWS[task], "period": ["2023"], "cmd_code": [PREVIEWS[task]["cmd_code"]]}
    assert getattr(tasks, task)(**query).data == []
    sent = sent_query(route)
    assert (sent["period"], sent["cmdCode"]) == ("2023", PREVIEWS[task]["cmd_code"])


KEYLESS_TASKS = {
    **PREVIEWS,
    "get_metadata_preview": CH_2023_DATASETS,
    "get_data_availability_preview": CH_2023_DATASETS,
    "get_tariffline_availability_preview": CH_2023_DATASETS,
}
"""The five keyless tasks of 0.5.0, each with its recorded query."""


@pytest.mark.parametrize("task", list(KEYLESS_TASKS))
@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        ({"reporter_code": "756"}, "756 is not a reporter_code in the packaged Reporters list"),
        ({"period": "202301"}, "period '202301' is a month, which implies freq_code 'M'"),
        ({"cl_code": "XX"}, "'XX' is not a cl_code in the packaged clCode list"),
    ],
)
def test_the_keyless_tasks_check_their_arguments_before_the_call(
    task: str, arguments: dict[str, Any], fragment: str, respx_mock: respx.MockRouter
) -> None:
    """A code that its packaged list lacks, and a month with ``freq_code`` ``"A"``, which the
    six operations asked for one answered with no row, are refused before the call."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)(**{**KEYLESS_TASKS[task], **arguments})
    assert str(info.value).startswith(fragment)
    assert not respx_mock.calls


def test_list_trade_data_items_returns_the_packaged_table(respx_mock: respx.MockRouter) -> None:
    """Upstream's description of each column of the trade data and where it occurs, the 50 rows
    of ``TradeDataItems.json`` as packaged, without a request."""
    result = tasks.list_trade_data_items()
    assert not respx_mock.calls, "packaged: no upstream call"
    assert len(result.data) == 50
    assert all(isinstance(row, TradeDataItem) for row in result.data)
    assert result.meta.endpoint == "files/v1/app/reference/TradeDataItems.json"
    assert result.meta.retrieved_at == PackagedList.load(PACKAGE, "TradeDataItems").fetched
    assert result.meta.vintage is None
    assert result.meta.request == {}
    [primary] = [row for row in result.data if row.data_item == "primaryValue"]
    assert primary.description == "Primary trade values (taken from CIF or FOB values)"
    assert primary.is_in_data_api_commodity
    assert primary.is_in_bulk_file_tariffline


@pytest.mark.anyio
async def test_the_keyless_tools_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("preview", "ch_exports_2023")
    replay_fixture("public_get_da_tariffline", "ch_2023")
    preview = await mcp_call(server, "comtrade_get_data_preview", CH_EXPORTS_2023)
    [row] = preview["data"]
    assert (row["reporter_code"], row["customs_code"]) == (757, "C00")
    datasets = await mcp_call(
        server, "comtrade_get_tariffline_availability_preview", CH_2023_DATASETS
    )
    assert datasets["data"][0]["length_cmd_code"] == 6
    items = await mcp_call(server, "comtrade_list_trade_data_items", {})
    assert len(items["data"]) == 50


# With the key: the tariff lines and their datasets (https://github.com/xippios/sdk-comtrade/issues/24).

PLACEHOLDER = "placeholder-for-fixture-replay"
"""The key that core's plugin pins for every offline test."""


def test_get_tariffline_data_answers_the_tariff_lines_with_the_key(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``data/v1/getTariffline`` answered the free key with 47 tariff lines, the rows that the
    keyless preview answered for the query, in another order: one keyed request, no count
    before it, and no ``meta.total``."""
    route = replay_fixture("get_tariffline", "ch_coffee_imports_from_brazil_2023")
    result = tasks.get_tariffline_data(**CH_COFFEE_FROM_BRAZIL_2023)
    [sent] = [call.request for call in route.calls]
    assert sent.url.path == "/data/v1/getTariffline/C/A/HS"
    assert sent.headers[KEY] == PLACEHOLDER
    assert "countOnly" not in sent.url.params
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_tariffline" / "ch_coffee_imports_from_brazil_2023.json")
    )
    assert result.meta.endpoint == "data/v1/getTariffline"
    assert result.meta.request == CH_COFFEE_FROM_BRAZIL_2023
    assert result.meta.total is None
    assert result.meta.published_at is None
    assert result.meta.names["partner_code"] == {"76": "Brazil"}
    assert len(result.data) == 47
    assert all(isinstance(row, TradeDataTarifflineRecord) for row in result.data)
    assert {row.classification_code for row in result.data} == {"H6"}
    assert not [note for note in result.meta.notes if note.startswith("UN Comtrade returned")]
    replay_fixture("preview_tariffline", "ch_coffee_imports_from_brazil_2023")
    preview = tasks.get_tariffline_data_preview(**CH_COFFEE_FROM_BRAZIL_2023)
    assert sorted(row.model_dump_json() for row in result.data) == sorted(
        row.model_dump_json() for row in preview.data
    )


def test_get_tariffline_data_counts_nothing_first(fixtures_dir: Path) -> None:
    """``countOnly`` on ``getTariffline`` counted 10 records for the query that answered 47
    rows, so no count of UN Comtrade's tells the rows of a query of tariff lines: no task
    counts them, and ``get_tariffline_data``'s description says why it refuses no query
    above 100,000 records before the call (https://github.com/xippios/sdk-comtrade/issues/24)."""
    counted = load_fixture(
        fixtures_dir / "get_tariffline" / "count_ch_coffee_imports_from_brazil_2023.json"
    )
    assert "countOnly=true" in counted.request.url
    assert json.loads(counted.response.body or "")["count"] == 10
    rows = _recorded_rows(fixtures_dir, "get_tariffline", "ch_coffee_imports_from_brazil_2023")
    assert len(rows) == 47
    assert "count_tariffline_data" not in tasks.__all__
    description, _, _ = (inspect.getdoc(tasks.get_tariffline_data) or "").partition("\n\nArgs:")
    words = " ".join(description.split())
    assert "No count comes first: ``countOnly`` counted 10 records for a query of 47 rows" in words
    assert "an answer of 100,000 rows may be cut" in words


def test_include_desc_fills_the_names_of_the_tariff_lines(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """With ``includeDesc`` the 47 rows carry the names and ISO codes of their codes, and every
    other field as without it; ``cmdDesc`` alone stays null."""
    route = replay_fixture(
        "get_tariffline", "ch_coffee_imports_from_brazil_2023_include_desc",
        match_params=["includeDesc"],
    )  # fmt: skip
    result = tasks.get_tariffline_data(**CH_COFFEE_FROM_BRAZIL_2023, include_desc=True)
    assert sent_query(route)["includeDesc"] == "true"
    assert result.meta.request == {**CH_COFFEE_FROM_BRAZIL_2023, "include_desc": True}
    assert len(result.data) == 47
    named = {
        (row.reporter_desc, row.reporter_iso, row.partner_desc, row.partner_iso, row.flow_desc,
         row.customs_desc, row.partner2_desc, row.qty_unit_abbr, row.alt_qty_unit_abbr)
        for row in result.data
    }  # fmt: skip
    assert named == {
        ("Switzerland", "CHE", "Brazil", "BRA", "Import", "Clearance for home use", "N/A", "kg",
         "kg")
    }  # fmt: skip
    assert {(row.mot_code, row.mot_desc) for row in result.data} == {
        (1000, "Air"), (2200, "Inland waterway"), (3100, "Railway"), (3200, "Road"),
    }  # fmt: skip
    assert {row.cmd_desc for row in result.data} == {None}

    def unnamed(case: str) -> list[str]:
        rows = _recorded_rows(fixtures_dir, "get_tariffline", case)
        named = ("Desc", "ISO", "Abbr")
        return sorted(
            json.dumps({k: v for k, v in row.items() if not k.endswith(named)}) for row in rows
        )

    assert unnamed("ch_coffee_imports_from_brazil_2023_include_desc") == unnamed(
        "ch_coffee_imports_from_brazil_2023"
    )


def test_max_records_caps_the_tariff_lines_and_a_note_says_more_may_match(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``maxRecords=5`` answered 5 of the 47 rows: the task takes it as ``max_records``, and
    since no count says whether the query holds more, a note says that it may."""
    route = replay_fixture(
        "get_tariffline", "ch_coffee_imports_from_brazil_2023_max_records_5",
        match_params=["maxRecords"],
    )  # fmt: skip
    result = tasks.get_tariffline_data(**CH_COFFEE_FROM_BRAZIL_2023, max_records=5)
    assert sent_query(route)["maxRecords"] == "5"
    assert result.meta.request == {**CH_COFFEE_FROM_BRAZIL_2023, "max_records": 5}
    assert result.meta.total is None
    assert len(result.data) == 5
    whole = _recorded_rows(fixtures_dir, "get_tariffline", "ch_coffee_imports_from_brazil_2023")
    capped = _recorded_rows(
        fixtures_dir, "get_tariffline", "ch_coffee_imports_from_brazil_2023_max_records_5"
    )
    assert all(row in whole for row in capped)
    assert (
        "UN Comtrade returned 5 records, the most that max_records=5 asks for: the query may "
        "hold more, and no count of UN Comtrade's tells how many."
    ) in result.meta.notes


def test_an_answer_of_the_most_records_a_call_serves_may_be_cut(
    replay_fixture: ReplayFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer that reaches ``RECORD_LIMIT`` rows may be cut: UN Comtrade serves at most
    100,000 records a call and cut ``data/v1/get``'s answers there without a word ("Over
    100,000 records the answer is cut without a word"), which no count foresees for tariff
    lines, so a note says so, in one sentence: the fact alone, no advice (conventions §4;
    https://github.com/xippios/sdk-comtrade/issues/101).

    The limit of 47 records is an input of the test, not an answer from UN Comtrade.
    """
    monkeypatch.setattr(tasks, "RECORD_LIMIT", 47)
    replay_fixture("get_tariffline", "ch_coffee_imports_from_brazil_2023")
    result = tasks.get_tariffline_data(**CH_COFFEE_FROM_BRAZIL_2023)
    assert len(result.data) == 47
    [cut] = [note for note in result.meta.notes if note.startswith("UN Comtrade returned")]
    assert cut == (
        "UN Comtrade returned 47 records, the most it serves in one call: the query may hold "
        "more, cut without a word, and no count of UN Comtrade's tells how many."
    )


def test_get_tariffline_data_refuses_h6_which_upstream_answered_with_http_500(
    fixtures_dir: Path, respx_mock: respx.MockRouter
) -> None:
    """``getTariffline`` answered Switzerland's 2023 in ``H6``, the edition it reported in,
    with HTTP 500, as ``data/v1/get`` did, so the task refuses ``H6`` before the call and names
    ``"HS"``, whose rows carry ``classification_code`` ``"H6"``."""
    failed = load_fixture(
        fixtures_dir / "get_tariffline" / "ch_coffee_imports_from_brazil_2023_cl_code_h6.json"
    )
    assert failed.response.status == 500
    assert "/data/v1/getTariffline/C/A/H6?" in failed.request.url
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_tariffline_data(**{**CH_COFFEE_FROM_BRAZIL_2023, "cl_code": "H6"})
    assert str(info.value) == (
        "cl_code 'H6' is answered with HTTP 500 by UN Comtrade's data/v1/getTariffline. Nothing "
        "was sent. Ask for 'HS' instead: its rows name the edition each reporter used in "
        "classification_code."
    )
    assert not respx_mock.calls


def test_the_tariff_line_tasks_take_the_arguments_of_their_operations() -> None:
    """``get_tariffline_data`` takes those of ``get_data`` but ``aggregate_by`` and
    ``breakdown_mode``, which ``getTariffline``'s spec does not list, and ``mos_code``, a
    service's mode of supply, where its spec takes goods alone; ``get_tariffline_availability``
    those of ``get_data_availability``."""
    data = list(inspect.signature(tasks.get_data).parameters)
    lines = list(inspect.signature(tasks.get_tariffline_data).parameters)
    assert lines == [
        name for name in data if name not in {"aggregate_by", "breakdown_mode", "mos_code"}
    ]
    assert list(inspect.signature(tasks.get_tariffline_availability).parameters) == list(
        inspect.signature(tasks.get_data_availability).parameters
    )


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        ({"period": FOURTEEN_YEARS[:13]}, "period lists 13 periods, more than the 12 that the"),
        ({"cmd_code": "ALL"}, "cmd_code 'ALL' is not a HS product code"),
        ({"cmd_code": "09011a"}, "cmd_code '09011a' is not a HS product code"),
        ({"reporter_code": "756"}, "756 is not a reporter_code in the packaged Reporters list"),
        ({"period": "202301"}, "period '202301' is a month, which implies freq_code 'M'"),
        ({"max_records": 0}, "max_records 0 is not a number of rows from 1 to 100,000"),
        ({"cl_code": "XX"}, "'XX' is not a cl_code in the packaged clCode list"),
    ],
)
def test_get_tariffline_data_checks_its_arguments_before_the_call(
    arguments: dict[str, Any], fragment: str, respx_mock: respx.MockRouter
) -> None:
    """Every argument is checked before the keyed call, as ``get_data``'s are, up to 12
    periods, one call's; ``"ALL"`` is refused by shape, as by every task but ``count_data``
    and ``get_data``, since only ``data/v1/get`` was recorded answering it. Product codes are
    checked by shape alone, and no classification file is fetched."""
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_tariffline_data(**{**CH_COFFEE_FROM_BRAZIL_2023, **arguments})
    assert str(info.value).startswith(fragment)
    assert "Nothing was sent." in str(info.value)
    assert not respx_mock.calls


@pytest.mark.parametrize(
    ("task", "check", "operation", "cl_code"),
    [
        ("get_tariffline_data", "validate_tariffline", "data/v1/getTariffline", "HS"),
        ("get_suv", "validate_suv", "data/v1/getSUV", "HS"),
        ("get_trade_matrix", "validate_trade_matrix", "data/v1/getTradeMatrix", "TM"),
    ],
)
def test_a_13th_period_is_the_packages_own_refusal_where_no_recording_shows_one(
    task: str, check: str, operation: str, cl_code: str, respx_mock: respx.MockRouter
) -> None:
    """The refusal says what the package sends, and claims no limit of UN Comtrade's on an
    operation that was never asked 13 periods: ``data/v1/get`` and ``tools/v1/getTradeBalance``
    were recorded refusing them, and their tasks' refusal says so
    (https://github.com/xippios/sdk-comtrade/issues/133). Twelve pass the check."""
    with pytest.raises(InvalidRequestError) as info:
        getattr(tasks, task)("C", "A", cl_code, period=FOURTEEN_YEARS[:13])
    assert str(info.value) == (
        "period lists 13 periods, more than the 12 that the package sends in one call of "
        f"{operation}. Nothing was sent. No recording shows what UN Comtrade answers to a 13th "
        "there; data/v1/get and tools/v1/getTradeBalance refused one. Split the query by period."
    )
    assert not respx_mock.calls
    twelve = getattr(importlib.import_module("xippios.comtrade.params"), check)(
        "C", "A", cl_code, period=FOURTEEN_YEARS[:12]
    )
    assert twelve["period"] == FOURTEEN_YEARS[:12]


def test_get_tariffline_availability_lists_the_tariff_line_datasets_with_the_key(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """``data/v1/getDaTariffline`` answered Switzerland's 2023 as one dataset with the key, the
    dataset its keyless twin answers."""
    route = replay_fixture("get_da_tariffline", "ch_2023")
    result = tasks.get_tariffline_availability(**CH_2023_DATASETS)
    sent = route.calls.last.request
    assert sent.url.path == "/data/v1/getDaTariffline/C/A/HS"
    assert sent.headers[KEY] == PLACEHOLDER
    assert sent_query(route) == recorded_query(
        load_fixture(fixtures_dir / "get_da_tariffline" / "ch_2023.json")
    )
    assert result.meta.endpoint == "data/v1/getDaTariffline"
    assert result.meta.request == CH_2023_DATASETS
    assert result.meta.names["reporter_code"] == {"757": "Switzerland"}
    [dataset] = result.data
    assert isinstance(dataset, DataAvailabilityTariffline)
    assert (dataset.total_records, dataset.length_cmd_code) == (2_955_451, 6)
    assert (dataset.first_released_text, dataset.first_released) == (
        "2024-02-02T04:55:14.0933333", datetime(2024, 2, 2, 4, 55, 14, 93333),
    )  # fmt: skip
    assert dataset.last_released_text == "2024-06-07T17:07:48.0633333"
    replay_fixture("public_get_da_tariffline", "ch_2023")
    assert tasks.get_tariffline_availability_preview(**CH_2023_DATASETS).data == [dataset]


def test_the_publication_dates_filter_the_tariff_line_datasets(
    replay_fixture: ReplayFixture, fixtures_dir: Path
) -> None:
    """The datasets published in 2024 are Switzerland's 2023 tariff lines alone, first
    released and last revised in 2024, where ``data/v1/getDa`` kept its 2022 too, revised in
    2024."""
    route = replay_fixture(
        "get_da_tariffline", "ch_published_2024", match_params=["publishedDateFrom"]
    )
    result = tasks.get_tariffline_availability(
        "C", "A", "HS", reporter_code="757", published_date_from="2024-01-01",
        published_date_to="2024-12-31",
    )  # fmt: skip
    assert sent_query(route) == {
        "reporterCode": "757", "publishedDateFrom": "2024-01-01", "publishedDateTo": "2024-12-31",
    }  # fmt: skip
    [dataset] = result.data
    assert (dataset.period, dataset.first_released.year, dataset.last_released.year) == (
        2023, 2024, 2024,
    )  # fmt: skip
    datasets = _recorded_rows(fixtures_dir, "get_da", "ch_published_2024")
    assert [row["period"] for row in datasets] == [2022, 2023]


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        ({"published_date_from": "2024-1-1"}, "published_date_from '2024-1-1' is not a day"),
        ({"reporter_code": "756"}, "756 is not a reporter_code in the packaged Reporters list"),
        ({"period": "202301"}, "period '202301' is a month, which implies freq_code 'M'"),
    ],
)
def test_get_tariffline_availability_checks_its_arguments_before_the_call(
    arguments: dict[str, Any], fragment: str, respx_mock: respx.MockRouter
) -> None:
    with pytest.raises(InvalidRequestError) as info:
        tasks.get_tariffline_availability(**{**CH_2023_DATASETS, **arguments})
    assert str(info.value).startswith(fragment)
    assert not respx_mock.calls


@pytest.mark.anyio
async def test_the_tariff_line_tools_end_to_end(replay_fixture: ReplayFixture) -> None:
    replay_fixture("get_tariffline", "ch_coffee_imports_from_brazil_2023")
    replay_fixture("get_da_tariffline", "ch_2023")
    lines = await mcp_call(server, "comtrade_get_tariffline_data", CH_COFFEE_FROM_BRAZIL_2023)
    assert len(lines["data"]) == 47
    assert lines["meta"]["endpoint"] == "data/v1/getTariffline"
    datasets = await mcp_call(server, "comtrade_get_tariffline_availability", CH_2023_DATASETS)
    assert datasets["data"][0]["total_records"] == 2_955_451
