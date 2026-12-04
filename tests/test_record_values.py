"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once: the requests that no recording under ``tests/fixtures/`` answers yet, now those that
``get_data`` sends over 14 years, the counts and the data of its two calls
(https://github.com/xippios/sdk-comtrade/issues/36). These tests send nothing upstream: the
run is answered from memory by recordings of this package, served at the requests each test
chooses.
"""

import dataclasses
import importlib.util
import json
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
from xippios.core import AsyncClient
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.comtrade import tasks
from xippios.comtrade._client import API_KEY_ENV, BASE_URL, auth, config
from xippios.comtrade.api.get import UPSTREAM_NAMES as GET_NAMES

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "record_values.py"
FIXTURES = ROOT / "tests" / "fixtures"
KEY_HEADER = "Ocp-Apim-Subscription-Key"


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


def test_a_run_sends_at_most_4_requests_all_of_them_keyed() -> None:
    """The counts and the data of the two calls of 14 years, each sent once by core's
    ``send_once``: 4 attempts at most, all with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 4
    assert values.KEYED == sum(request.keyed for request in requests) == 4
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 0
    assert {request.issue for request in requests} == {36}


YEARS = ",".join(str(year) for year in range(2010, 2022))
"""The first call's 12 years, as ``period`` sends them."""


def test_the_run_asks_the_counts_then_the_data_of_the_two_calls_of_14_years() -> None:
    """``get_data`` over 2010 to 2023 sends 12 years, then 2: both counts first, then the data
    of each, for Switzerland's exports to the World, the total row alone
    (https://github.com/xippios/sdk-comtrade/issues/36)."""
    asked = [
        (request.params.get("countOnly"), request.params["period"]) for request in values.REQUESTS
    ]
    assert asked == [("true", YEARS), ("true", "2022,2023"), (None, YEARS), (None, "2022,2023")]
    assert tuple(str(year) for year in range(2010, 2024)) == values.SERIES_YEARS
    for request in values.REQUESTS:
        assert request.path == "/data/v1/get/C/A/HS", request.case
        assert {name: request.params[name] for name in ("reporterCode", "partnerCode")} == {
            "reporterCode": "757",
            "partnerCode": "0",
        }
        assert (request.params["cmdCode"], request.params["flowCode"]) == ("TOTAL", "X")
        assert request.params["breakdownMode"] == "classic"


def test_the_run_sends_what_get_data_sends_over_14_years(respx_mock: respx.MockRouter) -> None:
    """The run's four requests are those of ``get_data`` over the 14 years, in its order, each
    path and query as the task sends it: so the recordings answer the task's replay.

    NOT RECORDED at these queries: each count is answered with the recorded count of
    Switzerland's 2023 total row, 1, and each data request with its rows, 1 row; the test
    asserts only what was sent (conventions §10, kind 3).
    """
    count = recorded("get", "count_breakdown_mode_classic")
    rows = recorded("get", "ch_exports_2023_breakdown_mode_classic")

    def answer(request: httpx.Request) -> httpx.Response:
        chosen = count if "countOnly" in request.url.params else rows
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)

    respx_mock.get(url__startswith=BASE_URL).mock(side_effect=answer)
    tasks.get_data("C", "A", "HS", **values.CH_WORLD_EXPORTS, period=list(values.SERIES_YEARS))
    sent = [(call.request.url.path, call.request.url.params) for call in respx_mock.calls]
    assert [(path, dict(query.multi_items())) for path, query in sent] == [
        (request.path, request.params) for request in values.REQUESTS
    ]
    assert [list(query.keys()) for _, query in sent] == [
        list(request.params) for request in values.REQUESTS
    ], "in the order the wrapper writes them"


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


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request takes its wrapper's ``UPSTREAM_NAMES`` and its path, and a count
    ``countOnly`` beside them, as ``get_count_only`` sends it."""
    for request in values.REQUESTS:
        assert request.wrapper == "get", request.case
        assert set(request.params) <= {*GET_NAMES.values(), "countOnly"}, request.case
        assert request.path.startswith("/data/v1/get/"), request.case
        assert request.keyed, request.case


def test_a_request_that_probes_http_500_goes_on_after_it_alone() -> None:
    """``Request.probes_500`` lets a run go on after an HTTP 500, the answer a retried value
    drew before, and after no other server error; a request that does not probe it stops
    there. No request of this run probes it.

    NOT RECORDED: the bodiless 500 and 503 are inputs of the test (conventions §10, kind 5).
    """
    plain = values.REQUESTS[0]
    probe = dataclasses.replace(plain, probes_500=True)
    assert not any(request.probes_500 for request in values.REQUESTS)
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


ANSWERS = {
    "count": recorded("get", "count_breakdown_mode_classic"),
    "data": recorded("get", "ch_exports_2023_breakdown_mode_classic"),
}
"""The answer each request is served with, by whether it counts: a recording of
Switzerland's 2023 total row, its count or its row."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with a recording of its
    operation for Switzerland's 2023 total row, its count or its row; a test asserts only what
    was sent and what the run keeps of it, never what UN Comtrade answers to these queries
    (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[httpx.Request] = []
        self.answers: dict[str, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by the case it is (conventions §10, kind 3)."""
        self.sent.append(request)
        case = case_of(request)
        counts = "countOnly" in case.params
        chosen = (
            self.answers.get(f"{case.wrapper}/{case.case}")
            or ANSWERS["count" if counts else "data"]
        )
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
        assert KEY_HEADER in sent.headers, request.case
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
        assert KEY_HEADER.lower() not in json.dumps(fixture.model_dump(mode="json")).lower()
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 5)]
    assert rows[0][1:9] == [
        "#36",
        "get/count_ch_exports_2010_to_2021_classic.json",
        "key",
        "200",
        "application/json; charset=utf-8",
        str(len(ANSWERS["count"].content)),
        "1",
        "-",
    ]
    assert rows[3][1:9] == [
        "#36",
        "get/ch_exports_2022_to_2023_classic.json",
        "key",
        "200",
        "application/json; charset=utf-8",
        str(len(ANSWERS["data"].content)),
        "1",
        "1",
    ]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 4 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 4 with the key, 0 without; 4 attempts at most"
    )
    assert lines[1].startswith("1/4 #36 get/count_ch_exports_2010_to_2021_classic: HTTP 200, ")
    assert lines[-1] == "sent 4 requests, 4 with the key"


def test_an_empty_answer_and_a_refusal_are_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A count of 0 and a refusal of a value are answers the run records: each is kept, and
    every request after it is sent.

    NOT RECORDED at these queries: the count of 0 of Switzerland's 1900 and the HTTP 400 of a
    thirteenth period, recordings of ``data/v1/get`` served at other queries (conventions §10,
    kind 3).
    """
    refusal = recorded("get", "count_13_periods")
    upstream.answers = {
        "get/count_ch_exports_2010_to_2021_classic": refusal,
        "get/count_ch_exports_2022_to_2023_classic": recorded("get", "count_zero_ch_1900"),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get/count_ch_exports_2010_to_2021_classic.json"]
    assert (refused[4], refused[7], refused[8]) == ("400", "-", "-")
    empty = rows["get/count_ch_exports_2022_to_2023_classic.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "-")
    fixture = load_fixture(kept(tmp_path, 1))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Maximum number of periods is 12"
    out = capsys.readouterr().out
    assert (
        f"1/4 #36 get/count_ch_exports_2010_to_2021_classic: HTTP 400, "
        f"{len(refusal.content):,} bytes: Maximum number of periods is 12\n"
    ) in out
    assert "4/4 #36 get/ch_exports_2022_to_2023_classic: HTTP 200, count 1, 1 rows, " in out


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
    """NOT RECORDED: the recorded count of Switzerland's 2023 total row served at HTTP 503, a
    form upstream was not seen to send for it (conventions §10, kind 4)."""
    answer = ANSWERS["count"]
    return httpx.Response(503, headers=answer.headers, content=answer.content)


STOPS: dict[str, tuple[Callable[[], Answer], str]] = {
    "429": (
        lambda: recorded("get", "count_rate_limited"),
        "HTTP 429, upstream's refusal of the pace",
    ),
    "401": (lambda: recorded("get", "invalid_key"), "HTTP 401, the key refused"),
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
    number = 3  # the data of the first call
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get/ch_exports_2010_to_2021_classic.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, {number} with the key: Stop: {reason}"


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


def test_without_the_key_nothing_is_sent(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run checks the key's variable by name before it starts."""
    monkeypatch.delenv(API_KEY_ENV)
    with pytest.raises(SystemExit, match=f"^{API_KEY_ENV} is not set; nothing was sent$"):
        values.main(["--keep", str(tmp_path / "run")])
    assert upstream.sent == []
    assert not (tmp_path / "run").exists()


# The pace, against a local server.

SLOW = 1.0
"""How long the local server takes to answer, in seconds: less than the client's 1.5 s between
starts, as the HTTP 500 that came back before the run's HTTP 429 did."""


class SlowUpstream(BaseHTTPRequestHandler):
    """A server on this machine that answers each request after ``SLOW`` seconds, keeping when
    each arrived and when its answer went out.

    NOT RECORDED: its answer, ``{"count": 0, "data": []}``, has no upstream shape and is an
    input of the test, not an answer from UN Comtrade (conventions §10, kind 5).
    """

    arrived: ClassVar[list[float]] = []
    answered: ClassVar[list[float]] = []

    def do_GET(self) -> None:
        self.arrived.append(time.monotonic())
        time.sleep(SLOW)
        body = b'{"count": 0, "data": []}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.answered.append(time.monotonic())

    def log_message(self, format: str, *args: Any) -> None:
        """Print nothing."""


@pytest.mark.network
@pytest.mark.rate_limited
def test_the_run_waits_its_pace_after_each_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow answer leaves the next request ``PACE`` behind it, not the client's 1.5 s behind
    the start of the slow one: the HTTP 429 "Rate limit is exceeded. Try again in 1 seconds."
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
    assert SlowUpstream.arrived[1] - SlowUpstream.answered[0] >= 1.5
