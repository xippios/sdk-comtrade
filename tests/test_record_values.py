"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once (https://github.com/xippios/sdk-comtrade/issues/28, #29, #30, #31 and #75): the requests
that no recording under ``tests/fixtures/`` answers yet. These tests send nothing upstream: the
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
from xippios.comtrade.api.get import UPSTREAM_NAMES as GET_NAMES
from xippios.comtrade.api.get_bilateral_data import UPSTREAM_NAMES as BILATERAL_NAMES
from xippios.comtrade.api.get_da import UPSTREAM_NAMES as GET_DA_NAMES
from xippios.comtrade.api.get_trade_balance import UPSTREAM_NAMES as TRADE_BALANCE_NAMES
from xippios.comtrade.api.get_world_share import UPSTREAM_NAMES as WORLD_SHARE_NAMES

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


def test_a_run_sends_at_most_28_requests_24_of_them_keyed() -> None:
    """24 keyed recordings and 4 keyless ones, each sent once by core's ``send_once``: 28
    attempts at most, 24 of them with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 28
    assert values.KEYED == sum(request.keyed for request in requests) == 24
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 4
    by_issue: dict[tuple[int, bool], int] = {}
    for request in requests:
        key = (request.issue, request.keyed)
        by_issue[key] = by_issue.get(key, 0) + 1
    assert by_issue == {
        (29, True): 20,
        (30, True): 4,
        (31, False): 2,
        (28, False): 1,
        (75, False): 1,
    }


def test_the_keyed_recordings_go_first_then_the_keyless_ones() -> None:
    """#29's checks first, then #30's keyed recordings, then the keyless ones of #31, #28 and
    #75, the answer of every reporter and every period last."""
    order: list[tuple[int, bool]] = []
    for request in values.REQUESTS:
        if not order or order[-1] != (request.issue, request.keyed):
            order.append((request.issue, request.keyed))
    assert order == [(29, True), (30, True), (31, False), (28, False), (75, False)]
    assert values.REQUESTS[-1].case == "every_reporter_every_period"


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
    committed, the run's own, and none repeats the request of another recording, the answers
    of the runs that stopped at ``H0`` among them, but ``recent``, tried again on purpose, and
    ``H1``, whose request drew HTTP 429: so a fixture the run keeps is copied to
    ``tests/fixtures/`` without replacing one."""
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
    assert repeated == {"ch_recent_tried_again"}
    assert len({(request.path, tuple(request.params.items())) for request in values.REQUESTS}) == 28


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request takes its wrapper's ``UPSTREAM_NAMES`` and the ``countOnly`` of
    ``get_count_only``."""
    names = {
        "get": {*GET_NAMES.values(), "countOnly"},
        "get_trade_balance": set(TRADE_BALANCE_NAMES.values()),
        "get_bilateral_data": set(BILATERAL_NAMES.values()),
        "get_da": set(GET_DA_NAMES.values()),
        "get_world_share": set(WORLD_SHARE_NAMES.values()),
    }
    prefixes = {
        "get": "/data/v1/get/",
        "get_trade_balance": "/tools/v1/getTradeBalance/",
        "get_bilateral_data": "/tools/v1/getBilateralData/",
        "get_da": "/data/v1/getDa/",
        "get_world_share": "/public/v1/getWorldShare/",
    }
    for request in values.REQUESTS:
        assert set(request.params) <= names[request.wrapper], request.case
        assert request.path.startswith(prefixes[request.wrapper]), request.case
        assert request.keyed == (request.wrapper != "get_world_share"), request.case


def test_each_count_of_29_names_its_reporters_and_one_year() -> None:
    """No count of #29 asks for every reporter: each classification is counted for one
    reporter in a year it reported in that edition or revision, and the values that no
    recording ties to a reporter for four reporters, so that the breadth that answered
    ``H0`` with HTTP 500 is not asked again."""
    counts = [r for r in values.REQUESTS if r.issue == 29 and r.wrapper == "get"]
    assert len(counts) == 13
    for request in counts:
        reporters = request.params["reporterCode"].split(",")
        assert len(reporters) in (1, 4), request.case
        assert len(request.params["period"]) == 4, request.case
        assert request.params["countOnly"] == "true", request.case
    one = {r.path.rsplit("/", 1)[1] for r in counts if "," not in r.params["reporterCode"]}
    assert one == {"H1", "H2", "H3", "H4", "H5", "S1", "S2", "S3"}


def test_a_probe_goes_on_after_http_500_alone() -> None:
    """The counts of #29, ``recent`` and the answer of every reporter and every period probe
    an HTTP 500, which answered ``H6``, ``H0`` and ``recent`` before
    (https://github.com/xippios/sdk-comtrade/issues/28, #29 and #75); no other request does."""
    probing = {request.case for request in values.REQUESTS if request.probes_500}
    counts = {r.case for r in values.REQUESTS if r.issue == 29 and r.wrapper == "get"}
    assert probing == {*counts, "ch_recent_tried_again", "every_reporter_every_period"}


# The run, answered from memory.


def recorded(wrapper: str, case: str) -> FixtureResponse:
    """One recorded answer of this package."""
    return load_fixture(fixture_path(FIXTURES, wrapper, case)).response


COUNTED = recorded("get", "count_ch_exports_2023")
"""Switzerland's 2023 exports counted: HTTP 200, ``count`` 32."""
ANSWERS = {
    "get": recorded("get", "ch_exports_2023_breakdown_mode_classic"),
    "get_trade_balance": recorded(
        "get_trade_balance", "ch_world_2023_include_desc_breakdown_mode_classic"
    ),
    "get_bilateral_data": recorded("get_bilateral_data", "ch_us_exports_2023"),
    "get_da": recorded("get_da", "ch_2023"),
    "get_world_share": recorded("get_world_share", "ch_2023"),
}
"""The answer each operation is served with: one row of its own recordings."""
SERVER_ERRORS = {
    "count_cl_code_h1_ch_2000": recorded("get", "count_cl_code_h0_ch_1995"),
    "ch_recent_tried_again": recorded("get_world_share", "ch_recent"),
}
"""The HTTP 500 that ``H0`` for one reporter and ``recent`` were answered with, served at the
count of ``H1`` and at the new try of ``recent``."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with a recording of its
    operation, ``count_ch_exports_2023`` for a count and the HTTP 500 of ``H0`` and ``recent``
    at the count of ``H1`` and the new try of ``recent``; a test asserts only what was sent and
    what the run keeps of it, never what UN Comtrade answers to these queries (conventions §10,
    kind 3).
    """

    def __init__(self, router: respx.MockRouter) -> None:
        self.sent: list[httpx.Request] = []
        self.answers: dict[str, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by the case it is (conventions §10, kind 3)."""
        self.sent.append(request)
        case = case_of(request)
        chosen = self.answers.get(case.case) or SERVER_ERRORS.get(case.case)
        if chosen is None:
            chosen = COUNTED if "countOnly" in case.params else ANSWERS[case.wrapper]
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
    """The whole run: 28 requests in their order, each once, the key with the 24 keyed ones
    and none with the 4 of the public operation, and each answer kept as its fixture with its
    line in the manifest. An HTTP 500 of a count and of ``recent`` is kept, and the run goes on
    after it."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert (KEY_HEADER in sent.headers) == request.keyed, request.case
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
        assert KEY_HEADER.lower() not in json.dumps(fixture.model_dump(mode="json")).lower()
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 29)]
    assert rows[0][1:5] == ["#29", "get/count_cl_code_h1_ch_2000.json", "key", "500"]
    assert rows[0][7:9] == ["-", "-"]
    assert rows[26][1:5] == [
        "#28",
        "get_world_share/ch_recent_tried_again.json",
        "no key",
        "500",
    ]
    assert rows[26][7:9] == ["-1", "0"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 28 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 24 with the key, 4 without; 28 attempts at most"
    )
    assert lines[1] == (
        "1/28 #29 get/count_cl_code_h1_ch_2000: HTTP 500, "
        f"{len(SERVER_ERRORS['count_cl_code_h1_ch_2000'].content):,} bytes: "
        "Something went wrong. Please try again."
    )
    assert lines[2] == (
        f"2/28 #29 get/count_cl_code_h2_iq_2023: HTTP 200, count 32, {len(COUNTED.content):,} bytes"
    )
    assert lines[-1] == "sent 28 requests, 24 with the key"


def test_an_empty_answer_and_a_refusal_are_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer without rows, a refusal of a value and the spec's 403 "User not allowed" are
    answers the run records: each is kept, and every request after it is sent.

    NOT RECORDED: the 403 "User not allowed" that the Tools spec documents for a free key that
    is not on its allow-list, composed in the shape of the recorded 401, ``statusCode`` and
    ``message`` (conventions §10, kind 2). The count of 0 and the HTTP 400 are recordings of
    ``data/v1/get``, served at other queries of it (kind 3).
    """
    upstream.answers = {
        "ch_us_exports_2023_cl_code_be4": httpx.Response(
            403, json={"statusCode": 403, "message": "User not allowed"}
        ),
        "count_cl_code_s1_ch_1970": recorded("get", "count_cl_code_be5"),
        "count_cl_code_h2_iq_2023": recorded("get", "count_zero_ch_1900"),
        "ch_world_2023": recorded("get_trade_balance", "ch_world_1900_empty"),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["get/count_cl_code_s1_ch_1970.json"]
    assert (refused[4], refused[7], refused[8]) == ("400", "-", "-")
    zero = rows["get/count_cl_code_h2_iq_2023.json"]
    assert (zero[4], zero[7]) == ("200", "0")
    empty = rows["get_trade_balance/ch_world_2023.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    assert rows["get_bilateral_data/ch_us_exports_2023_cl_code_be4.json"][4] == "403"
    fixture = load_fixture(kept(tmp_path, 6))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert "17/28 #29 get_bilateral_data/ch_us_exports_2023_cl_code_be4: HTTP 403, " in out
    assert ": User not allowed\n" in out
    assert (
        "6/28 #29 get/count_cl_code_s1_ch_1970: HTTP 400, "
        f"{len(recorded('get', 'count_cl_code_be5').content):,} bytes: Invalid parameter value "
        "(The field clCode is invalid)\n"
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
    """NOT RECORDED: the recorded count of Switzerland's 2023 exports served at HTTP 503, a
    form upstream was not seen to send for it (conventions §10, kind 4)."""
    return httpx.Response(503, headers=COUNTED.headers, content=COUNTED.content)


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
    number = 15  # getTradeBalance with BE5, which probes no server error
    upstream.answers = {values.REQUESTS[number - 1].case: answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "get_trade_balance/ch_world_2023_cl_code_be5.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, {number} with the key: Stop: {reason}"


def test_a_probe_of_http_500_stops_at_another_server_error(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that probes HTTP 500 goes on after that answer alone: an HTTP 503 ends the
    run there too."""
    upstream.answers = {"count_cl_code_h1_ch_2000": server_error()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == 1
    assert kept(tmp_path, 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == (
        "stopped after 1 requests, 1 with the key: Stop: HTTP 503, a server error that this "
        "request does not probe"
    )


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 25  # the first request without the key
    upstream.answers = {values.REQUESTS[number - 1].case: httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 24 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(upstream: Upstream, tmp_path: Path) -> None:
    """A run that has sent ``LIMIT`` requests sends no further one."""
    run = values.Run(tmp_path)
    run.sent = values.LIMIT
    with pytest.raises(values.Stop, match=r"^the limit of 28 requests, 28 sent$"):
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
