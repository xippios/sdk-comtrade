"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers where no recording shows it, each request once:
now twelve, nine with the key and three without, on the four operations that no wrapper
served before them, ``data/v1/getSUV``, ``data/v1/getTradeMatrix``, ``data/v1/getMBS`` and
``public/v1/getMBS``, and on ``data/v1/get`` in the classification ``TM``, beside the trade
matrix (https://github.com/xippios/sdk-comtrade/issues/43). These tests send nothing upstream:
the run is answered from memory by recordings of this package, served at the requests each
test chooses.
"""

import dataclasses
import importlib.util
import json
import re
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import httpx
import pytest
import respx
from xippios.core import AsyncClient, InvalidRequestError
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.comtrade import api
from xippios.comtrade._client import API_KEY_ENV, BASE_URL, auth, config

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "record_values.py"
FIXTURES = ROOT / "tests" / "fixtures"
APIDOCS = ROOT / "docs" / "upstream" / "apidocs"
KEY_HEADER = "Ocp-Apim-Subscription-Key"
PLACEHOLDER = "placeholder-for-fixture-replay"
"""The key that core's plugin pins for every offline test, whatever the shell holds."""


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("record_values", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["record_values"] = module
    spec.loader.exec_module(module)
    return module


values = load_script()


@pytest.fixture(autouse=True)
def _no_pace(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run waits no pace after an answer in a test answered from memory; a test marked
    ``rate_limited`` keeps it, as it keeps the client's own."""
    if "rate_limited" not in request.keywords:
        monkeypatch.setattr(values, "PACE", 0.0, raising=False)


# What a run sends, read from the code.


def test_a_run_sends_at_most_12_requests_9_of_them_with_the_key() -> None:
    """Twelve recordings, each sent once by core's ``send_once``: 12 attempts at most, 9 of
    them with the key and the 3 of the Public product without it."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 12
    assert values.KEYED == sum(request.keyed for request in requests) == 9
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 3
    assert [request.keyed for request in requests] == [
        not request.path.startswith("/public/v1/") for request in requests
    ]
    assert {request.issue for request in requests} == {43}


HORSES_AND_COFFEE = {"period": "2022", "cmdCode": "010121,090111"}
"""The unit values of 2022 for ``010121``, the product of the document's example row, and
``090111``, coffee, in both flows, since ``getSUV`` takes no reporter."""

CH_EXPORTS_BY_SECTION = {
    "reporterCode": "757", "period": "2023", "partnerCode": "0",
    "cmdCode": "TOTAL,0,1,2,3,4,5,6,7,8,9", "flowCode": "X",
}  # fmt: skip
"""Switzerland's 2023 exports to the World, whose ``TOTAL`` counts 1 in ``TM``
(``tests/fixtures/get/count_cl_code_tm.json``), with the ten one-digit codes beside it."""

US_AND_JP_2022 = {"year": "2022", "country_code": "842,392"}
"""The USA, the area of the document's example row, and Japan, in 2022."""


def test_the_run_asks_for_the_four_operations_first_and_for_the_comparison_last() -> None:
    """The rows of each of the four operations, ``getMBS`` in both its tables with the key and
    then three ways without it, a month of unit values, a refusal of each keyed operation and,
    last, ``data/v1/get`` in ``TM``, which is compared with the trade matrix and which no new
    wrapper needs: so a run that stops early has kept the rows."""
    asked = [(request.path, request.params) for request in values.REQUESTS]
    assert asked == [
        ("/data/v1/getSUV/C/A/HS", HORSES_AND_COFFEE),
        ("/data/v1/getTradeMatrix/C/A/TM", CH_EXPORTS_BY_SECTION),
        ("/data/v1/getMBS", {"series_type": "T35.A.V.$", **US_AND_JP_2022}),
        ("/data/v1/getMBS", {"series_type": "T38.A.CF.", **US_AND_JP_2022}),
        ("/public/v1/getMBS", {"series_type": "T35.A.V.$", **US_AND_JP_2022}),
        (
            "/public/v1/getMBS",
            {"series_type": "T35.M.V.$", "country_code": "842,392", "period": "202206"},
        ),
        ("/public/v1/getMBS", {**US_AND_JP_2022, "period_type": "A"}),
        ("/data/v1/getSUV/C/M/HS", {**HORSES_AND_COFFEE, "period": "202206"}),
        ("/data/v1/getSUV/C/A/HS", {**HORSES_AND_COFFEE, "flowCode": "RX"}),
        ("/data/v1/getTradeMatrix/C/A/HS", {**CH_EXPORTS_BY_SECTION, "cmdCode": "TOTAL"}),
        ("/data/v1/getMBS", {**US_AND_JP_2022, "period_type": "A"}),
        ("/data/v1/get/C/A/TM", CH_EXPORTS_BY_SECTION),
    ]
    assert [(request.wrapper, request.case) for request in values.REQUESTS] == [
        ("get_suv", "horses_and_coffee_2022"),
        ("get_trade_matrix", "ch_exports_2023_by_section"),
        ("get_mbs", "us_and_jp_2022_t35"),
        ("get_mbs", "us_and_jp_2022_t38"),
        ("public_get_mbs", "us_and_jp_2022_t35"),
        ("public_get_mbs", "us_and_jp_202206_t35"),
        ("public_get_mbs", "us_and_jp_2022_no_series_type"),
        ("get_suv", "horses_and_coffee_202206"),
        ("get_suv", "horses_and_coffee_2022_flow_code_rx"),
        ("get_trade_matrix", "ch_exports_2023_cl_code_hs"),
        ("get_mbs", "us_and_jp_2022_no_series_type"),
        ("get", "ch_exports_2023_by_section_cl_code_tm"),
    ]


def documented(request: Any) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """The parameters that the OpenAPI document of ``request``'s product gives its operation,
    by name in the document's order, and the values that the request's path gives them."""
    product, version, name, *codes = request.path.strip("/").split("/")
    assert version == "v1"
    document = json.loads(
        (APIDOCS / {"data": "comtrade.json", "public": "public.json"}[product]).read_text("utf-8")
    )
    [(template, methods)] = [
        (template, methods)
        for template, methods in document["paths"].items()
        if template.strip("/").split("/")[0] == name
    ]
    named = [part.strip("{}") for part in template.strip("/").split("/")[1:]]
    parameters = {item["name"]: item for item in methods["get"]["parameters"]}
    return parameters, dict(zip(named, codes, strict=True))


def departures(request: Any) -> list[str]:
    """Each parameter at which ``request`` departs from its operation's document: a required
    one it leaves out, or one with a value outside the list that its ``enum`` or its
    description gives."""
    parameters, in_path = documented(request)
    sent = {**in_path, **request.params}
    found = []
    for name, parameter in parameters.items():
        listed = parameter["schema"].get("enum")
        words = re.search(r"Allowed values \([a-z-]+\): ([A-Z, ]+)\.", parameter["description"])
        if words is not None:
            listed = words.group(1).split(", ")
        if (name not in sent and parameter.get("required")) or (
            name in sent and listed is not None and sent[name] not in listed
        ):
            found.append(name)
    return found


def test_each_request_is_its_documents_but_for_the_refusals_it_asks() -> None:
    """No wrapper of the four operations exists before their recordings, so each request takes
    its path and its parameters' names from the operation's OpenAPI document, in the document's
    order. Three depart from it, at one parameter each, one for each keyed operation: the flow
    ``RX``, which ``getSUV`` does not list, the classification ``HS`` where ``getTradeMatrix``
    lists ``TM`` alone, and ``getMBS`` without ``series_type``, which the keyed operation alone
    requires."""
    for request in values.REQUESTS:
        parameters, in_path = documented(request)
        query = [name for name in parameters if name not in in_path]
        assert list(request.params) == [name for name in query if name in request.params], (
            request.case
        )
    found = {
        (request.wrapper, request.case): departures(request)
        for request in values.REQUESTS
        if departures(request)
    }
    assert found == {
        ("get_suv", "horses_and_coffee_2022_flow_code_rx"): ["flowCode"],
        ("get_trade_matrix", "ch_exports_2023_cl_code_hs"): ["clCode"],
        ("get_mbs", "us_and_jp_2022_no_series_type"): ["series_type"],
    }


def test_each_request_is_narrow_and_asks_for_json() -> None:
    """None of the four operations documents ``maxRecords``, and CI refuses a recording over
    256 KiB, so each request names one year or month and its products or its areas, two of
    either or the eleven codes of one exporter. ``format`` stays out
    (https://github.com/xippios/sdk-comtrade/issues/45)."""
    for request in values.REQUESTS:
        params = request.params
        [time_asked] = [params[name] for name in ("year", "period") if name in params]
        assert re.fullmatch(r"\d{4}|\d{6}", time_asked), request.case
        if "getMBS" in request.path:
            assert params["country_code"] == "842,392", request.case
        else:
            assert len(params["cmdCode"].split(",")) <= 11, request.case
        assert not {"maxRecords", "format"} & set(params), request.case


def test_two_operations_are_compared_on_one_query() -> None:
    """The trade matrix and ``data/v1/get`` in ``TM`` are asked one query, and the two
    ``getMBS`` one query with ``series_type`` and one without it, so that their answers show
    whether they hold the same rows."""
    asked = {(request.wrapper, request.case): request for request in values.REQUESTS}
    matrix = asked["get_trade_matrix", "ch_exports_2023_by_section"]
    final = asked["get", "ch_exports_2023_by_section_cl_code_tm"]
    assert matrix.params == final.params
    assert matrix.path.removeprefix("/data/v1/getTradeMatrix") == final.path.removeprefix(
        "/data/v1/get"
    )
    for case in ("us_and_jp_2022_t35", "us_and_jp_2022_no_series_type"):
        keyed, keyless = asked["get_mbs", case], asked["public_get_mbs", case]
        assert keyed.params == keyless.params
        assert (keyed.keyed, keyless.keyed) == (True, False)


@pytest.mark.anyio
async def test_the_request_in_tm_is_what_the_wrapper_of_get_sends(
    respx_mock: respx.MockRouter,
) -> None:
    """``data/v1/get`` has a wrapper, and the request in ``TM`` is the one it sends, path and
    query in its order and with the key: so its recording answers the replays of ``get_data``.

    NOT RECORDED: the request is answered with an HTTP 400 in the spec's ``ErrorResponse``
    shape, which ``classify`` raises before a payload is read; the test asserts only what was
    sent (conventions §10, kind 2).
    """
    route = respx_mock.get(url__startswith=BASE_URL).mock(
        return_value=httpx.Response(400, json={"error": "an input of the test", "details": None})
    )
    with pytest.raises(InvalidRequestError, match="an input of the test"):
        await api.get(
            "C", "A", "TM", reporter_code="757", period="2023", partner_code="0",
            cmd_code="TOTAL,0,1,2,3,4,5,6,7,8,9", flow_code="X",
        )  # fmt: skip
    [request] = [request for request in values.REQUESTS if request.wrapper == "get"]
    sent = route.calls.last.request
    assert (sent.url.path, sent.url.params.multi_items()) == (
        request.path,
        list(request.params.items()),
    )
    assert sent.headers.get(KEY_HEADER) == PLACEHOLDER
    assert request.keyed


Sent = tuple[str, tuple[tuple[str, str], ...]]
"""A request's path and its sorted query."""


def sent_by(path: Path) -> Sent:
    """The path and query of the request that the recording at ``path`` sent."""
    url = httpx.URL(json.loads(path.read_text("utf-8"))["request"]["url"])
    return url.path, tuple(sorted(url.params.multi_items()))


def recorded_requests(besides: set[Path]) -> set[Sent]:
    """The path and query of every request that a recording under ``tests/fixtures/``
    answers, but those at ``besides``: an HTTP 429, upstream's refusal of the pace, answers
    none."""
    return {
        sent_by(path)
        for path in FIXTURES.rglob("*.json")
        if path not in besides and json.loads(path.read_text("utf-8"))["response"]["status"] != 429
    }


def test_no_request_asks_again_what_a_recording_answers() -> None:
    """Each request has a fixture of its own, which holds that request's answer where it is
    committed, the run's own, and none repeats the request of another recording: so a
    fixture the run keeps is copied to ``tests/fixtures/`` without replacing one."""
    targets = [(request.wrapper, request.case) for request in values.REQUESTS]
    assert len(set(targets)) == len(targets)
    own = set()
    for request in values.REQUESTS:
        path = fixture_path(FIXTURES, request.wrapper, request.case)
        if path.exists():
            assert sent_by(path) == (request.path, tuple(sorted(request.params.items())))
            own.add(path)
    recorded = recorded_requests(own)
    repeated = {
        request.case
        for request in values.REQUESTS
        if (request.path, tuple(sorted(request.params.items()))) in recorded
    }
    assert repeated == set()
    asked = {(request.path, tuple(request.params.items())) for request in values.REQUESTS}
    assert len(asked) == values.LIMIT


def test_a_request_that_probes_http_500_goes_on_after_it_alone() -> None:
    """``Request.probes_500`` lets a run go on after an HTTP 500 and after no other server
    error; a request that does not probe it stops there. Each request of the four operations,
    asked here for the first time, probes it. The one of ``data/v1/get``, whose count of
    ``TOTAL`` in ``TM`` is recorded, does not, and it is the run's last, so that its HTTP 500
    leaves no other request unsent.

    Each bodiless response, the 500 and the 503 handed to the run's check alone, is an input
    of the test, not an answer from UN Comtrade.
    """
    [plain] = [request for request in values.REQUESTS if not request.probes_500]
    assert plain.path == "/data/v1/get/C/A/TM"
    assert plain is values.REQUESTS[-1]
    probe = values.REQUESTS[0]
    assert values.ends_the_run(probe, httpx.Response(500)) is None
    assert values.ends_the_run(plain, httpx.Response(500)) == (
        "HTTP 500, a server error that this request does not probe"
    )
    assert values.ends_the_run(probe, httpx.Response(503)) == (
        "HTTP 503, a server error that this request does not probe"
    )


# The run, answered from memory.


def recorded(wrapper: str, case: str) -> FixtureResponse:
    """One recorded answer of this package."""
    return load_fixture(fixture_path(FIXTURES, wrapper, case)).response


ANSWER = recorded("get_world_share", "ch_2023")
"""The answer each request is served with: the recorded keyless answer of Switzerland's 2023
world share, one row."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with the recorded keyless
    answer of the Public product's ``getWorldShare`` for Switzerland's 2023; a test asserts
    only what was sent and what the run keeps of it, never what UN Comtrade answers to these
    queries (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[httpx.Request] = []
        self.answers: dict[str, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by the case it is (conventions §10, kind 3)."""
        self.sent.append(request)
        case = case_of(request)
        chosen = self.answers.get(f"{case.wrapper}/{case.case}") or ANSWER
        if isinstance(chosen, Exception):
            raise chosen
        if isinstance(chosen, httpx.Response):
            return chosen
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)


def case_of(request: httpx.Request) -> Any:
    """The request of ``REQUESTS`` that ``request`` sends, by its path and query."""
    sent = (request.url.path, sorted(request.url.params.multi_items()))
    [found] = [
        candidate
        for candidate in values.REQUESTS
        if (candidate.path, sorted(candidate.params.items())) == sent
    ]
    return found


@pytest.fixture
def upstream(respx_mock: respx.MockRouter) -> Upstream:
    """UN Comtrade answered from memory by this package's recordings (conventions §10, kind 3)."""
    return Upstream(respx_mock)


def manifest(folder: Path) -> list[list[str]]:
    return [line.split("\t") for line in (folder / "manifest.tsv").read_text("utf-8").splitlines()]


def kept(folder: Path, number: int) -> Path:
    request = values.REQUESTS[number - 1]
    return fixture_path(folder, request.wrapper, request.case)


def test_a_run_sends_each_request_once_and_keeps_each_answer(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole run: 12 requests in their order, each once, the key with the 9 of the
    Comtrade product and none with the 3 of the Public one, and each answer kept as its
    fixture with its line in the manifest."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert sent.headers.get(KEY_HEADER) == (PLACEHOLDER if request.keyed else None)
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
        assert KEY_HEADER.lower() not in {name.lower() for name, _ in fixture.response.headers}
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 13)]
    assert rows[0][1:9] == [
        "#43",
        "get_suv/horses_and_coffee_2022.json",
        "key",
        "200",
        "application/json; charset=utf-8",
        str(len(ANSWER.content)),
        "1",
        "1",
    ]
    assert rows[4][1:4] == ["#43", "public_get_mbs/us_and_jp_2022_t35.json", "no key"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 12 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 9 with the key, 3 without; 12 attempts at most"
    )
    assert lines[1].startswith(
        "1/12 #43 get_suv/horses_and_coffee_2022: HTTP 200, count 1, 1 rows, "
    )
    assert lines[-1] == "sent 12 requests, 9 with the key"


def test_an_empty_answer_and_a_refusal_are_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty answer and a refusal of a value are answers the run records: each is kept,
    and every request after it is sent.

    NOT RECORDED at these queries: the empty answer of Switzerland's 1900 and the HTTP 400 of
    a malformed period, recordings of the Public product's ``getWorldShare`` served at other
    queries (conventions §10, kind 3).
    """
    refusal = recorded("get_world_share", "period_malformed")
    upstream.answers = {
        "get_suv/horses_and_coffee_2022_flow_code_rx": refusal,
        "get_mbs/us_and_jp_2022_t38": recorded("get_world_share", "ch_1900_empty"),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get_suv/horses_and_coffee_2022_flow_code_rx.json"]
    assert (refused[4], refused[5], refused[7], refused[8]) == ("400", "-", "-", "-")
    empty = rows["get_mbs/us_and_jp_2022_t38.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    fixture = load_fixture(kept(tmp_path, 9))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert (
        "9/12 #43 get_suv/horses_and_coffee_2022_flow_code_rx: HTTP 400, "
        f"{len(refusal.content):,} bytes: Invalid parameter value (The field period is invalid)\n"
    ) in out
    assert "12/12 #43 get/ch_exports_2023_by_section_cl_code_tm: HTTP 200, count 1, " in out


@pytest.mark.parametrize("number", range(1, 13))
def test_an_http_500_to_any_request_is_kept_and_leaves_no_other_unsent(
    number: int, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An operation never recorded can answer HTTP 500 while the others answer, as
    ``data/v1/get`` does in ``H6``: it is an answer the run keeps, sends no second time and
    goes on after. The run then returns 0, so its status is read from its row of the manifest.
    The last request, ``data/v1/get`` in ``TM``, probes none: its HTTP 500 is kept too and
    ends a run that has sent every other.

    NOT RECORDED at these queries: the HTTP 500 is the recording of ``data/v1/get``'s count in
    ``H6``, served at each request of the run in turn (conventions §10, kind 3).
    """
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": recorded("get", "count_cl_code_h6")}
    ends = number == values.LIMIT
    assert values.main(["--keep", str(tmp_path)]) == (1 if ends else 0)
    assert [case_of(sent) for sent in upstream.sent] == list(values.REQUESTS)
    assert [row[4] for row in manifest(tmp_path)] == [
        "500" if position == number else "200" for position in range(1, 13)
    ]
    assert load_fixture(kept(tmp_path, number)).response.status == 500
    assert capsys.readouterr().out.splitlines()[-1] == (
        "stopped after 12 requests, 9 with the key: Stop: HTTP 500, a server error that this "
        "request does not probe"
        if ends
        else "sent 12 requests, 9 with the key"
    )


def unauthorized() -> FixtureResponse:
    """The recorded HTTP 401 of ``data/v1/get`` to an unknown key, served at another request
    (conventions §10, kind 3)."""
    return recorded("get", "invalid_key")


def not_allowed() -> httpx.Response:
    """NOT RECORDED: the 403 "User not allowed" that the spec documents for a free key that an
    operation does not admit, composed in the shape of the recorded 401, ``statusCode`` and
    ``message`` (conventions §10, kind 2)."""
    return httpx.Response(403, json={"statusCode": 403, "message": "User not allowed"})


def test_a_403_that_names_no_quota_is_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An HTTP 403 "User not allowed" to the key, which the spec gives ``getTradeMatrix`` for a
    free key off its allow-list, says that the key does not reach the operation: an answer the
    run records once and goes on after (https://github.com/xippios/sdk-comtrade/issues/43)."""
    number = 2  # the trade matrix
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": not_allowed()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[number - 1][4] == "403"
    lines = capsys.readouterr().out.splitlines()
    assert lines[number].startswith(
        "2/12 #43 get_trade_matrix/ch_exports_2023_by_section: HTTP 403, "
    )
    assert lines[number].endswith(" bytes: User not allowed")
    assert lines[-1] == "sent 12 requests, 9 with the key"


def quota_spent() -> httpx.Response:
    """NOT RECORDED: the 403 that the spec documents for a spent quota, composed in the shape of
    the recorded 401 and 429, ``statusCode`` and ``message`` (conventions §10, kind 2)."""
    return httpx.Response(
        403,
        json={
            "statusCode": 403,
            "message": "Out of call volume quota. Quota will be replenished in 05:12:34.",
        },
    )


def server_error() -> httpx.Response:
    """NOT RECORDED: the recorded answer of Switzerland's 2023 world share served at HTTP 503,
    a form upstream was not seen to send for it (conventions §10, kind 4), at another request
    than its recording's, as ``Upstream`` serves it (kind 3)."""
    return httpx.Response(503, headers=ANSWER.headers, content=ANSWER.content)


STOPS: dict[str, tuple[Callable[[], Answer], str]] = {
    "429": (
        lambda: recorded("get", "count_rate_limited"),
        "HTTP 429, upstream's refusal of the pace",
    ),
    "401": (unauthorized, "HTTP 401, the key refused"),
    "403 quota": (quota_spent, "HTTP 403 naming the quota"),
    "503": (server_error, "HTTP 503, a server error that this request does not probe"),
}
"""Each answer that ends a run at any request with the key, and the reason its last line
gives. The 429 and the 401 are recordings of ``data/v1/get`` served at another request
(conventions §10, kind 3)."""


@pytest.mark.parametrize("stop", list(STOPS))
def test_the_run_stops_after_an_answer_that_ends_it(
    stop: str, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer that ends the run is kept with its line, and no request follows it: the
    run returns 1, its last line naming the requests sent and the reason."""
    answer, reason = STOPS[stop]
    number = 3  # getMBS in T35, with the key
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get_mbs/us_and_jp_2022_t35.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, {number} with the key: Stop: {reason}"


def test_a_401_without_the_key_is_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the key, an HTTP 401 refuses the key and ends a run; without it, it is an answer,
    which says that the operation needs one."""
    number = 5  # the keyless getMBS
    request = values.REQUESTS[number - 1]
    assert not request.keyed
    upstream.answers = {f"{request.wrapper}/{request.case}": unauthorized()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[number - 1][3:5] == ["no key", "401"]
    assert capsys.readouterr().out.splitlines()[-1] == "sent 12 requests, 9 with the key"


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 7  # a keyless request, after four with the key and two without
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 4 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(
    upstream: Upstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A list longer than ``LIMIT``, one request more than the run's own, is sent up to it: the
    thirteenth is never sent, and the run returns 1."""
    planned = list(values.REQUESTS)
    more = dataclasses.replace(planned[0], case="one_more", params={"period": "2021"})
    monkeypatch.setattr(values, "REQUESTS", (*planned, more))
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert [case_of(sent) for sent in upstream.sent] == planned
    assert len(manifest(tmp_path)) == values.LIMIT
    assert capsys.readouterr().out.splitlines()[-1] == (
        "stopped after 12 requests, 9 with the key: Stop: the limit of 12 requests, 12 sent"
    )


def test_a_folder_that_holds_a_run_is_refused(upstream: Upstream, tmp_path: Path) -> None:
    """The run is not sent again into the folder of an earlier one."""
    (tmp_path / "manifest.tsv").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        values.main(["--keep", str(tmp_path)])
    assert upstream.sent == []


def test_a_run_with_a_keyed_request_needs_the_key(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that sends the key checks its variable by name before it starts, and nine
    requests of this one send it: without the variable nothing is sent, the keyless ones
    neither, and no folder is made."""
    monkeypatch.delenv(API_KEY_ENV)
    with pytest.raises(SystemExit, match=f"^{API_KEY_ENV} is not set; nothing was sent$"):
        values.main(["--keep", str(tmp_path / "run")])
    assert upstream.sent == []
    assert not (tmp_path / "run").exists()


# The pace, against a local server.

SLOW = 1.0
"""How long the local server takes to answer, in seconds: a wait counted from the start of
a request would leave the next one that much closer to its answer."""


class SlowUpstream(BaseHTTPRequestHandler):
    """A server on this machine that answers each request after ``SLOW`` seconds, keeping when
    each arrived and when its answer went out.

    NOT RECORDED at these requests: each is answered with the recorded answer of
    ``data/v1/get`` to Switzerland's 2023 exports to North Korea (408), which counts 0, its
    status, headers and body as recorded; the test asserts only when each request was sent
    (conventions §10, kind 3).
    """

    answer: ClassVar[FixtureResponse] = recorded("get", "ch_kp_exports_2023_totals")
    arrived: ClassVar[list[float]] = []
    answered: ClassVar[list[float]] = []

    def do_GET(self) -> None:
        self.arrived.append(time.monotonic())
        time.sleep(SLOW)
        self.send_response_only(self.answer.status)
        for name, value in self.answer.headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(self.answer.content)))
        self.end_headers()
        self.wfile.write(self.answer.content)
        self.wfile.flush()
        self.answered.append(time.monotonic())

    def log_message(self, format: str, *args: Any) -> None:
        """Print nothing."""


@pytest.mark.network
@pytest.mark.rate_limited
def test_the_run_waits_its_pace_after_each_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next request leaves ``PACE``, 3 s, after a slow answer came back, whatever pace the
    client keeps of its own: the HTTP 429 "Rate limit is exceeded. Try again in 1 seconds."
    came back 0.26 s after the answer before it
    (``tests/fixtures/get/count_cl_code_h1_ch_2000_rate_limited.json``)."""
    SlowUpstream.arrived.clear()
    SlowUpstream.answered.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowUpstream)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        local = dataclasses.replace(config, base_url=f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setattr(values, "client", AsyncClient(local, auth=auth))
        run = values.Run(tmp_path)
        run.send(values.REQUESTS[0])
        run.send(values.REQUESTS[1])
    finally:
        server.shutdown()
        server.server_close()
    assert len(SlowUpstream.arrived) == 2
    assert values.PACE == 3.0
    assert SlowUpstream.arrived[1] - SlowUpstream.answered[0] >= 3.0
