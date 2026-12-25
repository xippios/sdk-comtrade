"""``_client.py``'s pace: the gap that a request keeps from the end of the answer before it.

Core's limiter spaces the starts of requests alone, so ``AnswerGap`` holds a call back from the
end of the last answer, and ``RETRY`` a retry
(https://github.com/xippios/sdk-comtrade/issues/115). Time is a ``Clock`` shaped by hand here,
which a wait and a slow answer move on, so no test sleeps. The answers are recordings served at
the requests they were recorded for, and core's limiter and the quota policy's pause stay off,
as in every offline test, so each wait that a test reads is the package's own. The other tests
of the client stand in ``tests/test_tasks.py``.
"""

import random
from pathlib import Path

import httpx
import pytest
import respx
from xippios.core import AsyncClient, RateLimitError, TransportError
from xippios.core.testing import ReplayFixture, load_fixture, recorded_query

from xippios.comtrade import _client, tasks
from xippios.comtrade._client import BASE_URL, RATE_LIMIT, auth, client, config

KEY_HEADER = "Ocp-Apim-Subscription-Key"
GAP = 1.5
"""The seconds from the end of an answer to the next request."""
SLOW = 4.0
"""How long a slow answer takes here: past the limiter's 1.5 s between starts, which then holds
the next request back by nothing."""


class Clock:
    """The seconds of a test, which a wait moves on at once and a slow answer by its length."""

    def __init__(self) -> None:
        self.now = 100.0
        self.sent: list[float] = []
        self.ended: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    def slow(self, route: respx.Route, seconds: float = SLOW) -> respx.Route:
        """``route`` answering what it answers after ``seconds``, each exchange dated."""
        answer = route.return_value

        def respond(request: httpx.Request) -> httpx.Response:
            self.sent.append(self.now)
            self.now += seconds
            self.ended.append(self.now)
            assert answer is not None
            return answer

        route.side_effect = respond
        return route

    @property
    def gaps(self) -> list[float]:
        """The seconds from the end of each exchange to the start of the next."""
        return [start - end for end, start in zip(self.ended[:-1], self.sent[1:], strict=True)]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The package's own gap on a clock that the test holds."""
    held = Clock()
    monkeypatch.setattr(_client, "answer_gap", _client.AnswerGap(GAP, clock=held, sleep=held.sleep))
    return held


@pytest.fixture
def shortest_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    """The jitter draws the shortest delay it can, so a retry waits the policy's lower bound."""
    monkeypatch.setattr(random, "uniform", lambda shortest, longest: shortest)


@pytest.mark.rate_limited
def test_the_gap_is_the_limiters_spacing() -> None:
    """Marked ``rate_limited``, since every other offline test has the gap switched off."""
    assert _client.answer_gap.seconds == 60 / RATE_LIMIT.per_minute == GAP


def test_an_offline_test_waits_neither_the_gap_nor_a_backoff() -> None:
    """``tests/conftest.py`` switches both off, as core's plugin switches its limiter off."""
    assert _client.answer_gap.seconds == 0.0
    assert client.config.retry.backoff_base == 0.0


@pytest.mark.anyio
async def test_a_call_after_a_slow_answer_waits_out_the_gap(
    replay_fixture: ReplayFixture, clock: Clock
) -> None:
    """The next call goes 1.5 s after the slow answer's end, not after its start; a call made
    within the gap waits for what is left of it, and one made after it waits for nothing."""
    clock.slow(replay_fixture("get_live_update", "latest"))
    clock.slow(replay_fixture("get_comtrade_releases", "calendar"))
    await tasks.get_live_update_async()
    await tasks.get_comtrade_releases_async()
    assert clock.gaps == [GAP]
    clock.now += 1.0
    await tasks.get_comtrade_releases_async()
    assert clock.gaps == [GAP, GAP]
    clock.now += 60.0
    await tasks.get_comtrade_releases_async()
    assert clock.gaps == [GAP, GAP, 60.0]


@pytest.mark.anyio
async def test_a_request_without_the_key_is_paced_as_one_with_it(
    replay_fixture: ReplayFixture, clock: Clock
) -> None:
    """The gap holds after an answer to the key for a request without it, between two requests
    without it, and after one of them for a request with the key."""
    keyed = clock.slow(replay_fixture("get_live_update", "latest"))
    keyless = clock.slow(replay_fixture("get_comtrade_releases", "calendar"))
    file = clock.slow(replay_fixture("reference", "b4"))
    count = clock.slow(replay_fixture("get", "count_ch_exports_2023", match_params=["countOnly"]))
    await tasks.get_live_update_async()
    await tasks.get_comtrade_releases_async()
    await tasks.list_commodities_async("B4")
    await tasks.count_data_async(
        "C", "A", "HS", reporter_code="757", partner_code="0", period="2023", cmd_code="TOTAL",
        flow_code="X",
    )  # fmt: skip
    routes = (keyed, keyless, file, count)
    assert [KEY_HEADER in route.calls.last.request.headers for route in routes] == [
        True, False, False, True,
    ]  # fmt: skip
    assert clock.gaps == [GAP, GAP, GAP]


@pytest.mark.anyio
@pytest.mark.usefixtures("shortest_jitter")
async def test_a_retry_after_a_429_waits_at_least_the_gap(
    replay_fixture: ReplayFixture, fixtures_dir: Path, clock: Clock
) -> None:
    """The recorded 429 names ``Retry-After: 1``, shorter than the gap, and a retry passes no
    ``before_request``: the retry policy's own delay holds it back, its shortest first one the
    gap itself, half of ``backoff_base``, and each further one twice the last."""
    refusal = load_fixture(fixtures_dir / "get" / "count_rate_limited.json")
    assert dict(refusal.response.headers)["retry-after"] == "1"
    clock.slow(replay_fixture("get", "count_rate_limited", match_params=["countOnly"]), 0.25)
    paced = AsyncClient(config, auth=auth, sleep=clock.sleep)
    with pytest.raises(RateLimitError, match="Rate limit is exceeded"):
        await paced.get_answer("/data/v1/get/C/A/H1", params=recorded_query(refusal))
    assert clock.gaps == [GAP, 2 * GAP, 4 * GAP]
    assert config.retry.backoff_base / 2 == GAP


@pytest.mark.anyio
async def test_a_call_made_beside_another_waits_from_the_answer_that_ends_meanwhile() -> None:
    """Of two calls made at once the second waits 1.5 s from the first one's turn, and where the
    first one's answer ends in that time, 1.5 s from its end.

    The bodiless response is an input of the test, not an answer from UN Comtrade.
    """
    clock = Clock()
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        """A wait, in the first of which the first call's answer ends, 1 s after its start."""
        waits.append(seconds)
        if len(waits) == 1:
            clock.now += 1.0
            gap.observe(httpx.Response(200))
            seconds -= 1.0
        clock.now += seconds

    gap = _client.AnswerGap(GAP, clock=clock, sleep=sleep)
    request = httpx.Request("GET", f"{BASE_URL}/data/v1/getLiveUpdate")
    await gap.before_request(request)
    assert (clock.now, waits) == (100.0, []), "the first call waits for nothing"
    await gap.before_request(request)
    assert waits == [1.5, 1.0]
    assert clock.now == 100.0 + 1.0 + GAP


@pytest.mark.anyio
@pytest.mark.usefixtures("shortest_jitter")
async def test_a_timed_out_attempt_is_followed_by_the_gap_only_where_it_is_retried(
    replay_fixture: ReplayFixture, respx_mock: respx.MockRouter, clock: Clock
) -> None:
    """An attempt that times out reaches no hook. Its retry waits the policy's delay from the
    time-out, at least the gap. After the last attempt nothing dates the time-out, so the next
    call is sent at once.

    The time-outs are inputs of the test, not answers from UN Comtrade.
    """

    def time_out(request: httpx.Request) -> httpx.Response:
        clock.sent.append(clock.now)
        clock.now += config.read_timeout
        clock.ended.append(clock.now)
        raise httpx.ReadTimeout("timed out by the test", request=request)

    respx_mock.get(f"{BASE_URL}/data/v1/getLiveUpdate").mock(side_effect=time_out)
    clock.slow(replay_fixture("get_comtrade_releases", "calendar"))
    paced = AsyncClient(config, auth=auth, sleep=clock.sleep)
    with pytest.raises(TransportError):
        await paced.get_answer("/data/v1/getLiveUpdate")
    assert clock.gaps == [GAP, 2 * GAP, 4 * GAP]
    await paced.get_answer("/public/v1/getComtradeReleases", auth=None)
    assert clock.gaps == [GAP, 2 * GAP, 4 * GAP, 0.0]
