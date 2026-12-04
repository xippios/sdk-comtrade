"""``scripts/record_values.py`` offline: its limit, its requests, what it keeps and its stops.

The script records what UN Comtrade answers to the values the package accepts, each request
once: the requests that no recording under ``tests/fixtures/`` answers yet, now the five
keyless operations of the Public product that no task wraps, ``preview`` and
``previewTariffline`` (https://github.com/xippios/sdk-comtrade/issues/23) and the twins of
``getMetadata``, ``getDA`` and ``getDATariffline``
(https://github.com/xippios/sdk-comtrade/issues/25), and the unfiltered ``getMetadata`` for
its size. These tests send nothing upstream: the run is answered from memory by recordings
of this package, served at the requests each test chooses.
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
from xippios.comtrade.api import public
from xippios.comtrade.api.preview import ENDPOINT as PREVIEW
from xippios.comtrade.api.preview import UPSTREAM_NAMES as PREVIEW_NAMES
from xippios.comtrade.api.preview_tariffline import ENDPOINT as PREVIEW_TARIFFLINE
from xippios.comtrade.api.preview_tariffline import UPSTREAM_NAMES as PREVIEW_TARIFFLINE_NAMES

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


def test_a_run_sends_at_most_6_requests_none_of_them_keyed() -> None:
    """Five recordings and the unfiltered ``getMetadata`` once for its size, each sent once by
    core's ``send_once``: 6 attempts at most, none with the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 6
    assert values.KEYED == sum(request.keyed for request in requests) == 0
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 6
    assert [request.issue for request in requests] == [23, 23, 25, 25, 25, 25]


CH_2023 = {"reporterCode": "757", "period": "2023"}
"""Switzerland's 2023, the query of the recorded keyed answers of ``getMetadata``, ``getDa``
and ``getDaTariffline``."""


def test_the_run_asks_each_keyless_operation_once_then_the_unfiltered_metadata() -> None:
    """Each operation is asked for a query that a keyed recording answers, so that the two can
    be compared: Switzerland's 2023 exports to the World, all goods, on ``preview``; its 2023
    imports of ``090111`` from Brazil on ``previewTariffline``; its 2023 datasets on the
    three twins. Then ``getMetadata`` without a filter, the last, for its size."""
    asked = [(request.path, request.params) for request in values.REQUESTS]
    assert asked == [
        (
            "/public/v1/preview/C/A/HS",
            {**CH_2023, "partnerCode": "0", "cmdCode": "TOTAL", "flowCode": "X"},
        ),
        (
            "/public/v1/previewTariffline/C/A/HS",
            {**CH_2023, "partnerCode": "76", "cmdCode": "090111", "flowCode": "M"},
        ),
        ("/public/v1/getMetadata/C/A/HS", CH_2023),
        ("/public/v1/getDA/C/A/HS", CH_2023),
        ("/public/v1/getDATariffline/C/A/HS", CH_2023),
        ("/public/v1/getMetadata/C/A/HS", {}),
    ]
    assert [(request.wrapper, request.case) for request in values.REQUESTS] == [
        ("preview", "ch_exports_2023"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2023"),
        ("public_get_metadata", "ch_2023"),
        ("public_get_da", "ch_2023"),
        ("public_get_da_tariffline", "ch_2023"),
        ("public_get_metadata", "every_reporter_every_period"),
    ]


WRAPPERS: list[Callable[[], Awaitable[object]]] = [
    lambda: api.preview(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="0",
        cmd_code="TOTAL", flow_code="X",
    ),
    lambda: api.preview_tariffline(
        "C", "A", "HS", reporter_code="757", period="2023", partner_code="76",
        cmd_code="090111", flow_code="M",
    ),
    lambda: api.public.get_metadata("C", "A", "HS", reporter_code="757", period="2023"),
    lambda: api.public.get_da("C", "A", "HS", reporter_code="757", period="2023"),
    lambda: api.public.get_da_tariffline("C", "A", "HS", reporter_code="757", period="2023"),
    lambda: api.public.get_metadata("C", "A", "HS"),
]  # fmt: skip
"""The call of a wrapper that sends each request of ``REQUESTS``, in its order."""


@pytest.mark.anyio
async def test_the_run_sends_what_the_wrappers_send(respx_mock: respx.MockRouter) -> None:
    """Each request is the one its wrapper sends, path and query in the wrapper's order and
    without the key: so the recordings answer the replays of the tasks over the wrappers.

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
    assert not any(KEY_HEADER in request.headers for request in sent)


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
    assert len({(request.path, tuple(request.params.items())) for request in values.REQUESTS}) == 6


SPELLED = {
    "preview": (PREVIEW, PREVIEW_NAMES),
    "preview_tariffline": (PREVIEW_TARIFFLINE, PREVIEW_TARIFFLINE_NAMES),
    "public_get_metadata": (public.GET_METADATA, public.UPSTREAM_NAMES),
    "public_get_da": (public.GET_DA, public.UPSTREAM_NAMES),
    "public_get_da_tariffline": (public.GET_DA_TARIFFLINE, public.UPSTREAM_NAMES),
}
"""Each fixture directory of the run, by its wrapper's path and ``UPSTREAM_NAMES``; the twins
of ``public.py`` take ``public_`` before the wrapper's name, since ``get_metadata`` and
``get_da`` name a wrapper of ``data/v1`` too (conventions §10)."""


def test_each_query_is_spelled_as_its_wrapper_spells_it() -> None:
    """A request takes its wrapper's path and ``UPSTREAM_NAMES``, and no key: the Public
    product's operations take none."""
    for request in values.REQUESTS:
        endpoint, names = SPELLED[request.wrapper]
        assert request.path.startswith(f"/{endpoint}/"), request.case
        assert set(request.params) <= set(names.values()), request.case
        assert not request.keyed, request.case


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
    upstream: Upstream,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole run: 6 requests in their order, each once and without the key, which it
    neither needs nor sends, and each answer kept as its fixture with its line in the
    manifest."""
    monkeypatch.delenv(API_KEY_ENV)
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert KEY_HEADER not in sent.headers, request.case
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 7)]
    assert rows[0][1:9] == [
        "#23",
        "preview/ch_exports_2023.json",
        "no key",
        "200",
        "application/json; charset=utf-8",
        str(len(ANSWER.content)),
        "1",
        "1",
    ]
    assert rows[5][1:4] == [
        "#25",
        "public_get_metadata/every_reporter_every_period.json",
        "no key",
    ]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 6 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 0 with the key, 6 without; 6 attempts at most"
    )
    assert lines[1].startswith("1/6 #23 preview/ch_exports_2023: HTTP 200, count 1, 1 rows, ")
    assert lines[-1] == "sent 6 requests, 0 with the key"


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
        "preview/ch_exports_2023": refusal,
        "preview_tariffline/ch_coffee_imports_from_brazil_2023": recorded(
            "get_world_share", "ch_1900_empty"
        ),
    }
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = {row[2]: row for row in manifest(tmp_path)}
    refused = rows["preview/ch_exports_2023.json"]
    assert (refused[4], refused[5], refused[7], refused[8]) == ("400", "-", "-", "-")
    empty = rows["preview_tariffline/ch_coffee_imports_from_brazil_2023.json"]
    assert (empty[4], empty[7], empty[8]) == ("200", "0", "0")
    fixture = load_fixture(kept(tmp_path, 1))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert (
        f"1/6 #23 preview/ch_exports_2023: HTTP 400, {len(refusal.content):,} bytes: "
        "Invalid parameter value (The field period is invalid)\n"
    ) in out
    assert "6/6 #25 public_get_metadata/every_reporter_every_period: HTTP 200, count 1, " in out


def unauthorized() -> FixtureResponse:
    """The recorded HTTP 401 of ``data/v1/get`` to an unknown key, served at a keyless
    request (conventions §10, kind 3)."""
    return recorded("get", "invalid_key")


def not_allowed() -> httpx.Response:
    """NOT RECORDED: the 403 "User not allowed" that the spec documents for an account that an
    operation does not admit, composed in the shape of the recorded 401, ``statusCode`` and
    ``message`` (conventions §10, kind 2)."""
    return httpx.Response(403, json={"statusCode": 403, "message": "User not allowed"})


@pytest.mark.parametrize("answer", [unauthorized, not_allowed], ids=["401", "403"])
def test_a_keyless_request_refused_for_want_of_a_key_is_kept_and_the_run_goes_on(
    answer: Callable[[], FixtureResponse | httpx.Response],
    upstream: Upstream,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An HTTP 401 or 403 to a request sent without the key says that its operation needs
    one, the answer the run probes: kept, and the run goes on; the operation stays unwrapped
    (https://github.com/xippios/sdk-comtrade/issues/25)."""
    request = values.REQUESTS[4]  # getDATariffline
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    status = manifest(tmp_path)[4][4]
    assert status in {"401", "403"}
    assert capsys.readouterr().out.splitlines()[-1] == "sent 6 requests, 0 with the key"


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
    "403 quota": (quota_spent, "HTTP 403 naming the quota"),
    "500": (
        lambda: recorded("get", "count_cl_code_h6"),
        "HTTP 500, a server error that this request does not probe",
    ),
    "503": (server_error, "HTTP 503, a server error that this request does not probe"),
}
"""Each answer that ends a run, and the reason its last line gives. The 429 and the 500 are
recordings of ``data/v1/get`` served at another request (conventions §10, kind 3)."""


@pytest.mark.parametrize("stop", list(STOPS))
def test_the_run_stops_after_an_answer_that_ends_it(
    stop: str, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer that ends the run is kept with its line, and no request follows it: the
    run returns 1, its last line naming the requests sent and the reason."""
    answer, reason = STOPS[stop]
    number = 3  # the twin of getMetadata
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "public_get_metadata/ch_2023.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after {number} requests, 0 with the key: Stop: {reason}"


def test_a_401_to_a_keyed_request_still_ends_the_run() -> None:
    """With the key, an HTTP 401 refuses the key and ends a run; without it, it is an answer.

    NOT RECORDED: the 401 is the recorded answer of ``data/v1/get`` to an unknown key, handed
    to the run's check alone (conventions §10, kind 3).
    """
    keyless = values.REQUESTS[0]
    keyed = dataclasses.replace(keyless, keyed=True)
    refused = unauthorized()
    response = httpx.Response(refused.status, headers=refused.headers, content=refused.content)
    assert values.ends_the_run(keyed, response) == "HTTP 401, the key refused"
    assert values.ends_the_run(keyless, response) is None


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 6  # the last request
    request = values.REQUESTS[number - 1]
    upstream.answers = {f"{request.wrapper}/{request.case}": httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 0 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(upstream: Upstream, tmp_path: Path) -> None:
    """A run that has sent ``LIMIT`` requests sends no further one."""
    run = values.Run(tmp_path)
    run.sent = values.LIMIT
    with pytest.raises(values.Stop, match=r"^the limit of 6 requests, 6 sent$"):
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
    """A run that sends the key checks its variable by name before it starts; this one sends
    none, so it starts without it (``test_a_run_sends_each_request_once_and_keeps_each_answer``).
    """
    monkeypatch.delenv(API_KEY_ENV)
    monkeypatch.setattr(values, "KEYED", 1)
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
