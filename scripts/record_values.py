"""Record what UN Comtrade answers to the values the package accepts, each request once.

The package accepts values that no recording shows upstream answering with rows, and offers
variants that no recording covers. One run asks each once and keeps its answer as a fixture,
``REQUESTS`` in this order, none of them a request that a recording under ``tests/fixtures/``
answers already. The requests that earlier runs recorded are answered there and left the
list; ``REQUESTS`` holds those of the last run, answered by their own recordings, until a
next run replaces them:

- 8 with the key, a month with ``freqCode=A`` and a year with ``freqCode=M`` for Switzerland
  on each operation behind the tasks of https://github.com/xippios/sdk-comtrade/issues/31
  that ``data/v1/get`` and ``public/v1/getWorldShare`` do not answer for: ``data/v1/getDa``,
  ``data/v1/getMetadata``, ``tools/v1/getTradeBalance`` and ``tools/v1/getBilateralData``,
  each the query of its recording of Switzerland's 2023 with the period and the frequency
  changed. An answer with data shows that the operation takes the pair, and one without data
  that the package refuses it before the call.

That is ``LIMIT``, 8 requests: ``KEYED``, 8, with the key in ``COMTRADE_API_KEY``, which the
run checks by name before it starts and never reads, and ``KEYLESS``, 0, without it. Each is
sent by core's ``send_once`` through this package's client and its quota policy: once, never
retried, never answered from the cache and never stored in it (sdk-core ADR-0066, decision
3). So a run makes at most 8 attempts, all keyed. Each query is built as the package's
wrappers build it, by their ``UPSTREAM_NAMES``.

The client spaces the starts of its requests 1.5 s apart, which leaves a request that
follows a slow answer closer to it: an HTTP 429 was stored 0.26 s after the slow HTTP 500
before it. So the run also waits ``PACE``, the client's 1.5 s, after each answer before it
sends the next request.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in
``manifest.tsv``: its number, the issue it answers, the fixture, whether the key was sent,
the status, the content type, the bytes, upstream's ``count``, the rows of ``data`` and the
time it was recorded. The run stops after the answer that ends it, which it keeps: HTTP 429,
HTTP 401, an HTTP 403 that names the quota, or a 5xx, but the HTTP 500 that a request
probes (``Request.probes_500``), the answer that a value tried again drew before; no request
of this run probes it. It stops at a failure in transit, at an answer it cannot keep and at
``LIMIT``, and is not sent again: a folder that holds a manifest is refused. An empty answer
and a refusal are answers, kept, and the run goes on. Run from the repository root, with the
key in the environment::

    uv run python scripts/record_values.py --keep .local/record-values
"""

import argparse
import dataclasses
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
from xippios.core import XippiosError
from xippios.core.testing import fixture_from_response, fixture_path, send_once, write_fixture

from xippios.comtrade._client import API_KEY_ENV, BASE_URL, RATE_LIMIT, client
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.api.get_bilateral_data import ENDPOINT as BILATERAL
from xippios.comtrade.api.get_bilateral_data import UPSTREAM_NAMES as BILATERAL_NAMES
from xippios.comtrade.api.get_da import ENDPOINT as GET_DA
from xippios.comtrade.api.get_da import UPSTREAM_NAMES as GET_DA_NAMES
from xippios.comtrade.api.get_metadata import ENDPOINT as GET_METADATA
from xippios.comtrade.api.get_metadata import UPSTREAM_NAMES as GET_METADATA_NAMES
from xippios.comtrade.api.get_trade_balance import ENDPOINT as TRADE_BALANCE
from xippios.comtrade.api.get_trade_balance import UPSTREAM_NAMES as TRADE_BALANCE_NAMES


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 31.
        wrapper: The fixture's directory, its operation's wrapper (conventions §10), e.g.
            ``"get_da"``.
        case: The fixture's name, e.g. ``"ch_freq_code_a_period_202301"``.
        path: The request's path, e.g. ``"/data/v1/getDa/C/A/HS"``.
        params: Its query, in upstream's spelling and order.
        keyed: Whether the key is sent; the public operations go without it.
        settles: What its answer settles.
        probes_500: Whether HTTP 500 is an answer it probes, one that answered its value or
            its breadth before: that answer is kept and the run goes on; another 5xx ends
            the run.
    """

    issue: int
    wrapper: str
    case: str
    path: str
    params: dict[str, str]
    keyed: bool
    settles: str
    probes_500: bool = False


def _request(wrapper: str, case: str, path: str, names: dict[str, str], **query: Any) -> Request:
    """A keyed request of #31 on ``path``, its query spelled by the wrapper's ``names``."""
    return Request(
        31, wrapper, case, path, upstream_query(names, **query), True,
        f"whether {path.split('/')[3]} answers {query['period']} with freqCode "
        f"{path.split('/')[-2]} with data",
    )  # fmt: skip


CH = {"reporter_code": "757"}
"""Switzerland, the reporter of every request."""

TOOLS_CH_WORLD = {**CH, "partner_code": "0", "cmd_code": "TOTAL", "breakdown_mode": "classic"}
"""Switzerland and the World, all goods, the total row: the query of the recorded
``getTradeBalance`` answer of 2023 (``ch_world_2023_include_desc_breakdown_mode_classic``)."""

TOOLS_CH_US = {**CH, "partner_code": "842", "cmd_code": "TOTAL", "flow_code": "X"}
"""Switzerland's exports to the USA, all goods: the query of the recorded ``getBilateralData``
answer of 2023 (``ch_us_exports_2023``)."""

PAIRS = (("A", "202301", "a_period_202301"), ("M", "2023", "m_period_2023"))
"""The frequency, the period that does not match it and the fixture's words for them."""

OPERATIONS = (
    ("get_da", "ch", GET_DA, GET_DA_NAMES, CH),
    ("get_metadata", "ch", GET_METADATA, GET_METADATA_NAMES, CH),
    ("get_trade_balance", "ch_world", TRADE_BALANCE, TRADE_BALANCE_NAMES, TOOLS_CH_WORLD),
    ("get_bilateral_data", "ch_us_exports", BILATERAL, BILATERAL_NAMES, TOOLS_CH_US),
)
"""Each operation asked: its wrapper, the fixture's word for the query, its endpoint, its
``UPSTREAM_NAMES`` and the query without the period."""

REQUESTS: tuple[Request, ...] = tuple(
    _request(
        wrapper, f"{word}_freq_code_{pair}", f"/{endpoint}/C/{freq_code}/HS", names,
        **query, period=period,
    )
    for wrapper, word, endpoint, names, query in OPERATIONS
    for freq_code, period, pair in PAIRS
)  # fmt: skip
"""Each request of a run, in the order it is sent: by operation, ``A`` with a month first."""

LIMIT = 8
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 8
"""The requests that send the key: all of them."""

KEYLESS = 0
"""The requests without the key: none, since each operation asked takes the key."""

PACE = 60 / RATE_LIMIT.per_minute
"""The seconds the run waits after an answer before its next request: the client's 1.5 s,
which its limiter counts from the start of the request before."""


class Stop(Exception):
    """The run ends here: its limit, or an answer after which no request is sent."""


@dataclasses.dataclass(frozen=True)
class Outcome:
    """What one answer holds, as a line and a manifest row show it.

    Attributes:
        status: Its HTTP status.
        count: Upstream's ``count``, where the body holds one.
        rows: The rows of ``data``, where it is a list.
        detail: Upstream's message where it refused or failed, at most ``DETAIL`` characters.
    """

    status: int
    count: int | None
    rows: int | None
    detail: str


DETAIL = 160
"""The most characters of upstream's message a line shows."""


def _message(body: object) -> str:
    """Upstream's message in a body: ``error``, its own ``error``, or the gateway's ``message``."""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        error = error.get("error")
    text = error if isinstance(error, str) and error else body.get("message")
    text = text if isinstance(text, str) else ""
    details = body.get("details")
    notes = [
        str(item.get("errorMessage") or item.get("ErrorMessage"))
        for item in (details if isinstance(details, list) else [])
        if isinstance(item, dict) and (item.get("errorMessage") or item.get("ErrorMessage"))
    ]
    words = f"{text} ({'; '.join(notes)})" if notes else text
    return " ".join(words.split())[:DETAIL]


def outcome_of(response: httpx.Response) -> Outcome:
    """The status, ``count``, the rows of ``data`` and upstream's message of one answer."""
    try:
        body: object = response.json()
    except ValueError:
        body = None
    count = body.get("count") if isinstance(body, dict) else None
    data = body.get("data") if isinstance(body, dict) else None
    return Outcome(
        status=response.status_code,
        count=count if isinstance(count, int) and not isinstance(count, bool) else None,
        rows=len(data) if isinstance(data, list) else None,
        detail=_message(body),
    )


def ends_the_run(request: Request, response: httpx.Response) -> str | None:
    """Why no request follows this answer, or ``None``: the stops of the module's docstring."""
    status = response.status_code
    if status == 429:
        return "HTTP 429, upstream's refusal of the pace"
    if status == 401:
        return "HTTP 401, the key refused"
    if status == 403 and "quota" in response.text.lower():
        return "HTTP 403 naming the quota"
    if status >= 500 and not (status == 500 and request.probes_500):
        return f"HTTP {status}, a server error that this request does not probe"
    return None


def say(line: str) -> None:
    """Print the line at once, so that a run that stops leaves what it recorded."""
    print(line, flush=True)  # noqa: T201


class Run:
    """One networked run: its folder, and the requests it has sent.

    Attributes:
        directory: Where each answer is written as it arrives.
        sent: The requests sent so far.
        keyed: The requests sent so far with the key.
        answered: When the last answer came back, by ``time.monotonic``, or ``None``.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.sent = 0
        self.keyed = 0
        self.answered: float | None = None

    def send(self, request: Request) -> Outcome:
        """Send ``request`` once, keep its answer as its fixture, and read it.

        The limit is checked before the request, which waits ``PACE`` after the answer before
        it, and the answer is kept before it is read, so that one the run stops at stays on
        disk.

        Raises:
            Stop: The limit is reached, or the answer ends the run.
            XippiosError: The client refused the request before sending it, or it failed in
                transit.
            ValueError: An answer ``send_once`` or core's fixture refuses after the request:
                a body over core's bound, a 1xx or 3xx status, a binary body or a secret.
        """
        if self.sent >= LIMIT:
            raise Stop(f"the limit of {LIMIT} requests, {self.sent} sent")
        keyless: dict[str, Any] = {} if request.keyed else {"auth": None}
        if self.answered is not None:
            time.sleep(max(0.0, self.answered + PACE - time.monotonic()))
        self.sent += 1
        self.keyed += request.keyed
        try:
            response = send_once(client, request.path, params=request.params, **keyless)
        finally:
            self.answered = time.monotonic()
        target = fixture_path(self.directory, request.wrapper, request.case)
        kept = write_fixture(fixture_from_response(response), target)
        outcome = outcome_of(response)
        row = (
            self.sent,
            f"#{request.issue}",
            f"{request.wrapper}/{request.case}.json",
            "key" if request.keyed else "no key",
            outcome.status,
            response.headers.get("content-type", "") or "-",
            len(response.content),
            "-" if outcome.count is None else outcome.count,
            "-" if outcome.rows is None else outcome.rows,
            kept.recorded_at,
        )
        with (self.directory / "manifest.tsv").open("a", encoding="utf-8") as manifest:
            manifest.write("\t".join(str(value) for value in row) + "\n")
        counted = "" if outcome.count is None else f", count {outcome.count}"
        rows = "" if outcome.rows is None else f", {outcome.rows} rows"
        detail = f": {outcome.detail}" if outcome.detail and outcome.status != 200 else ""
        say(
            f"{self.sent}/{LIMIT} #{request.issue} {request.wrapper}/{request.case}: "
            f"HTTP {outcome.status}{counted}{rows}, {len(response.content):,} bytes{detail}"
        )
        reason = ends_the_run(request, response)
        if reason is not None:
            raise Stop(reason)
        return outcome


def main(argv: Sequence[str] | None = None) -> int:
    """Run once, keeping every answer in the folder ``--keep`` names; a line each."""
    parser = argparse.ArgumentParser(
        description="Record what UN Comtrade answers to the values the package accepts."
    )
    parser.add_argument(
        "--keep", type=Path, required=True, help="run once, keeping every answer in this folder"
    )
    args = parser.parse_args(argv)
    if API_KEY_ENV not in os.environ:
        raise SystemExit(f"{API_KEY_ENV} is not set; nothing was sent")
    args.keep.mkdir(parents=True, exist_ok=True)
    try:
        (args.keep / "manifest.tsv").touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"{args.keep} holds a run already; nothing was sent") from None
    say(
        f"sending at most {LIMIT} requests to {BASE_URL} through xippios-comtrade's client, "
        f"each once: {KEYED} with the key, {KEYLESS} without; {LIMIT} attempts at most"
    )
    run = Run(args.keep)
    try:
        for request in REQUESTS:
            run.send(request)
    except (Stop, XippiosError, ValueError) as error:
        say(
            f"stopped after {run.sent} requests, {run.keyed} with the key: "
            f"{type(error).__name__}: {error}"
        )
        return 1
    say(f"sent {run.sent} requests, {run.keyed} with the key")
    return 0


if __name__ == "__main__":
    sys.exit(main())
