"""Record what UN Comtrade answers to the values the package accepts, each request once.

The package accepts values that no recording shows upstream answering with rows, and offers
variants that no recording covers. One run asks each once and keeps its answer as a fixture,
``REQUESTS`` in this order, none of them a request that a recording under ``tests/fixtures/``
answers already. The requests that earlier runs recorded are answered there and left the
list; ``REQUESTS`` holds those of the last run, answered by their own recordings, until a
next run replaces them:

- 5 without the key, one for each keyless operation of the Public product that no task
  wrapped before the run, each for a query that a keyed recording answers, so that the two
  can be compared:
  ``preview`` for Switzerland's 2023 exports to the World, all goods, and
  ``previewTariffline`` for its 2023 imports of ``090111`` from Brazil
  (https://github.com/xippios/sdk-comtrade/issues/23); the twins of ``getMetadata``,
  ``getDA`` and ``getDATariffline`` for Switzerland's 2023, which settle whether each honours
  ``reporterCode`` and ``period``, which the spec does not list
  (https://github.com/xippios/sdk-comtrade/issues/25).
- 1 without the key, the twin of ``getMetadata`` without a filter, the last, for its size:
  the answer stays in the folder and is no fixture where it passes the fixtures' cap.

That is ``LIMIT``, 6 requests: ``KEYED``, 0, with the key, and ``KEYLESS``, 6, without it. A run
that sends the key checks ``COMTRADE_API_KEY`` by name before it starts and never reads it;
this one does not need it. Each request is sent by core's ``send_once`` through this
package's client: once, never retried, never answered from the cache and never stored in it
(sdk-core ADR-0066, decision 3). So a run makes at most 6 attempts, none keyed. Each query
is built as the package's wrappers build it, by their ``UPSTREAM_NAMES``.

The client spaces the starts of its requests 1.5 s apart, which leaves a request that
follows a slow answer closer to it: an HTTP 429 was stored 0.26 s after the slow HTTP 500
before it. So the run also waits ``PACE``, 3 s, twice the client's spacing, after each
answer before it sends the next request.

``--keep DIR`` runs it once: each answer is written to DIR as it arrives, as the fixture
``<wrapper>/<case>.json`` that core's ``write_fixture`` lays out, so that a fixture the
package keeps is copied to ``tests/fixtures/`` as it stands, with its line in
``manifest.tsv``: its number, the issue it answers, the fixture, whether the key was sent,
the status, the content type, the bytes, upstream's ``count``, the rows of ``data`` and the
time it was recorded. The run stops after the answer that ends it, which it keeps: HTTP 429,
an HTTP 401 to a request sent with the key, an HTTP 403 that names the quota, or a 5xx, but
the HTTP 500 that a request probes (``Request.probes_500``), the answer that a value tried
again drew before; no request of this run probes it. It stops at a failure in transit, at an
answer it cannot keep and at ``LIMIT``, and is not sent again: a folder that holds a manifest
is refused. An empty answer and a refusal are answers, kept, and the run goes on, and so is an
HTTP 401 or 403 to a request sent without the key, which says that its operation needs one.
Run from the repository root; this run needs no key::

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
from xippios.comtrade.api import public
from xippios.comtrade.api._query import upstream_query
from xippios.comtrade.api.preview import ENDPOINT as PREVIEW
from xippios.comtrade.api.preview import UPSTREAM_NAMES as PREVIEW_NAMES
from xippios.comtrade.api.preview_tariffline import ENDPOINT as PREVIEW_TARIFFLINE
from xippios.comtrade.api.preview_tariffline import UPSTREAM_NAMES as PREVIEW_TARIFFLINE_NAMES


@dataclasses.dataclass(frozen=True)
class Request:
    """One request of a run and the fixture its answer is kept as.

    Attributes:
        issue: The public issue of sdk-comtrade whose question the answer settles, e.g. 23.
        wrapper: The fixture's directory, its operation's wrapper (conventions §10), e.g.
            ``"preview"``, or ``"public_get_metadata"`` for a wrapper of ``api/public.py``.
        case: The fixture's name, e.g. ``"ch_exports_2023"``.
        path: The request's path, e.g. ``"/public/v1/preview/C/A/HS"``.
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


CH_2023 = {"reporter_code": "757", "period": "2023"}
"""Switzerland's 2023, the query of the recorded keyed answers of ``getMetadata``, ``getDa``
and ``getDaTariffline``."""

CH_WORLD_EXPORTS = {**CH_2023, "partner_code": "0", "cmd_code": "TOTAL", "flow_code": "X"}
"""Switzerland's 2023 exports to the World, all goods, the query of the recorded
``data/v1/get`` answer ``ch_exports_2023``: one period and one product code, as a preview
takes them."""

CH_COFFEE_FROM_BRAZIL = {**CH_2023, "partner_code": "76", "cmd_code": "090111", "flow_code": "M"}
"""Switzerland's 2023 imports of ``090111`` from Brazil, the query of the recorded
``data/v1/getTariffline`` answer ``ch_coffee_imports_from_brazil_2023``."""


def _twin(wrapper: str, endpoint: str, case: str, query: dict[str, str], settles: str) -> Request:
    """A keyless request of a twin of ``api/public.py``, its fixtures under ``public_<wrapper>``."""
    return Request(
        25,
        f"public_{wrapper}",
        case,
        f"/{endpoint}/C/A/HS",
        upstream_query(public.UPSTREAM_NAMES, **query),
        False,
        settles,
    )


REQUESTS: tuple[Request, ...] = (
    Request(
        23,
        "preview",
        "ch_exports_2023",
        f"/{PREVIEW}/C/A/HS",
        upstream_query(PREVIEW_NAMES, **CH_WORLD_EXPORTS),
        False,
        "what preview answers without the key, beside data/v1/get's rows of the query",
    ),
    Request(
        23,
        "preview_tariffline",
        "ch_coffee_imports_from_brazil_2023",
        f"/{PREVIEW_TARIFFLINE}/C/A/HS",
        upstream_query(PREVIEW_TARIFFLINE_NAMES, **CH_COFFEE_FROM_BRAZIL),
        False,
        "what previewTariffline answers without the key, beside getTariffline's rows",
    ),
    _twin(
        "get_metadata", public.GET_METADATA, "ch_2023", CH_2023,
        "whether the twin of getMetadata honours reporterCode and period",
    ),
    _twin(
        "get_da", public.GET_DA, "ch_2023", CH_2023,
        "whether the twin of getDa honours reporterCode and period",
    ),
    _twin(
        "get_da_tariffline", public.GET_DA_TARIFFLINE, "ch_2023", CH_2023,
        "whether the twin of getDaTariffline honours reporterCode and period",
    ),
    _twin(
        "get_metadata", public.GET_METADATA, "every_reporter_every_period", {},
        "the size of getMetadata's answer without a filter",
    ),
)  # fmt: skip
"""Each request of a run, in its order: the five operations, then the unfiltered size."""

LIMIT = 6
"""The most requests a run sends, each once: ``REQUESTS``."""

KEYED = 0
"""The requests that send the key: none."""

KEYLESS = 6
"""The requests without the key: all of them, since the Public product needs none."""

PACE = 2 * 60 / RATE_LIMIT.per_minute
"""The seconds the run waits after an answer before its next request: 3 s, twice the
client's 1.5 s, which its limiter counts from the start of the request before."""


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
