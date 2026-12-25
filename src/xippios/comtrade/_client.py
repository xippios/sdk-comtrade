"""The configured ``xippios.core`` client for UN Comtrade.

One ``AsyncClient`` serves every call. It carries the subscription key for the data API;
the public reference files and the public operations under ``public/v1`` go through it
with ``auth=None`` per request, so they never send the key. Its cache keeps each reference
file for the life of the process and each keyed answer under ``data/v1`` and ``tools/v1``
for 300 s, and the public operations stay out of it. Task functions share its rate
limiter, and the same instance serves the sync facades and the MCP server.

Limits of a Basic Individual (free) key, ``docs/upstream/help/subscriptions.md``: 1 call
per second, 500 calls per day, 100,000 records per call. Upstream's own headers agree
(``x-ratelimit-limit: 1`` and ``x-ratelimit-operation-limit: 60`` on the recorded backend
answers). The bucket below spaces the starts of requests 1.5 s apart (``RATE_LIMIT``),
``answer_gap`` holds a call as long from the end of the answer before it, and a preview 3 s from
the end of a preview's (``PREVIEW_GAP``), and ``RETRY`` holds a retry. The client counts no calls
against the daily quota; ``policy`` reacts to upstream's answers: once upstream answers 403
"Quota will be replenished in HH:MM:SS", no keyed call is sent until then. ``countOnly`` calls
count against the quota too; the keyless calls spend none of it.
"""

import asyncio
import math
import re
import threading
import time
from collections.abc import Awaitable, Callable

import httpx
from xippios.core import (
    AsyncClient,
    ClientConfig,
    EnvVar,
    InvalidRequestError,
    KeyAuth,
    MemoryCache,
    QuotaPolicy,
    RateLimit,
    RateLimitError,
    RetryPolicy,
    XippiosError,
    parse_retry_after,
)

from xippios.comtrade._version import __version__

SOURCE = "comtrade"
BASE_URL = "https://comtradeapi.un.org"
API_KEY_ENV = "COMTRADE_API_KEY"  # pragma: allowlist secret (a variable name, not a key)
ENV_VARS: tuple[EnvVar, ...] = (EnvVar(API_KEY_ENV, secret=True, required=True),)
"""The variables the package reads, for a host (conventions §7; sdk-core ADR-0026, amendment
2026-11-18, point c). An ``EnvVar`` names a variable and reads none; a variable the source reads
beside these joins the list."""
# Paced under the limit upstream documents; CLAUDE.md gives both (sdk-core ADR-0033 decision 1).
# Upstream documents 1 call per second, 60 per minute; 40 per minute, one call every 1.5 s, since
# calls spaced exactly 1.0 s apart drew HTTP 429 (https://github.com/xippios/sdk-comtrade/pull/4).
RATE_LIMIT = RateLimit(per_minute=40, burst=1)
"""One call every 1.5 s, no burst: upstream's 1 call per second with a margin.

The gateway's one-second window is not exact: spaced exactly 1.0 s apart, half the calls
drew HTTP 429, and spaced 1.5 s apart a few (``docs/upstream/OBSERVED.md``, "Calls spaced
1.0 s apart draw HTTP 429"). Core's limiter counts from the start of the request before, so
``answer_gap`` holds the same time from the end of its answer. Every retry is another call.
"""
READ_TIMEOUT = 180.0
"""The client's one read timeout, 180 s where the family's is 60 s (conventions §6).

A ``countOnly`` count over all reporters outlasted 60 s once (``docs/upstream/OBSERVED.md``,
"A broad count can outlast a minute"). Core's four attempts stay (``RETRY``): a timed-out
attempt that is retried is another call against the daily quota.
"""
PREVIEW_GAP = 3.0
"""The seconds from the end of a preview's answer to the next preview, where another call waits
1.5 s.

The gateway refused a call to ``public/v1/preview`` or ``public/v1/previewTariffline`` that left
1.5 s after an answer of ``preview``, and answered one that left 3 s after it
(``docs/upstream/OBSERVED.md``, "A preview 1.5 s after an answer of `preview` draws HTTP 429").
No recording shows a shorter wait answered there. An answer of ``previewTariffline`` holds a
preview back alike. Each preview was answered once about 1.64 s after one, but in that run such an
answer took longer to come than one of ``preview``, so a gateway that counts from a request's
arrival would answer there too. It could refuse a preview after a fast one, which came in another
recording.
"""
_PREVIEWS = "/public/v1/preview"
"""What the paths of the two previews start with, and no other operation's."""


def _is_preview(request: httpx.Request) -> bool:
    """Whether ``request`` asks ``public/v1/preview`` or ``public/v1/previewTariffline``."""
    return request.url.path.startswith(_PREVIEWS)


class AnswerGap:
    """Holds a call back until ``seconds`` have passed since the end of the last answer.

    Core's limiter spaces the starts of requests alone, so a request after a slow answer could
    follow it closely and draw HTTP 429 (``docs/upstream/OBSERVED.md``, "A request 0.26 s after
    a slow answer draws HTTP 429"). ``observe`` dates the end of each answer, its body read,
    and ``turn`` says how long a call still waits, one without the key as one with it. The
    client's two hooks below call them beside ``policy``'s (sdk-core ADR-0037). Core's testing
    plugin does not switch this wait off in an offline test, so ``tests/conftest.py`` does.

    A call to one of the two previews waits for ``preview_seconds`` besides, from the end of the
    last answer of either, a refusal among them, whatever was answered since. A call to any other
    operation waits for ``seconds`` alone.

    A call that passes takes its turn, so calls made at once pass ``seconds`` apart, two previews
    ``preview_seconds``, and each asks again once its wait is over, so an answer that ended
    meanwhile holds it back anew. They pass in no set order: the waiting calls wake together and
    the first to ask takes the turn, so a call can be overtaken by one made after it, more than
    once. The lock guards the turn, since the sync facades and a server's loop share the one
    client.

    Three requests it does not hold back from the end of the answer before them:

    - A retry passes no ``before_request``: ``RETRY`` gives it its gap from the answer it
      follows, a preview's as any other's, and the limiter alone spaces it from another call.
    - The first request after an attempt that no answer ended, one that timed out or failed in
      transit, which reaches no hook: a retry waits ``RETRY``'s delay, and the next call the
      limiter's spacing from that attempt's start alone.
    - A call made beside one whose answer takes longer than ``seconds``: it goes ``seconds``
      after that one's turn, while the answer is still to come, and a preview beside a preview
      ``preview_seconds`` after it.

    Args:
        seconds: The gap; 0.0 holds nothing back.
        preview_seconds: The gap between two previews; 0.0 holds a preview as any other call.
        clock: Monotonic time source in seconds, replaceable in tests.
        sleep: Async sleep for the wait, replaceable in tests.
    """

    def __init__(
        self,
        seconds: float,
        *,
        preview_seconds: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.seconds = seconds
        self.preview_seconds = preview_seconds
        self.sleep = sleep
        self._clock = clock
        self._last = -math.inf  # the end of the last answer, or a later turn
        self._last_preview = -math.inf  # the same of the two previews alone
        self._lock = threading.Lock()

    def observe(self, response: httpx.Response) -> None:
        """Date the end of ``response``, whatever its status."""
        with self._lock:
            self._date(response.request, self._clock())

    def turn(self, request: httpx.Request) -> float:
        """The seconds that ``request`` still waits, or 0.0 with the turn taken."""
        with self._lock:
            now = self._clock()
            wait = self._last + self.seconds - now
            if _is_preview(request):
                wait = max(wait, self._last_preview + self.preview_seconds - now)
            if wait > 0:
                return wait
            self._date(request, now)
            return 0.0

    def _date(self, request: httpx.Request, now: float) -> None:
        self._last = now
        if _is_preview(request):
            self._last_preview = now


answer_gap = AnswerGap(60 / RATE_LIMIT.per_minute, preview_seconds=PREVIEW_GAP)
"""The client's gap, 1.5 s: ``RATE_LIMIT``'s spacing, held from the end of an answer. Between two
previews it is ``PREVIEW_GAP``."""
RETRY = RetryPolicy(backoff_base=2 * answer_gap.seconds)
"""Core's retry policy, its first delay at least the gap of ``answer_gap``.

A retry passes no ``before_request``, so its delay is its gap. Core draws a delay from its half
to its whole, so the base of 3 s, twice the gap, gives 1.5 to 3 s before the first retry, 3 to
6 s before the second and 6 to 12 s before the third. ``Retry-After`` counts where it is longer:
upstream's 1 s never is, and the 2 s that it names to a preview is where the first draw is shorter.
"""

_REPLENISHED = re.compile(r"replenished in (\d+):(\d{2}):(\d{2})", re.IGNORECASE)
_TRY_AGAIN = re.compile(r"try again in (\d+) seconds?", re.IGNORECASE)


def _payload(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


def _quota_reset(text: str) -> float | None:
    match = _REPLENISHED.search(text)
    if match is None:
        return None
    hours, minutes, seconds = (int(part) for part in match.groups())
    return float(hours * 3600 + minutes * 60 + seconds)


def _refusal(payload: dict[str, object]) -> str:
    message = f"UN Comtrade refused the request (HTTP 400): {payload['error']}"
    details = payload.get("details")
    # Only the message is read: errorMessage as data/v1/get and the spec's ValidationError
    # spell it, ErrorMessage as getBilateralData's 400 (ch_us_2023_flow_code_m_x.json) and
    # getWorldShare's 400 (get_world_share/period_malformed.json) did; getTradeBalance's
    # recorded 400 had details null.
    notes = [
        str(item.get("errorMessage") or item.get("ErrorMessage"))
        for item in (details if isinstance(details, list) else [])
        if isinstance(item, dict) and (item.get("errorMessage") or item.get("ErrorMessage"))
    ]
    if notes:
        message += " (" + "; ".join(notes) + ")"
    return message


def classify(response: httpx.Response) -> XippiosError | None:
    """UN Comtrade's documented and observed error shapes, mapped once (sdk-core ADR-0031).

    - HTTP 400 with the backend's ``ErrorResponse`` body ``{"error": ..., "details": ...}``
      (``components.schemas.ErrorResponse``; "Invalid or missing parameters." in the spec)
      is a caller mistake upstream caught: ``InvalidRequestError`` with upstream's text.
      Observed: ``Maximum number of periods is 12`` (``count_13_periods.json``, and on
      ``tools/v1/getTradeBalance`` ``ch_world_13_periods.json``) and ``Invalid parameter
      value`` naming ``clCode`` (``count_cl_code_be5.json``). The message of each
      detail is added to the text: ``errorMessage`` as ``data/v1/get`` and the spec's
      ``ValidationError`` spell it, or ``ErrorMessage`` as ``tools/v1/getBilateralData``'s
      400 (``ch_us_2023_flow_code_m_x.json``) and ``public/v1/getWorldShare``'s
      (``get_world_share/period_malformed.json``, sent without a ``Content-Type``) did;
      ``memberNames``/``MemberNames`` is read in neither spelling. ``getTradeBalance``'s
      recorded 400 had ``details`` null.
    - HTTP 403 whose body mentions a quota is the daily call quota of the key:
      ``RateLimitError``, with ``retry_after`` read from API Management's standard text
      "Out of call volume quota. Quota will be replenished in HH:MM:SS." The spec's 403
      reads "APIM quota / access denial"; this answer was not observed (never provoked).
    - Everything else falls through to the core mapping: 401 (``invalid_key.json``,
      ``GatewayError`` body) and a 403 "User not allowed" become ``AuthError``, the gateway's
      404 to ``data/v1/getMBS`` without the ``series_type`` that it requires
      (``get_mbs/us_and_jp_2022_no_series_type.json``) ``NotFoundError``, 429
      ``RateLimitError`` with ``Retry-After``, a 5xx ``UpstreamError`` with upstream's
      body, retried: ``public/v1/getWorldShare`` answered ``period=recent`` with HTTP
      500, ``count`` -1 and ``error`` an object, "Something went wrong. Please try again
      or contact comtrade@un.org." (``get_world_share/ch_recent.json``). No HTTP 200
      with a non-empty ``error`` was observed, so none is mapped.
    """
    status = response.status_code
    if status == 400:
        payload = _payload(response)
        if isinstance(payload, dict) and isinstance(payload.get("error"), str) and payload["error"]:
            return InvalidRequestError(_refusal(payload), source=SOURCE)
    if status == 403:
        text = response.text
        if "quota" in text.lower():
            return RateLimitError(
                f"UN Comtrade call quota exhausted (HTTP 403): {' '.join(text.split())[:200]} "
                "A Basic Individual key allows 500 calls per day; countOnly calls count too.",
                retry_after=_quota_reset(text),
                source=SOURCE,
            )
    return None


def _quota_spent(response: httpx.Response) -> float | None:
    """Seconds the quota is spent for, from the two answers that say so; else ``None``.

    The ``spent`` hook of ``policy``. A 403 that names the daily quota gives its
    "replenished in HH:MM:SS". A 429, upstream's pace refusal, gives ``None`` when its
    ``Retry-After`` can be read, so the header rules, else the seconds of "Try again in N
    seconds" in its body, else 1.0, upstream's documented one-second window, so a pace
    refusal never falls back to the day-long ``window``. No other answer is read, so a
    reference file of 2 MB is never decoded for it.
    """
    status = response.status_code
    if status == 429:
        if parse_retry_after(response.headers.get("Retry-After")) is not None:
            return None
        match = _TRY_AGAIN.search(response.text)
        return float(match.group(1)) if match else 1.0
    if status != 403:
        return None
    text = response.text
    if "quota" not in text.lower():
        return None
    return _quota_reset(text)


policy = QuotaPolicy(
    limit_header=None,
    remaining_header=None,
    window=86_400.0,
    spent=_quota_spent,
    source=SOURCE,
)
"""No keyed call into a quota upstream has said is spent.

The policy counts no calls against the daily 500; it reacts to the two answers that say
the quota is spent (sdk-core ADR-0033, sdk-core ADR-0037). Upstream's ``x-ratelimit-*``
headers describe the per-second pace, not the daily quota, so neither is read.
``_quota_spent`` reads the 403 "Out of call volume quota. Quota will be replenished in
HH:MM:SS." for that long, which ``window`` caps at a day, and a 429 for its
``Retry-After``, upstream's ``1``, or, without one, for the "Try again in N seconds" of
its body, else for 1 s, never for the day-long ``window``. A wait within core's bound of
30 s is waited out, a longer one is refused with ``RateLimitError`` before anything is
sent. ``classify`` still maps the 403 itself. A request sent with ``auth=None``, a
reference file or a public operation, is neither held back nor read: core's policy skips
it, since it spends no quota.
"""

CACHE_LIFETIMES: dict[str, float | None] = {
    "/files/v1/app/reference/": None,
    "/data/v1/": 300.0,
    "/tools/v1/": 300.0,
}
"""How long the cache keeps an answer, by the longest path prefix it starts with.

The reference files change rarely (``docs/upstream/FETCHED.md`` gives the Last-Modified
of ``ListofReferences.json``) and the classification files are large (``HS.json`` is about
2 MB, 8,262 codes), so a file is fetched once per process. A keyed answer under
``data/v1`` or ``tools/v1`` is kept for core's 300 s, so a repeated call spends no call of
the daily 500 (sdk-core ADR-0061, decision 11). A body above core's ``cache_max_bytes`` of
8 MiB passes unstored, and no MCP tool is paged for that reason (``tasks.MCP_CAPS``). The
public operations under ``public/v1`` match no prefix and stay out, so a release calendar
always comes from upstream. Only HTTP 200 answers are kept.
"""


async def _before_request(request: httpx.Request) -> None:
    """``policy``'s hook before each look at ``answer_gap``, until the call has its turn.

    The policy is asked again after each wait for the gap, since an answer that ended meanwhile
    can say that the quota is spent. It comes before the look, since its pause can outlast the
    gap, and a call that it refuses sends nothing and takes no turn. Core runs this hook once a
    call, before its limiter waits, so neither a retry nor a call that the limiter holds back
    beside one is asked again.
    """
    await policy.before_request(request)
    while (wait := answer_gap.turn(request)) > 0:
        await answer_gap.sleep(wait)
        await policy.before_request(request)


def _observe(response: httpx.Response) -> None:
    """Date the answer's end for ``answer_gap``, then ``policy``'s hook, which reads it."""
    answer_gap.observe(response)
    policy.observe(response)


# The hooks of policy.install(config), each composed with answer_gap's: install replaces the
# hooks that a config has, so a source with hooks of its own composes them itself.
config = ClientConfig(
    source=SOURCE,
    version=__version__,
    base_url=BASE_URL,
    read_timeout=READ_TIMEOUT,
    retry=RETRY,
    rate_limit=RATE_LIMIT,
    # 64 entries: every file ListofReferences.json lists, and room for the keyed reads.
    cache=MemoryCache(lifetimes=CACHE_LIFETIMES, maxsize=64),
    classify=classify,
    before_request=_before_request,
    observe=_observe,
)
# The key is read from the environment on the first request, never at import. The
# reference files under files/v1/app/reference/ are public: the Help Center links them
# without a key and scripts/refresh_upstream.py fetches them without one. api.reference
# passes auth=None, so a reference refresh never sends the key or spends quota; it takes
# the pace alone, RATE_LIMIT's and answer_gap's, and a spent key quota does not hold it back,
# since policy skips a request sent with auth=None. The public operations under public/v1
# (getComtradeReleases, getWorldShare), where public.json's security makes a key optional
# and its info says "No subscription key required", pass auth=None the same way and take
# the pace alone.
auth = KeyAuth(API_KEY_ENV, location="header", name="Ocp-Apim-Subscription-Key", source=SOURCE)
client = AsyncClient(config, auth=auth)

__all__ = [
    "API_KEY_ENV",
    "BASE_URL",
    "CACHE_LIFETIMES",
    "ENV_VARS",
    "PREVIEW_GAP",
    "RATE_LIMIT",
    "READ_TIMEOUT",
    "RETRY",
    "SOURCE",
    "AnswerGap",
    "answer_gap",
    "auth",
    "classify",
    "client",
    "config",
    "policy",
]
