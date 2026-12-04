"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once: the requests that no recording under ``tests/fixtures/`` answers yet, now a month with
``A`` and a year with ``M`` on the operations behind the other tasks of
https://github.com/xippios/sdk-comtrade/issues/31. These tests send nothing upstream: the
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

from xippios.comtrade._client import API_KEY_ENV, BASE_URL, auth, config
from xippios.comtrade.api.get_bilateral_data import UPSTREAM_NAMES as BILATERAL_NAMES
from xippios.comtrade.api.get_da import UPSTREAM_NAMES as GET_DA_NAMES
from xippios.comtrade.api.get_metadata import UPSTREAM_NAMES as GET_METADATA_NAMES
from xippios.comtrade.api.get_trade_balance import UPSTREAM_NAMES as TRADE_BALANCE_NAMES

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


OPERATIONS = ("get_da", "get_metadata", "get_trade_balance", "get_bilateral_data")
"""The operations behind the tasks of #31 that ``data/v1/get`` and ``getWorldShare`` do not
answer for: ``get_data_availability``, ``get_metadata`` and the two Tools."""


def test_a_run_sends_at_most_8_requests_all_of_them_keyed() -> None:
    """Two keyed recordings on each of the four operations, each sent once by core's
    ``send_once``: 8 attempts at most, all with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 8
    assert values.KEYED == sum(request.keyed for request in requests) == 8
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 0
    assert {request.issue for request in requests} == {31}


def test_each_operation_is_asked_a_month_with_a_and_a_year_with_m() -> None:
    """Each operation behind the other tasks of #31 is asked once with ``A`` and the month
    ``202301`` and once with ``M`` and the year ``2023``, for Switzerland, in that order
    (https://github.com/xippios/sdk-comtrade/issues/31)."""
    asked = [
        (request.wrapper, request.path.split("/")[-2], request.params["period"])
        for request in values.REQUESTS
    ]
    assert asked == [
        (operation, freq_code, period)
        for operation in OPERATIONS
        for freq_code, period in (("A", "202301"), ("M", "2023"))
    ]
    assert all(request.params["reporterCode"] == "757" for request in values.REQUESTS)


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
    assert len({(request.path, tuple(request.params.items())) for request in values.REQUESTS}) == 8


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request takes its wrapper's ``UPSTREAM_NAMES`` and its path."""
    names = {
        "get_da": set(GET_DA_NAMES.values()),
        "get_metadata": set(GET_METADATA_NAMES.values()),
        "get_trade_balance": set(TRADE_BALANCE_NAMES.values()),
        "get_bilateral_data": set(BILATERAL_NAMES.values()),
    }
    prefixes = {
        "get_da": "/data/v1/getDa/",
        "get_metadata": "/data/v1/getMetadata/",
        "get_trade_balance": "/tools/v1/getTradeBalance/",
        "get_bilateral_data": "/tools/v1/getBilateralData/",
    }
    for request in values.REQUESTS:
        assert set(request.params) <= names[request.wrapper], request.case
        assert request.path.startswith(prefixes[request.wrapper]), request.case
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
    "get_da": recorded("get_da", "ch_2023"),
    "get_metadata": recorded("get_metadata", "ch_2023"),
    "get_trade_balance": recorded(
        "get_trade_balance", "ch_world_2023_include_desc_breakdown_mode_classic"
    ),
    "get_bilateral_data": recorded("get_bilateral_data", "ch_us_exports_2023"),
}
"""The answer each operation is served with: one of its own recordings of Switzerland's
2023."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with a recording of its
    operation for Switzerland's 2023; a test asserts only what was sent and what the run
    keeps of it, never what UN Comtrade answers to these queries (conventions §10, kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[httpx.Request] = []
        self.answers: dict[str, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by the case it is (conventions §10, kind 3)."""
        self.sent.append(request)
        case = case_of(request)
        chosen = self.answers.get(f"{case.wrapper}/{case.case}") or ANSWERS[case.wrapper]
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
    """The whole run: 8 requests in their order, each once and with the key, and each answer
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
    assert [row[0] for row in rows] == [str(number) for number in range(1, 9)]
    assert rows[0][1:5] == ["#31", "get_da/ch_freq_code_a_period_202301.json", "key", "200"]
    assert rows[7][1:5] == [
        "#31",
        "get_bilateral_data/ch_us_exports_freq_code_m_period_2023.json",
        "key",
        "200",
    ]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 8 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 8 with the key, 0 without; 8 attempts at most"
    )
    assert lines[1].startswith("1/8 #31 get_da/ch_freq_code_a_period_202301: HTTP 200, ")
    assert lines[-1] == "sent 8 requests, 8 with the key"


def test_an_empty_answer_and_a_refusal_are_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer without rows, a refusal of a value and the spec's 403 "User not allowed" are
    answers the run records: each is kept, and every request after it is sent.

    NOT RECORDED: the 403 "User not allowed" that the Tools spec documents for a free key that
    is not on its allow-list, composed in the shape of the recorded 401, ``statusCode`` and
    ``message`` (conventions §10, kind 2). The HTTP 400 of ``getDa`` and the empty answer of
    ``getTradeBalance`` are recordings of those operations, served at other queries (kind 3).
    """
    refusal = recorded("get_da", "services_ebsdmx")
    upstream.answers = {
        "get_da/ch_freq_code_m_period_2023": refusal,
        "get_trade_balance/ch_world_freq_code_a_period_202301": recorded(
            "get_trade_balance", "ch_world_1900_empty"
        ),
        "get_bilateral_data/ch_us_exports_freq_code_m_period_2023": httpx.Response(
            403, json={"statusCode": 403, "message": "User not allowed"}
        ),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get_da/ch_freq_code_m_period_2023.json"]
    assert (refused[4], refused[7], refused[8]) == ("400", "-", "-")
    empty = rows["get_trade_balance/ch_world_freq_code_a_period_202301.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    assert rows["get_bilateral_data/ch_us_exports_freq_code_m_period_2023.json"][4] == "403"
    fixture = load_fixture(kept(tmp_path, 2))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert "8/8 #31 get_bilateral_data/ch_us_exports_freq_code_m_period_2023: HTTP 403, " in out
    assert ": User not allowed\n" in out
    assert (
        f"2/8 #31 get_da/ch_freq_code_m_period_2023: HTTP 400, {len(refusal.content):,} bytes: "
        "Invalid parameter value (The field clCode is invalid)\n"
    ) in out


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
    """NOT RECORDED: the recorded availability of Switzerland's 2023 served at HTTP 503, a
    form upstream was not seen to send for it (conventions §10, kind 4)."""
    answer = ANSWERS["get_da"]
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
    number = 5  # getTradeBalance with A and a month
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get_trade_balance/ch_world_freq_code_a_period_202301.json"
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
    number = 8  # the last request
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 8 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(upstream: Upstream, tmp_path: Path) -> None:
    """A run that has sent ``LIMIT`` requests sends no further one."""
    run = values.Run(tmp_path)
    run.sent = values.LIMIT
    with pytest.raises(values.Stop, match=r"^the limit of 8 requests, 8 sent$"):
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
