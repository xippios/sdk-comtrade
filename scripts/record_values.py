"""Record what UN Comtrade answers to the values the package accepts, each request once.

The package accepts values that no recording shows upstream answering with rows, and offers
variants that no recording covers. One run asks each once and keeps its answer as a fixture,
``REQUESTS`` in this order, none of them a request that a recording under ``tests/fixtures/``
answers already. The requests that earlier runs recorded are answered there and left the
list; ``REQUESTS`` holds those of the last run, answered by their own recordings, until a
next run replaces them:

- 4 with the key, the requests that ``get_data`` sends for Switzerland's exports to the World
  over the 14 years ``SERIES_YEARS``, all goods, the total row (``breakdownMode=classic``), of
  https://github.com/xippios/sdk-comtrade/issues/36: the counts of its two calls, the first
  12 years and the last 2, then the data of each, in the order the task sends them. The
  answers are the recordings that the task's replay over 14 years is served with.

That is ``LIMIT``, 4 requests: ``KEYED``, 4, with the key in ``COMTRADE_API_KEY``, which the
run checks by name before it starts and never reads, and ``KEYLESS``, 0, without it. Each is
sent by core's ``send_once`` through this package's client and its quota policy: once, never
retried, never answered from the cache and never stored in it (sdk-core ADR-0066, decision
3). So a run makes at most 4 attempts, all keyed. Each query is built as the package's
wrappers build it, by their ``UPSTREAM_NAMES``, a count with ``countOnly=true`` after them.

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
from xippios.comtrade.api.get import ENDPOINT as GET
from xippios.comtrade.api.get import UPSTREAM_NAMES as GET_NAMES
from xippios.comtrade.params import calls_of


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 36.
        wrapper: The fixture's directory, its operation's wrapper (conventions §10), e.g.
            ``"get"``.
        case: The fixture's name, e.g. ``"count_ch_exports_2010_to_2021_classic"``.
        path: The request's path, e.g. ``"/data/v1/get/C/A/HS"``.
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


CH_WORLD_EXPORTS = {
    "reporter_code": "757",
    "partner_code": "0",
    "cmd_code": "TOTAL",
    "flow_code": "X",
    "breakdown_mode": "classic",
}
"""Switzerland's exports to the World, all goods, the total row alone: one row a year, the
query of the recorded ``data/v1/get`` answer of 2023 (``ch_exports_2023_breakdown_mode_classic``)
without its period."""

SERIES_YEARS = tuple(str(year) for year in range(2010, 2024))
"""The 14 years of the series, 2010 to 2023: two calls, of 12 years and of 2."""


def _series_request(call: Sequence[str | int], *, count: bool) -> Request:
    """The keyed request of #36 that ``get_data`` sends for one call: its count, or its data."""
    years = f"{call[0]}_to_{call[-1]}"
    query = upstream_query(
        GET_NAMES, **CH_WORLD_EXPORTS, period=",".join(str(period) for period in call)
    )
    return Request(
        36,
        "get",
        f"count_ch_exports_{years}_classic" if count else f"ch_exports_{years}_classic",
        f"/{GET}/C/A/HS",
        {**query, "countOnly": "true"} if count else query,
        True,
        f"{'the count' if count else 'the data'} of {call[0]} to {call[-1]}, one call of "
        f"get_data over {len(SERIES_YEARS)} years",
    )


CALLS = calls_of(list(SERIES_YEARS))
"""The calls that ``get_data`` sends the 14 years in, as the package splits them."""

REQUESTS: tuple[Request, ...] = (
    *(_series_request(call, count=True) for call in CALLS),
    *(_series_request(call, count=False) for call in CALLS),
)
"""Each request of a run, in the order ``get_data`` sends them: every count, then each data."""

LIMIT = 4
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 4
"""The requests that send the key: all of them."""

KEYLESS = 0
"""The requests without the key: none, since ``data/v1/get`` takes the key."""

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
