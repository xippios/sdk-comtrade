"""``scripts/record_values.py`` offline: its requests, its waits, what it keeps and its stops.

The script records what UN Comtrade answers where no recording shows it, each request once: now
ten, none with the key, the two previews ``public/v1/preview`` and ``public/v1/previewTariffline``
one straight after the other in five pairs
(https://github.com/xippios/sdk-comtrade/issues/138). These tests send nothing upstream: the run
is answered from memory by recordings of this package, served at the requests each test chooses.
Its time is a ``Clock`` shaped by hand here, which the run's own waits, the client's gap and each
answer move on, so no such test sleeps. The two tests of the last section wait in earnest, against
a server on this machine.
"""

import dataclasses
import importlib.util
import json
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar

import httpx
import pytest
import respx
from xippios.core import AsyncClient
from xippios.core.testing import FixtureResponse, fixture_path, load_fixture

from xippios.comtrade import _client, api
from xippios.comtrade._client import API_KEY_ENV, BASE_URL, RATE_LIMIT, auth, config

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

GAP = 60 / RATE_LIMIT.per_minute
"""The client's own gap after an answer, which ``tests/test_client.py`` holds at 1.5 s."""

HOLD = 3.0
"""The client's own gap between two previews, which ``tests/test_client.py`` holds at 3 s: that of
each request of this run at ``"gap"``."""


class Clock:
    """The seconds of a test, in place of the script's ``time`` and of the client's clock, which
    is ``time.monotonic``.

    Attributes:
        now: The time, which each wait and each answer moves on.
        slept: The seconds that the run itself has slept, naps and all.
        held: Each wait of the client's ``answer_gap``.
        rate: The seconds of ``now``, the script's raw clock, in one second of
            ``time.monotonic``, by which the client's gap and every sleep count: more than 1
            where that one runs slow.
    """

    CLOCK_MONOTONIC_RAW = time.CLOCK_MONOTONIC_RAW

    def __init__(self) -> None:
        self.now = 100.0
        self.slept = 0.0
        self.held: list[float] = []
        self.rate = 1.0

    def monotonic(self) -> float:
        return self.now / self.rate

    def clock_gettime(self, clock: int) -> float:
        assert clock == self.CLOCK_MONOTONIC_RAW
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += seconds * self.rate

    async def hold(self, seconds: float) -> None:
        self.held.append(seconds)
        self.now += seconds * self.rate


@pytest.fixture(autouse=True)
def clock(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The run's waits and the client's gap on one clock that the test holds, each as long as in
    a run: ``tests/conftest.py`` switches the gap off in an offline test, and here it is on. A
    test marked ``rate_limited`` keeps the time of the machine and the client as it stands."""
    held = Clock()
    if "rate_limited" not in request.keywords:
        gap = _client.AnswerGap(GAP, preview_seconds=HOLD, clock=held.monotonic, sleep=held.hold)
        monkeypatch.setattr(values, "time", held)
        monkeypatch.setattr(_client, "answer_gap", gap)
    return held


# What a run sends, read from the code.


def test_a_run_sends_10_requests_none_of_them_with_the_key() -> None:
    """Ten recordings, each sent once by core's ``send_once``: 10 attempts at most, all of them
    of the Public product and without the key."""
    requests = values.REQUESTS
    assert values.LIMIT == len(requests) == 10
    assert values.KEYED == sum(request.keyed for request in requests) == 0
    assert values.KEYLESS == sum(not request.keyed for request in requests) == 10
    assert all(request.path.startswith("/public/v1/preview") for request in requests)
    assert {request.issue for request in requests} == {138}


PREVIEW = "/public/v1/preview/C/A/HS"
PREVIEW_TARIFFLINE = "/public/v1/previewTariffline/C/A/HS"


def test_the_run_asks_each_preview_straight_after_the_other_and_after_itself() -> None:
    """Five pairs, the case of the live tests first: the data preview and then the tariff-line
    preview at the client's own gap, the same at ``PACE``, the two in the other order and each of
    the two after itself. The first request of each pair waits out ``WINDOW``."""
    asked = [(request.path, request.params["period"], request.after) for request in values.REQUESTS]
    assert asked == [
        (PREVIEW, "2022", "window"),
        (PREVIEW_TARIFFLINE, "2022", "gap"),
        (PREVIEW, "2021", "window"),
        (PREVIEW_TARIFFLINE, "2021", "pace"),
        (PREVIEW_TARIFFLINE, "2020", "window"),
        (PREVIEW, "2020", "gap"),
        (PREVIEW, "2019", "window"),
        (PREVIEW, "2018", "gap"),
        (PREVIEW_TARIFFLINE, "2019", "window"),
        (PREVIEW_TARIFFLINE, "2018", "gap"),
    ]
    assert [(request.wrapper, request.case) for request in values.REQUESTS] == [
        ("preview", "ch_exports_2022"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2022_after_preview"),
        ("preview", "ch_exports_2021"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2021_after_preview_at_pace"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2020"),
        ("preview", "ch_exports_2020_after_preview_tariffline"),
        ("preview", "ch_exports_2019"),
        ("preview", "ch_exports_2018_after_preview"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2019"),
        ("preview_tariffline", "ch_coffee_imports_from_brazil_2018_after_preview_tariffline"),
    ]


def test_the_waits_of_a_run() -> None:
    """``PACE`` is longer than the client's gap of 1.5 s, at which the run was sent, so that its
    pair asked another question; the client holds a preview as long since. ``WINDOW`` is longer
    than a minute, so that no pair spends what the next one draws on."""
    assert (GAP, HOLD, values.PACE, values.WINDOW) == (1.5, 3.0, 3.0, 90.0)
    assert [values.wait_of(request) for request in values.REQUESTS] == [90.0, *WAITS]


Sent = tuple[str, tuple[tuple[str, str], ...]]
"""A request's path and its sorted query."""


def sent_by(path: Path) -> Sent:
    """The path and query of the request that the recording at ``path`` sent."""
    url = httpx.URL(json.loads(path.read_text("utf-8"))["request"]["url"])
    return url.path, tuple(sorted(url.params.multi_items()))


PREVIEWS: dict[str, tuple[Callable[..., Awaitable[Any]], dict[str, str], str]] = {
    "preview": (
        api.preview,
        {"partner_code": "0", "cmd_code": "TOTAL", "flow_code": "X"},
        "ch_exports_2023",
    ),
    "preview_tariffline": (
        api.preview_tariffline,
        {"partner_code": "76", "cmd_code": "090111", "flow_code": "M"},
        "ch_coffee_imports_from_brazil_2023",
    ),
}
"""Each preview's wrapper, its live test's query beside Switzerland and the year, and the
recording of that query in 2023."""


def recorded(wrapper: str, case: str) -> FixtureResponse:
    """One recorded answer of this package."""
    return load_fixture(fixture_path(FIXTURES, wrapper, case)).response


@pytest.mark.anyio
async def test_each_request_is_what_its_wrapper_sends_in_a_year_of_its_own(
    respx_mock: respx.MockRouter,
) -> None:
    """Each request is the one that its preview's wrapper sends, path and query in its order and
    without the key: the query of the preview's live test, which its recording of 2023 holds, in
    another year. So it is as narrow, one period and one product code, and names no ``format``
    (https://github.com/xippios/sdk-comtrade/issues/45).

    NOT RECORDED at these years: each request is answered with its preview's recorded answer of
    2023; the test asserts only what was sent (conventions §10, kind 3).
    """
    for request in values.REQUESTS:
        wrapper, query, case = PREVIEWS[request.wrapper]
        answer = recorded(request.wrapper, case)
        route = respx_mock.get(f"{BASE_URL}{request.path}").mock(
            return_value=httpx.Response(
                answer.status, headers=answer.headers, content=answer.content
            )
        )
        year = request.params["period"]
        await wrapper("C", "A", "HS", reporter_code="757", period=year, **query)
        sent = route.calls.last.request
        assert (sent.url.path, sent.url.params.multi_items()) == (
            request.path,
            list(request.params.items()),
        )
        assert KEY_HEADER not in sent.headers
        assert not request.keyed
        in_2023 = {**request.params, "period": "2023"}
        assert sent_by(fixture_path(FIXTURES, request.wrapper, case)) == (
            request.path,
            tuple(sorted(in_2023.items())),
        )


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
    error; a request that does not probe it stops there. None of this run's probes it, since both
    previews answered their live tests' queries and a server error says nothing of the pace.

    Each bodiless response, the 500 and the 503 handed to the run's check alone, is an input
    of the test, not an answer from UN Comtrade.
    """
    assert not any(request.probes_500 for request in values.REQUESTS)
    plain = values.REQUESTS[0]
    probe = dataclasses.replace(plain, probes_500=True)
    assert values.ends_the_run(probe, httpx.Response(500)) is None
    assert values.ends_the_run(plain, httpx.Response(500)) == (
        "HTTP 500, a server error that this request does not probe"
    )
    assert values.ends_the_run(probe, httpx.Response(503)) == (
        "HTTP 503, a server error that this request does not probe"
    )


# The run, answered from memory.


TOOK = 0.25
"""The seconds each answer from memory takes, so that a wait counted from the start of a request
would differ from one counted from the end of its answer."""

Answer = FixtureResponse | httpx.Response | Exception


class Upstream:
    """UN Comtrade answered from memory, every request it received in order.

    NOT RECORDED at these queries: each request is answered with its preview's recorded answer of
    2023; a test asserts only what was sent and what the run keeps of it, never what UN Comtrade
    answers to these queries (conventions §10, kind 3).

    Attributes:
        sent: Each request as it was received.
        arrived: When each arrived, on the test's clock.
        answered: When each was answered, ``TOOK`` later.
        answers: The answer to a request that a test chooses, by its number in the run.
    """

    def __init__(self, router: respx.MockRouter, clock: Clock) -> None:
        self.clock = clock
        self.sent: list[httpx.Request] = []
        self.arrived: list[float] = []
        self.answered: list[float] = []
        self.answers: dict[int, Answer] = {}
        router.get(url__startswith=BASE_URL).mock(side_effect=self.answer)

    def answer(self, request: httpx.Request) -> httpx.Response:
        """The answer to ``request``, by its number in the run (conventions §10, kind 3)."""
        self.sent.append(request)
        self.arrived.append(self.clock.now)
        self.clock.now += TOOK
        self.answered.append(self.clock.now)
        wrapper = case_of(request).wrapper
        chosen = self.answers.get(len(self.sent)) or recorded(wrapper, PREVIEWS[wrapper][2])
        if isinstance(chosen, Exception):
            raise chosen
        if isinstance(chosen, httpx.Response):
            return chosen
        return httpx.Response(chosen.status, headers=chosen.headers, content=chosen.content)

    @property
    def waits(self) -> list[float]:
        """The seconds from the end of each answer to the request after it."""
        return [
            arrived - answered
            for answered, arrived in zip(self.answered[:-1], self.arrived[1:], strict=True)
        ]


WAITS = [3.0, 90.0, 3.0, 90.0, 3.0, 90.0, 3.0, 90.0, 3.0]
"""The seconds before each request but the first, from the end of the answer before it."""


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
def upstream(respx_mock: respx.MockRouter, clock: Clock) -> Upstream:
    """UN Comtrade answered from memory by this package's recordings (conventions §10, kind 3)."""
    return Upstream(respx_mock, clock)


def manifest(folder: Path) -> list[list[str]]:
    return [line.split("\t") for line in (folder / "manifest.tsv").read_text("utf-8").splitlines()]


def kept(folder: Path, number: int) -> Path:
    request = values.REQUESTS[number - 1]
    return fixture_path(folder, request.wrapper, request.case)


def change(monkeypatch: pytest.MonkeyPatch, number: int, **changed: Any) -> None:
    """A run whose ``number``-th request is ``changed``, sent with the key say: the run's rules
    hold for a request with the key too, and this run has none."""
    planned = list(values.REQUESTS)
    planned[number - 1] = dataclasses.replace(planned[number - 1], **changed)
    monkeypatch.setattr(values, "REQUESTS", tuple(planned))


def test_a_run_sends_each_request_once_and_keeps_each_answer(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole run: 10 requests in their order, each once and none with the key, and each
    answer kept as its fixture with its line in the manifest."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [case_of(request) for request in upstream.sent] == list(values.REQUESTS)
    for request, sent in zip(values.REQUESTS, upstream.sent, strict=True):
        assert KEY_HEADER not in sent.headers
        fixture = load_fixture(fixture_path(tmp_path, request.wrapper, request.case))
        assert fixture.request.url == str(sent.url)
    rows = manifest(tmp_path)
    assert [row[0] for row in rows] == [str(number) for number in range(1, 11)]
    assert rows[0][1:9] == [
        "#138",
        "preview/ch_exports_2022.json",
        "no key",
        "200",
        "application/json; charset=utf-8",
        str(len(recorded("preview", "ch_exports_2023").content)),
        "1",
        "1",
    ]
    assert rows[1][2] == "preview_tariffline/ch_coffee_imports_from_brazil_2022_after_preview.json"
    assert rows[1][7:9] == ["47", "47"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "sending at most 10 requests to https://comtradeapi.un.org through xippios-comtrade's "
        "client, each once: 0 with the key, 10 without; 10 attempts at most"
    )
    assert lines[1].startswith("1/10 #138 preview/ch_exports_2022: HTTP 200, count 1, 1 rows, ")
    assert lines[1].endswith(" bytes")
    assert lines[2].endswith(" bytes, 3.250 s after the answer before it")
    assert lines[-1] == "sent 10 requests, 0 with the key"


def test_each_request_waits_from_the_end_of_the_answer_before_it(
    upstream: Upstream, clock: Clock, tmp_path: Path
) -> None:
    """The second request of a pair goes 3 s after the end of the first one's answer, held by
    the client's own gap between two previews alone, since ``send_once`` passes the client's
    hooks, and in the second pair by the run's ``PACE``. A pair begins ``WINDOW`` after the answer
    before it. The first request of the run waits for nothing."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert upstream.arrived[0] == 100.0
    assert upstream.waits == WAITS
    assert clock.slept == 4 * values.WINDOW + values.PACE
    assert clock.held == [HOLD] * 4


def test_the_manifest_gives_the_wait_asked_for_and_the_time_between_two_answers(
    upstream: Upstream, tmp_path: Path
) -> None:
    """A row ends with the wait that its request's ``after`` names and the seconds from the end
    of the answer before it to the end of its own, by the script's ``now``: ``recorded_at`` is
    read from the machine's date, which a correction can move between two answers."""
    assert values.main(["--keep", str(tmp_path)]) == 0
    rows = manifest(tmp_path)
    assert {len(row) for row in rows} == {12}
    assert [row[10] for row in rows] == ["-", *map(str, WAITS)]
    assert [row[11] for row in rows] == ["-", *(f"{wait + TOOK:.3f}" for wait in WAITS)]


def test_the_time_between_two_answers_alone_is_measured(
    upstream: Upstream, clock: Clock, tmp_path: Path
) -> None:
    """Where ``time.monotonic`` runs slow, the client's gap of 3 s takes longer by the raw clock,
    after ``PACE`` too, whose 3 s by the raw clock are over before it. The row still gives the
    3 s asked for, and its last column the time that passed. The rate of 2 is an input of the
    test, exact in binary, and no machine's."""
    clock.rate = 2.0
    assert values.main(["--keep", str(tmp_path)]) == 0
    rows = manifest(tmp_path)
    took = [2 * wait if wait == HOLD else wait for wait in WAITS]
    assert upstream.waits == took
    assert [row[10] for row in rows] == ["-", *map(str, WAITS)]
    assert [row[11] for row in rows] == ["-", *(f"{wait + TOOK:.3f}" for wait in took)]


@pytest.mark.rate_limited
def test_the_run_reads_the_clock_that_nothing_adjusts() -> None:
    """``time.monotonic`` runs slow or fast while the machine corrects its date, so a pace read
    from it would be another one on the next machine. Marked ``rate_limited``, which keeps the
    script's own clock."""
    before = time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
    read = values.now()
    assert before <= read <= time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def rate_limited() -> FixtureResponse:
    """The gateway's recorded HTTP 429, of ``data/v1/get``, served at another request
    (conventions §10, kind 3)."""
    return recorded("get", "count_rate_limited")


@pytest.mark.parametrize("number", range(1, 11))
def test_a_429_without_the_key_is_kept_and_the_run_goes_on(
    number: int, upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal that a pair asks for is its answer: kept whole, its ``Retry-After`` and its
    body with it, sent no second time, and every request after it goes at its own wait."""
    refusal = rate_limited()
    upstream.answers = {number: refusal}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert [case_of(sent) for sent in upstream.sent] == list(values.REQUESTS)
    assert upstream.waits == WAITS
    assert [row[4] for row in manifest(tmp_path)] == [
        "429" if position == number else "200" for position in range(1, 11)
    ]
    response = load_fixture(kept(tmp_path, number)).response
    assert (response.status, response.content) == (429, refusal.content)
    assert response.headers == refusal.headers
    assert dict(response.headers)["retry-after"] == "1"
    lines = capsys.readouterr().out.splitlines()
    assert ": HTTP 429, " in lines[number]
    assert ": Rate limit is exceeded. Try again in 1 seconds." in lines[number]
    assert lines[-1] == "sent 10 requests, 0 with the key"


def test_a_run_refused_at_every_request_sends_no_more_than_its_ten(
    upstream: Upstream, tmp_path: Path
) -> None:
    """Ten refusals are ten answers: none is sent again, whatever the client's retry policy."""
    upstream.answers = dict.fromkeys(range(1, 11), rate_limited())
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert [row[4] for row in manifest(tmp_path)] == ["429"] * 10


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
    upstream.answers = {4: recorded("get_world_share", "ch_1900_empty"), 9: refusal}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    rows = manifest(tmp_path)
    assert (rows[8][4], rows[8][5], rows[8][7], rows[8][8]) == ("400", "-", "-", "-")
    assert (rows[3][4], rows[3][7], rows[3][8]) == ("200", "0", "0")
    fixture = load_fixture(kept(tmp_path, 9))
    assert fixture.response.status == 400
    assert json.loads(fixture.response.body or "")["error"] == "Invalid parameter value"
    out = capsys.readouterr().out
    assert (
        "9/10 #138 preview_tariffline/ch_coffee_imports_from_brazil_2019: HTTP 400, "
        f"{len(refusal.content):,} bytes, 90.250 s after the answer before it: "
        "Invalid parameter value (The field period is invalid)\n"
    ) in out
    assert "\n10/10 #138 preview_tariffline/" in out


def test_an_http_500_that_a_request_probes_is_kept_and_the_run_goes_on(
    upstream: Upstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The HTTP 500 to a request that probes it is an answer the run keeps, sends no second time
    and goes on after. The run then returns 0, so its status is read from its row of the manifest.

    NOT RECORDED at this query: the HTTP 500 is the recording of ``data/v1/get``'s count in
    ``H6`` (conventions §10, kind 3).
    """
    number = 3
    change(monkeypatch, number, probes_500=True)
    upstream.answers = {number: recorded("get", "count_cl_code_h6")}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[number - 1][4] == "500"
    assert load_fixture(kept(tmp_path, number)).response.status == 500
    assert capsys.readouterr().out.splitlines()[-1] == "sent 10 requests, 0 with the key"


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
    upstream: Upstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An HTTP 403 "User not allowed" to the key says that the key does not reach the operation:
    an answer the run records once and goes on after
    (https://github.com/xippios/sdk-comtrade/issues/43)."""
    number = 2
    change(monkeypatch, number, keyed=True)
    upstream.answers = {number: not_allowed()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert upstream.sent[number - 1].headers[KEY_HEADER] == PLACEHOLDER
    assert manifest(tmp_path)[number - 1][3:5] == ["key", "403"]
    lines = capsys.readouterr().out.splitlines()
    assert ": HTTP 403, " in lines[number]
    assert lines[number].endswith(": User not allowed")
    assert lines[-1] == "sent 10 requests, 1 with the key"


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
    """NOT RECORDED: the data preview's recorded answer of 2023 served at HTTP 503, a form
    upstream was not seen to send for it (conventions §10, kind 4), at another request than its
    recording's, as ``Upstream`` serves it (kind 3)."""
    answer = recorded("preview", "ch_exports_2023")
    return httpx.Response(503, headers=answer.headers, content=answer.content)


STOPS: dict[str, tuple[Callable[[], Answer], str]] = {
    "429": (rate_limited, "HTTP 429, upstream's refusal of the pace"),
    "401": (unauthorized, "HTTP 401, the key refused"),
    "403 quota": (quota_spent, "HTTP 403 naming the quota"),
    "500": (
        lambda: recorded("get", "count_cl_code_h6"),
        "HTTP 500, a server error that this request does not probe",
    ),
    "503": (server_error, "HTTP 503, a server error that this request does not probe"),
}
"""Each answer that ends a run at a request with the key, and the reason its last line gives. The
429, the 401 and the 500 are recordings of ``data/v1/get`` served at another request
(conventions §10, kind 3)."""


@pytest.mark.parametrize(
    ("stop", "keyed"),
    [*((stop, True) for stop in STOPS), ("403 quota", False), ("500", False), ("503", False)],
)
def test_the_run_stops_after_an_answer_that_ends_it(
    stop: str,
    keyed: bool,
    upstream: Upstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The answer that ends the run is kept with its line, and no request follows it: the
    run returns 1, its last line naming the requests sent and the reason. A 429 and a 401 end it
    at a request with the key alone, the others at one without it too."""
    answer, reason = STOPS[stop]
    number = 3
    change(monkeypatch, number, keyed=keyed)
    upstream.answers = {number: answer()}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number
    assert manifest(tmp_path)[-1][2] == "preview/ch_exports_2021.json"
    assert kept(tmp_path, number).exists()
    assert not kept(tmp_path, number + 1).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == f"stopped after 3 requests, {int(keyed)} with the key: Stop: {reason}"


def test_a_401_without_the_key_is_kept_and_the_run_goes_on(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the key, an HTTP 401 refuses the key and ends a run; without it, it is an answer,
    which says that the operation needs one."""
    number = 5
    upstream.answers = {number: unauthorized()}
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT
    assert manifest(tmp_path)[number - 1][3:5] == ["no key", "401"]
    assert capsys.readouterr().out.splitlines()[-1] == "sent 10 requests, 0 with the key"


def test_the_run_stops_at_a_failure_in_transit(
    upstream: Upstream, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A request that fails in transit keeps nothing and ends the run; it is not sent again.

    The failure is an input of the test, not an answer from UN Comtrade.
    """
    number = 7
    upstream.answers = {number: httpx.ConnectError("refused")}
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert len(upstream.sent) == number
    assert len(manifest(tmp_path)) == number - 1
    assert not kept(tmp_path, number).exists()
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(f"stopped after {number} requests, 0 with the key: TransportError: ")


def test_the_run_stops_at_its_limit_before_sending(
    upstream: Upstream,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A list longer than ``LIMIT``, one request more than the run's own, is sent up to it: the
    eleventh is never sent, and the run returns 1."""
    planned = list(values.REQUESTS)
    more = dataclasses.replace(planned[0], case="one_more", params={"period": "2017"})
    monkeypatch.setattr(values, "REQUESTS", (*planned, more))
    assert values.main(["--keep", str(tmp_path)]) == 1
    assert [case_of(sent) for sent in upstream.sent] == planned
    assert len(manifest(tmp_path)) == values.LIMIT
    assert capsys.readouterr().out.splitlines()[-1] == (
        "stopped after 10 requests, 0 with the key: Stop: the limit of 10 requests, 10 sent"
    )


def test_a_folder_that_holds_a_run_is_refused(upstream: Upstream, tmp_path: Path) -> None:
    """The run is not sent again into the folder of an earlier one."""
    (tmp_path / "manifest.tsv").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="holds a run already; nothing was sent"):
        values.main(["--keep", str(tmp_path)])
    assert upstream.sent == []


def test_this_run_needs_no_key(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No request of this run sends the key, so it runs whole without its variable."""
    monkeypatch.delenv(API_KEY_ENV)
    assert values.main(["--keep", str(tmp_path)]) == 0
    assert len(upstream.sent) == values.LIMIT


def test_a_run_with_a_keyed_request_needs_the_key(
    upstream: Upstream, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that sends the key checks its variable by name before it starts: without it
    nothing is sent, the keyless requests neither, and no folder is made."""
    monkeypatch.setattr(values, "KEYED", 1)
    monkeypatch.delenv(API_KEY_ENV)
    with pytest.raises(SystemExit, match=f"^{API_KEY_ENV} is not set; nothing was sent$"):
        values.main(["--keep", str(tmp_path / "run")])
    assert upstream.sent == []
    assert not (tmp_path / "run").exists()


# The waits in earnest, against a local server.

SLOW = 1.0
"""How long the local server takes to answer, in seconds: a wait counted from the start of
a request would leave the next one that much closer to its answer."""


class SlowUpstream(BaseHTTPRequestHandler):
    """A server on this machine that answers each request after ``SLOW`` seconds, keeping when
    each arrived and when its answer's body went out, by the ``clock`` that a test reads.

    NOT RECORDED at these requests: each is answered with the recorded answer of
    ``data/v1/get`` to Switzerland's 2023 exports to North Korea (408), which counts 0, its
    status, headers and body as recorded; the test asserts only when each request was sent
    (conventions §10, kind 3).
    """

    answer: ClassVar[FixtureResponse] = recorded("get", "ch_kp_exports_2023_totals")
    clock: ClassVar[Callable[[], float]] = time.monotonic
    arrived: ClassVar[list[float]] = []
    answered: ClassVar[list[float]] = []

    def do_GET(self) -> None:
        self.arrived.append(type(self).clock())
        time.sleep(SLOW)
        self.send_response_only(self.answer.status)
        for name, value in self.answer.headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(self.answer.content)))
        self.end_headers()
        self.answered.append(type(self).clock())  # before the client can have read the body's end
        self.wfile.write(self.answer.content)
        self.wfile.flush()

    def log_message(self, format: str, *args: Any) -> None:
        """Print nothing."""


@pytest.fixture
def slow_upstream(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[SlowUpstream]]:
    """The local server, which the script's client is pointed at, its hooks and its limiter the
    package's own."""
    SlowUpstream.arrived.clear()
    SlowUpstream.answered.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowUpstream)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    local = dataclasses.replace(config, base_url=f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(values, "client", AsyncClient(local, auth=auth))
    yield SlowUpstream
    server.shutdown()
    server.server_close()


@pytest.mark.network
@pytest.mark.rate_limited
def test_the_client_holds_the_second_request_of_a_pair_at_its_own_gap(
    slow_upstream: type[SlowUpstream], tmp_path: Path
) -> None:
    """The case of the live tests: the tariff-line preview leaves 3 s after the data preview's
    slow answer ended, by the client's clock. That the run adds no wait of its own there is
    ``test_each_request_waits_from_the_end_of_the_answer_before_it``'s to hold."""
    run = values.Run(tmp_path)
    run.send(values.REQUESTS[0])
    run.send(values.REQUESTS[1])
    [first, second] = slow_upstream.arrived
    assert first < slow_upstream.answered[0]
    assert HOLD <= second - slow_upstream.answered[0] < HOLD + GAP


@pytest.mark.network
@pytest.mark.rate_limited
def test_the_run_waits_its_pace_after_an_answer(
    slow_upstream: type[SlowUpstream], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second pair's tariff-line preview leaves ``PACE``, 3 s by the script's clock, after the
    slow answer came back, whatever pace the client keeps of its own: its gap, as long between two
    previews, is off here, so the wait is the run's. The HTTP 429 "Rate limit is exceeded. Try
    again in 1 seconds." came back 0.26 s after the answer before it
    (``tests/fixtures/get/count_cl_code_h1_ch_2000_rate_limited.json``)."""
    monkeypatch.setattr(_client, "answer_gap", _client.AnswerGap(0.0))
    monkeypatch.setattr(slow_upstream, "clock", values.now)
    run = values.Run(tmp_path)
    run.send(values.REQUESTS[2])
    run.send(values.REQUESTS[3])
    assert len(slow_upstream.arrived) == 2
    assert slow_upstream.arrived[1] - slow_upstream.answered[0] >= values.PACE == 3.0
