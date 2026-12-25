"""Record what UN Comtrade answers where no recording shows it, each request once.

One run asks each request of ``REQUESTS`` once, in this order, and keeps its answer as a fixture,
none of them a request that a recording under ``tests/fixtures/`` answers already. ``REQUESTS``
holds one run's, which its own recordings answer once it ran, until a next run replaces them.
These show what UN Comtrade answers to one preview straight after another
(https://github.com/xippios/sdk-comtrade/issues/138): in the live tests
``public/v1/previewTariffline`` drew an HTTP 429 after ``public/v1/preview``, though the client
sent it 1.5 s after the end of that answer. They are five pairs, 10 requests:

- ``preview`` and then ``previewTariffline`` at the client's own gap, the case of the live tests.
- The same pair at ``PACE``.
- ``previewTariffline`` and then ``preview`` at the client's gap.
- ``preview`` after itself, and ``previewTariffline`` after itself, at the client's gap.

The run was sent while the client held every call back 1.5 s, and its answers stand in
``docs/upstream/OBSERVED.md``, "A preview 1.5 s after an answer of `preview` draws HTTP 429". By
them the client now holds a preview back 3 s after a preview (``_client.PREVIEW_GAP``), so the pairs
at the client's gap would ask at 3 s now, as the second one does.

Each request is the query of its preview's live test, which a recording answers for 2023, in a
year of its own from 2018 to 2022: one reporter, one partner, one period and one product code, so
each answer is small. That the gateway counts a request alike whatever its year is an assumption.

That is ``LIMIT``, 10 requests, ``KEYLESS``, all of them without the key and ``KEYED``, none, with
it. Each is sent by core's ``send_once`` through this package's client: once, never retried, never
answered from the cache and never stored in it (sdk-core ADR-0066, decision 3). So a run makes at
most 10 attempts, none of them a call of the key's daily quota. A run that sends the key checks
``COMTRADE_API_KEY`` by name before it starts and never reads it. This one needs none.

Each request waits from the end of the answer before it, as its ``after`` says:

- ``"gap"``: the run adds nothing, and the client's own ``answer_gap`` alone holds the request
  back, a preview after a preview 3 s by the client's clock, as it holds a caller's: ``send_once``
  passes the client's ``before_request`` and its ``observe`` as any request does (sdk-core
  ADR-0037, decision 6).
- ``"pace"``: ``PACE``, 3 s, and no sooner than the client's own gap lets it go.
- ``"window"``: ``WINDOW``, 90 s, before the first request of a pair, so that no pair is refused
  for what the one before it spent.

The first request of a run waits for nothing, so start one no sooner than ``WINDOW`` after any
other request to UN Comtrade from the same address. The waits alone take a little over six
minutes.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in ``manifest.tsv``:

- its number, the issue it answers, the fixture and whether the key was sent;
- the status, the content type, the bytes, upstream's ``count`` and the rows of ``data``;
- the time it was recorded, by the machine's date;
- the wait that its request's ``after`` names, in seconds: ``PACE``, ``WINDOW`` or the client's
  gap. It is the wait asked for and no measured time: the client counts its gap by
  ``time.monotonic``, so where that clock runs slow the request left later than this says;
- the seconds from the end of the answer before it to the end of its own, by ``now``: the one
  measured time between two answers. The times they were recorded at give none, since a
  correction of the machine's date can fall between two of those.

An answer is kept whole up to core's bound of 32 MiB, and its line gives its bytes: one whose file
passes the 256 KiB that CI takes stays in the folder and is no fixture.

The run stops after the answer that ends it, which it keeps: an HTTP 429 or an HTTP 401 to a
request sent with the key, an HTTP 403 that names the quota, or a 5xx, but an HTTP 500 to a
request that probes it (``Request.probes_500``), which none of this run's does. It stops at a
failure in transit, at an answer it cannot keep and at ``LIMIT``, and is not sent again: a folder
that holds a manifest is refused. An empty answer and a refusal are answers, kept, and the run
goes on, and so are an HTTP 403 that names no quota and an HTTP 401 or 403 to a request sent
without the key, which says that its operation needs one. An HTTP 429 to a request sent without
the key is the answer that the pairs are asked for: it is kept with its headers, ``Retry-After``
among them, and its body, and the run goes on to the next request at that one's wait. A run that
met no stop ends with ``sent 10 requests`` and returns 0, a refusal among its answers or not, so
the status of each is read from the manifest.

Run from the repository root::

    uv run python scripts/record_values.py --keep .local/record-values
"""

import argparse
import dataclasses
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import httpx
from xippios.core import XippiosError
from xippios.core.testing import fixture_from_response, fixture_path, send_once, write_fixture

from xippios.comtrade import _client
from xippios.comtrade._client import API_KEY_ENV, BASE_URL, client
from xippios.comtrade.api.preview import ENDPOINT as PREVIEW
from xippios.comtrade.api.preview_tariffline import ENDPOINT as PREVIEW_TARIFFLINE

After = Literal["gap", "pace", "window"]
"""What holds a request back from the end of the answer before it: the client's own gap alone,
``PACE`` or ``WINDOW``."""


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 138.
        wrapper: The fixture's directory, the wrapper of its operation or the name that its
            wrapper takes (conventions §10), e.g. ``"preview"``, or ``"public_get_mbs"`` for
            a wrapper of ``api/public.py``.
        case: The fixture's name, e.g. ``"ch_exports_2022"``.
        path: The request's path, e.g. ``"/public/v1/preview/C/A/HS"``.
        params: Its query, in upstream's spelling and order.
        keyed: Whether the key is sent; the public operations go without it.
        settles: What its answer settles.
        probes_500: Whether HTTP 500 is an answer it probes, one that answered its value or
            its breadth before, or that an operation never recorded may give: that answer is
            kept and the run goes on; another 5xx ends the run.
        after: What it waits for after the end of the answer before it, e.g. ``"gap"``.
    """

    issue: int
    wrapper: str
    case: str
    path: str
    params: dict[str, str]
    keyed: bool
    settles: str
    probes_500: bool = False
    after: After = "pace"


def _preview(year: str, case: str, after: After, settles: str) -> Request:
    """The data preview of Switzerland's exports to the World in ``year``, their total row."""
    return Request(
        138, "preview", f"ch_exports_{year}{case}", f"/{PREVIEW}/C/A/HS",
        {
            "reporterCode": "757", "period": year, "partnerCode": "0", "cmdCode": "TOTAL",
            "flowCode": "X",
        },
        False, settles, after=after,
    )  # fmt: skip


def _preview_tariffline(year: str, case: str, after: After, settles: str) -> Request:
    """The tariff-line preview of Switzerland's coffee imports from Brazil in ``year``.

    The product is ``090111``, 47 rows and 30 KB in 2023.
    """
    return Request(
        138, "preview_tariffline", f"ch_coffee_imports_from_brazil_{year}{case}",
        f"/{PREVIEW_TARIFFLINE}/C/A/HS",
        {
            "reporterCode": "757", "period": year, "partnerCode": "76", "cmdCode": "090111",
            "flowCode": "M",
        },
        False, settles, after=after,
    )  # fmt: skip


FIRST = "the answer that the pair's second request follows"

REQUESTS: tuple[Request, ...] = (
    _preview("2022", "", "window", FIRST),
    _preview_tariffline(
        "2022", "_after_preview", "gap",
        "how previewTariffline refuses a request at the client's gap after preview",
    ),
    _preview("2021", "", "window", FIRST),
    _preview_tariffline(
        "2021", "_after_preview_at_pace", "pace",
        "whether previewTariffline answers at PACE after preview",
    ),
    _preview_tariffline("2020", "", "window", FIRST),
    _preview(
        "2020", "_after_preview_tariffline", "gap",
        "whether preview answers at the client's gap after previewTariffline",
    ),
    _preview("2019", "", "window", FIRST),
    _preview(
        "2018", "_after_preview", "gap", "whether preview answers at the client's gap after itself"
    ),
    _preview_tariffline("2019", "", "window", FIRST),
    _preview_tariffline(
        "2018", "_after_preview_tariffline", "gap",
        "whether previewTariffline answers at the client's gap after itself",
    ),
)  # fmt: skip
"""Each request of a run, in its order: five pairs, the first request of each after ``WINDOW``.
The case of the live tests comes first and its pace second, so that a run which stops early has
kept what the refusal is mended by."""

LIMIT = 10
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 0
"""The requests that send the key: none, since both previews are of the Public product."""

KEYLESS = 10
"""The requests without the key: those of the Public product, ``public/v1``."""

PACE = 3.0
"""The seconds from the end of an answer to a request that waits for ``"pace"``, more than the
2.0 s apart at which none of ten calls drew an HTTP 429 (``docs/upstream/OBSERVED.md``, "Calls
spaced 1.0 s apart draw HTTP 429"). The recordings of both previews for 2023 were made at it, one
after the other."""

WINDOW = 90.0
"""The seconds from the end of an answer to the first request of a pair, so that no pair is
refused for what the one before it spent.

Nothing says how long the gateway counts one preview against the other, so this is an assumption.
The largest count that its headers name, on the answers to the key, is 60 calls,
``x-ratelimit-operation-limit``, a minute's at the 1 call per second that the Help Center gives, and
its one-second window refused calls 1.5 s apart (``docs/upstream/OBSERVED.md``, "Calls spaced
1.0 s apart draw HTTP 429"). So the run waits a minute and half as much again."""


NAP = 0.125
"""The most seconds of one ``time.sleep``, whose clock can run slow: a long one would overrun."""


def now() -> float:
    """The seconds by the machine's raw clock, which nothing sets or adjusts.

    ``time.monotonic``, which the client's gap and ``time.sleep`` keep, is never set back, but its
    rate is adjusted while the machine corrects its date: it was seen to run 8% slow, 120 s to the
    raw clock's 131 s. Linux and macOS have the raw clock.
    """
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


def wait_of(request: Request) -> float:
    """The wait that ``request.after`` names, in seconds from the end of the answer before it.

    It is the wait asked for, by the client's clock for ``"gap"``, and no measured time. Each
    request of this run at ``"gap"`` is a preview that follows a preview.
    """
    waits: dict[After, float] = {
        "gap": _client.answer_gap.preview_seconds, "pace": PACE, "window": WINDOW,
    }  # fmt: skip
    return waits[request.after]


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
    if status == 429 and request.keyed:
        return "HTTP 429, upstream's refusal of the pace"
    if status == 401 and request.keyed:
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
        answered: When the last answer came back, by ``now``, or ``None``.
    """

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.sent = 0
        self.keyed = 0
        self.answered: float | None = None

    def send(self, request: Request) -> Outcome:
        """Send ``request`` once, keep its answer as its fixture, and read it.

        The limit is checked before the request, which waits as its ``after`` says from the
        answer before it: ``PACE`` and ``WINDOW`` here, the client's gap in the client. The
        answer is kept before it is read, so that one the run stops at stays on disk.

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
        wait, before = wait_of(request), self.answered
        if before is not None and request.after != "gap":
            while (left := before + wait - now()) > 0:
                time.sleep(min(left, NAP))
        self.sent += 1
        self.keyed += request.keyed
        try:
            response = send_once(client, request.path, params=request.params, **keyless)
        finally:
            self.answered = now()
        target = fixture_path(self.directory, request.wrapper, request.case)
        kept = write_fixture(fixture_from_response(response), target)
        outcome = outcome_of(response)
        since = None if before is None else self.answered - before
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
            "-" if since is None else wait,
            "-" if since is None else f"{since:.3f}",
        )
        with (self.directory / "manifest.tsv").open("a", encoding="utf-8") as manifest:
            manifest.write("\t".join(str(value) for value in row) + "\n")
        counted = "" if outcome.count is None else f", count {outcome.count}"
        rows = "" if outcome.rows is None else f", {outcome.rows} rows"
        apart = "" if since is None else f", {since:.3f} s after the answer before it"
        detail = f": {outcome.detail}" if outcome.detail and outcome.status != 200 else ""
        say(
            f"{self.sent}/{LIMIT} #{request.issue} {request.wrapper}/{request.case}: "
            f"HTTP {outcome.status}{counted}{rows}, {len(response.content):,} bytes{apart}{detail}"
        )
        reason = ends_the_run(request, response)
        if reason is not None:
            raise Stop(reason)
        return outcome


def main(argv: Sequence[str] | None = None) -> int:
    """Run once, keeping every answer in the folder ``--keep`` names; a line each."""
    parser = argparse.ArgumentParser(
        description="Record what UN Comtrade answers where no recording shows it."
    )
    parser.add_argument(
        "--keep", type=Path, required=True, help="run once, keeping every answer in this folder"
    )
    args = parser.parse_args(argv)
    if KEYED and API_KEY_ENV not in os.environ:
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
