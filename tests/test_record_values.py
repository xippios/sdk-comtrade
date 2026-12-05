"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once: the requests that no recording under ``tests/fixtures/`` answers yet, now four with the
key on the two tariff-line operations that a task wraps, ``getTariffline`` and
``getDaTariffline`` (https://github.com/xippios/sdk-comtrade/issues/24): what ``includeDesc``
fills, whether ``maxRecords`` caps the rows, whether the publication dates filter the
datasets, and whether the edition ``H6`` is answered. These tests send nothing upstream: the
run is answered from memory by recordings of this package, served at the requests each test
chooses.
"""

import dataclasses
import importlib.util
import json
import sys
import threading
import time
from collections.abc import Awaitable, Callable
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
from xippios.comtrade.api.get_da_tariffline import ENDPOINT as GET_DA_TARIFFLINE
from xippios.comtrade.api.get_da_tariffline import UPSTREAM_NAMES as GET_DA_TARIFFLINE_NAMES
from xippios.comtrade.api.get_tariffline import ENDPOINT as GET_TARIFFLINE
from xippios.comtrade.api.get_tariffline import UPSTREAM_NAMES as GET_TARIFFLINE_NAMES

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "record_values.py"
FIXTURES = ROOT / "tests" / "fixtures"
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
    ``rate_limited`` keeps it, as it keeps the client's limiter."""
    if "rate_limited" not in request.keywords:
        monkeypatch.setattr(values, "PACE", 0.0, raising=False)


# What a run sends, read from the code.


def test_a_run_sends_at_most_4_requests_each_with_the_key() -> None:
    """Four recordings of the two tariff-line operations, each sent once by core's
    ``send_once``: 4 attempts at most, each with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 4
    assert values.KEYED == sum(request.keyed for request in requests) == 4
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 0
    assert [request.issue for request in requests] == [24, 24, 24, 24]


COFFEE = {
    "reporterCode": "757", "period": "2023", "partnerCode": "76", "cmdCode": "090111",
    "flowCode": "M",
}  # fmt: skip
"""Switzerland's 2023 imports of ``090111`` from Brazil, the query of the recorded
``getTariffline`` answer ``ch_coffee_imports_from_brazil_2023``, 47 rows."""

PUBLISHED_2024 = {
    "reporterCode": "757", "publishedDateFrom": "2024-01-01", "publishedDateTo": "2024-12-31",
}  # fmt: skip
"""Switzerland's datasets published in 2024, the query of the recorded ``getDa`` answer
``ch_published_2024``."""


def test_the_run_asks_the_tariff_lines_three_ways_then_their_datasets() -> None:
    """The recorded query of tariff lines with ``includeDesc``, then with ``maxRecords=5``,
    beside its answer of 47 rows; Switzerland's tariff-line datasets published in 2024, as
    ``getDa`` was asked; and last the same tariff lines in the edition ``H6``, the one that
    ``data/v1/get`` answered with HTTP 500 for Switzerland's 2023, whose HTTP 500 the run
    probes and keeps."""
    asked = [(request.path, request.params) for request in values.REQUESTS]
    assert asked == [
        ("/data/v1/getTariffline/C/A/HS", {**COFFEE, "includeDesc": "true"}),
        ("/data/v1/getTariffline/C/A/HS", {**COFFEE, "maxRecords": "5"}),
        ("/data/v1/getDaTariffline/C/A/HS", PUBLISHED_2024),
        ("/data/v1/getTariffline/C/A/H6", COFFEE),
    ]
    assert [(request.wrapper, request.case) for request in values.REQUESTS] == [
        ("get_tariffline", "ch_coffee_imports_from_brazil_2023_include_desc"),
        ("get_tariffline", "ch_coffee_imports_from_brazil_2023_max_records_5"),
        ("get_da_tariffline", "ch_published_2024"),
        ("get_tariffline", "ch_coffee_imports_from_brazil_2023_cl_code_h6"),
    ]
    assert [request.probes_500 for request in values.REQUESTS] == [False, False, False, True]


_COFFEE_ARGUMENTS: dict[str, Any] = {
    "reporter_code": "757", "period": "2023", "partner_code": "76", "cmd_code": "090111",
    "flow_code": "M",
}  # fmt: skip

WRAPPERS: list[Callable[[], Awaitable[object]]] = [
    lambda: api.get_tariffline("C", "A", "HS", **_COFFEE_ARGUMENTS, include_desc=True),
    lambda: api.get_tariffline("C", "A", "HS", **_COFFEE_ARGUMENTS, max_records=5),
    lambda: api.get_da_tariffline(
        "C", "A", "HS", reporter_code="757", published_date_from="2024-01-01",
        published_date_to="2024-12-31",
    ),
    lambda: api.get_tariffline("C", "A", "H6", **_COFFEE_ARGUMENTS),
]  # fmt: skip
"""The call of a wrapper that sends each request of ``REQUESTS``, in its order."""


@pytest.mark.anyio
async def test_the_run_sends_what_the_wrappers_send(respx_mock: respx.MockRouter) -> None:
    """Each request is the one its wrapper sends, path and query in the wrapper's order and
    with the key: so the recordings answer the replays of the tasks over the wrappers.

    NOT RECORDED: each request is answered with an HTTP 400 in the spec's ``ErrorResponse``
    shape, which ``classify`` raises before a payload is read; the test asserts only what was
    sent (conventions §10, kind 2).
    """
    respx_mock.get(url__startswith=BASE_URL).mock(
        return_value=httpx.Response(400, json={"error": "an input of the test", "details": None})
    )
    for call in WRAPPERS:
        with pytest.raises(InvalidRequestError, match="an input of the test"):
            await call()
    sent = [call.request for call in respx_mock.calls]
    assert [(request.url.path, dict(request.url.params.multi_items())) for request in sent] == [
        (request.path, request.params) for request in values.REQUESTS
    ]
    assert [list(request.url.params.keys()) for request in sent] == [
        list(request.params) for request in values.REQUESTS
    ], "in the order the wrapper writes them"
    assert all(request.headers.get(KEY_HEADER) == PLACEHOLDER for request in sent)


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
    assert len({(request.path, tuple(request.params.items())) for request in values.REQUESTS}) == 4


SPELLED = {
    "get_tariffline": (GET_TARIFFLINE, GET_TARIFFLINE_NAMES),
    "get_da_tariffline": (GET_DA_TARIFFLINE, GET_DA_TARIFFLINE_NAMES),
}
"""Each fixture directory of the run, by its wrapper's path and ``UPSTREAM_NAMES``
(conventions §10)."""


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request takes its wrapper's path and ``UPSTREAM_NAMES``, and the key: both
    operations are the Comtrade product's, which takes one."""
    for request in values.REQUESTS:
        endpoint, names = SPELLED[request.wrapper]
        assert request.path.startswith(f"/{endpoint}/"), request.case
        assert set(request.params) <= set(names.values()), request.case
        assert request.keyed, request.case


def test_a_request_that_probes_http_500_goes_on_after_it_alone() -> None:
    """``Request.probes_500`` lets a run go on after an HTTP 500, the answer a value drew
    before, and after no other server error; a request that does not probe it stops there.
    The request of ``H6`` probes it, the last: ``data/v1/get`` answered that edition with HTTP
    500 for Switzerland's 2023.

    Each bodiless response, the 500 and the 503 handed to the run's check alone, is an input
    of the test, not an answer from UN Comtrade.
    """
    *plain_ones, probe = values.REQUESTS
    plain = plain_ones[0]
    assert probe.probes_500
    assert not any(request.probes_500 for request in plain_ones)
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
    """The whole run: 4 requests in their order, each once and with the key, and each answer
    kept as its fixture with its line in the manifest."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert sent.headers.get(KEY_HEADER) == PLACEHOLDER, request.case
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
        assert KEY_HEADER.lower() not in {name.lower() for name, _ in fixture.response.headers}
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 5)]
    assert rows[0][1:9] == [
        "#24",
        "get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc.json",
        "key",
        "200",
        "application/json; charset=utf-8",
        str(len(ANSWER.content)),
        "1",
        "1",
    ]
    assert rows[3][1:4] == [
        "#24",
        "get_tariffline/ch_coffee_imports_from_brazil_2023_cl_code_h6.json",
        "key",
    ]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 4 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 4 with the key, 0 without; 4 attempts at most"
    )
    assert lines[1].startswith(
        "1/4 #24 get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc: HTTP 200, "
        "count 1, 1 rows, "
    )
    assert lines[-1] == "sent 4 requests, 4 with the key"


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
        "get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc": refusal,
        "get_tariffline/ch_coffee_imports_from_brazil_2023_max_records_5": recorded(
            "get_world_share", "ch_1900_empty"
        ),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc.json"]
    assert (refused[4], refused[5], refused[7], refused[8]) == ("400", "-", "-", "-")
    empty = rows["get_tariffline/ch_coffee_imports_from_brazil_2023_max_records_5.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    fixture = load_fixture(kept(tmp_path, 1))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert (
        "1/4 #24 get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc: HTTP 400, "
        f"{len(refusal.content):,} bytes: Invalid parameter value (The field period is invalid)\n"
    ) in out
    assert (
        "4/4 #24 get_tariffline/ch_coffee_imports_from_brazil_2023_cl_code_h6: HTTP 200, count 1, "
    ) in out


def test_the_http_500_that_h6_probes_is_kept_and_the_run_ends_whole(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The edition ``H6`` is asked last, and its HTTP 500 is an answer the run probes: kept
    with its line, the run ending as a whole run does.

    NOT RECORDED at this query: the HTTP 500 is the recording of ``data/v1/get``'s count in
    ``H6``, served at the request of tariff lines (conventions §10, kind 3).
    """
    failed = recorded("get", "count_cl_code_h6")
    request = values.REQUESTS[-1]
    upstream.answers = {f"{request.wrapper}/{request.case}": failed}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[-1][4] == "500"
    assert load_fixture(kept(tmp_path, values.LIMIT)).response.status == 500
    assert capsys.readouterr().out.splitlines()[-1] == "sent 4 requests, 4 with the key"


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
    """An HTTP 403 "User not allowed" to the key says that the free key does not reach its
    operation: an answer the run records once and goes on after, the operation then staying
    in the README's Scope (https://github.com/xippios/sdk-comtrade/issues/24)."""
    request = values.REQUESTS[0]
    upstream.answers = {f"{request.wrapper}/{request.case}": not_allowed()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[0][4] == "403"
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith(f"1/4 #24 {request.wrapper}/{request.case}: HTTP 403, ")
    assert lines[1].endswith(" bytes: User not allowed")
    assert lines[-1] == "sent 4 requests, 4 with the key"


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
    a form upstream was not seen to send for it (conventions §10, kind 4)."""
    return httpx.Response(503, headers=ANSWER.headers, content=ANSWER.content)


STOPS: dict[str, tuple[Callable[[], Answer], str]] = {
    "429": (
        lambda: recorded("get", "count_rate_limited"),
        "HTTP 429, upstream's refusal of the pace",
    ),
    "401": (unauthorized, "HTTP 401, the key refused"),
    "403 quota": (quota_spent, "HTTP 403 naming the quota"),
    "500": (
        lambda: recorded("get", "count_cl_code_h6"),
        "HTTP 500, a server error that this request does not probe",
    ),
    "503": (server_error, "HTTP 503, a server error that this request does not probe"),
}
"""Each answer that ends a run, and the reason its last line gives. The 429, the 401 and the
500 are recordings of ``data/v1/get`` served at another request (conventions §10, kind 3)."""


@pytest.mark.parametrize("stop", list(STOPS))
def test_the_run_stops_after_an_answer_that_ends_it(
    stop: str, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer that ends the run is kept with its line, and no request follows it: the
    run returns 1, its last line naming the requests sent and the reason."""
    answer, reason = STOPS[stop]
    number = 3  # the datasets published in 2024
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get_da_tariffline/ch_published_2024.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, {number} with the key: Stop: {reason}"


def test_a_401_without_the_key_is_an_answer() -> None:
    """With the key, an HTTP 401 refuses the key and ends a run; without it, it is an answer,
    which says that the operation needs one.

    The recorded 401 of ``data/v1/get`` to an unknown key, handed to the run's check alone, is
    an input of the test, not an answer from UN Comtrade.
    """
    keyed = values.REQUESTS[0]
    keyless = dataclasses.replace(keyed, keyed=False)
    refused = recorded("get", "invalid_key")
    response = httpx.Response(refused.status, headers=refused.headers, content=refused.content)
    assert values.ends_the_run(keyed, response) == "HTTP 401, the key refused"
    assert values.ends_the_run(keyless, response) is None


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 4  # the last request
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 4 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(upstream: Upstream, tmp_path: Path) -> None:
    """A run that has sent ``LIMIT`` requests sends no further one."""
    run = values.Run(tmp_path)
    run.sent = values.LIMIT
    with pytest.raises(values.Stop, match=r"^the limit of 4 requests, 4 sent$"):
        run.send(values.REQUESTS[0])
    assert upstream.sent == []


def test_a_folder_that_holds_a_run_is_refused(upstream: Upstream, tmp_path: Path) -> None:
    """The run is not sent again into the folder of an earlier one."""
    (tmp_path / "manifest.tsv").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        values.main(["--keep", str(tmp_path)])
    assert upstream.sent == []


def test_a_run_with_a_keyed_request_needs_the_key(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that sends the key checks its variable by name before it starts, and this one
    sends it on every request: without the variable nothing is sent and no folder made."""
    monkeypatch.delenv(API_KEY_ENV)
    with pytest.raises(SystemExit, match=f"^{API_KEY_ENV} is not set; nothing was sent$"):
        values.main(["--keep", str(tmp_path / "run")])
    assert upstream.sent == []
    assert not (tmp_path / "run").exists()


# The pace, against a local server.

SLOW = 1.0
"""How long the local server takes to answer, in seconds: less than the client's 1.5 s between
starts, as the HTTP 500 that came back before an HTTP 429 did."""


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
    """A slow answer leaves the next request ``PACE``, 3 s, behind it, not the client's 1.5 s
    behind the start of the slow one: the HTTP 429 "Rate limit is exceeded. Try again in 1
    seconds." came back 0.26 s after the answer before it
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
