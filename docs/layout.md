# Layout

The files that every source of the family holds are laid out once, in the tree of
sdk-template's README,
[What gets generated](https://github.com/xippios/sdk-template/blob/main/README.md#what-gets-generated).
This file holds what `xippios-comtrade` adds to that tree, a module, a task file, a
script or a test of its own, each with what it holds, and the change that adds one updates it.

The import path is `xippios.comtrade` (sdk-core ADR-0006); `src/xippios/` is a
namespace package.
Where the API's operation ids repeat across its services, `api/` keeps one module per service
instead, named after the service, and this file says so (conventions §2): `api/public.py`
holds the Public product's keyless twins of four `data/v1` operations, whose names from
their paths repeat those of the keyed wrappers, and their fixtures stand under
`public_<wrapper>/`.

```
src/xippios/comtrade/
  _client.py       also the daily quota's policy, CACHE_LIFETIMES, the cache's lifetime of
                   each path prefix, READ_TIMEOUT, the one read timeout of 180 s, AnswerGap,
                   the wait from the end of an answer to the next call, PREVIEW_GAP, the longer
                   one from the answer of public/v1/preview or public/v1/previewTariffline to
                   the next call to either, and RETRY, whose first delay is at least the wait
                   after any answer
  errors.py        RECORD_LIMIT, MAX_PERIODS, NARROW, what closes core's QueryTooLarge after
                   get_data's count, over_mcp, which names a task's MCP tool in a refusal, and
                   SERIES, core's Ceiling of get_data's periods, 120 and MCP_SERIES_PERIODS on
                   the MCP server, whose two hooks for --split-periods tasks.py declares; no
                   error class of its own
  codes.py         the packaged lists that name a code, each declared once, PackagedList.codes:
                   REPORTERS, PARTNERS and the lists of the rows' customs, transport, supply,
                   quantity unit and frequency codes, which models.py marks with NamedBy and
                   params.py checks with core's check; FLOW_CODES, named by upstream's words
                   and MIF and XIF by their own code; and for the check alone TYPE_CODES,
                   CL_CODES, AGGREGATE_BY, BREAKDOWN_MODES and CATEGORIES, each code named by
                   its own text
  api/             one module per operation, named after it, or after its path where the
                   operationId is opaque: get (get and get_count_only, data/v1/get),
                   get_da, get_metadata, get_live_update, get_tariffline, get_da_tariffline,
                   get_suv, get_trade_matrix, get_mbs, get_trade_balance, get_bilateral_data,
                   get_comtrade_releases, get_world_share, preview, preview_tariffline;
                   public, the service module of the twins get_metadata, get_da,
                   get_da_tariffline and get_mbs of public/v1; reference, the public reference
                   files; _query, the query strings in upstream's spelling
  params.py        also PACKAGED_TABLES, CL_CODES_FROM_SPEC, TOOLS_FLOW_CODES,
                   SUV_FLOW_CODES, RECENT and classification_files(); what the spec lists for
                   the trade matrix, TRADE_MATRIX_FREQ_CODE, TRADE_MATRIX_CL_CODE and
                   TRADE_MATRIX_FLOW_CODES, and for the MBS series, MBS_SERIES_TYPES,
                   MBS_PERIOD_TYPES and MBS_TABLE_TYPES; what the recordings of
                   scripts/record_values.py settle: UNANSWERED_FREQUENCIES, UNANSWERED_CL_CODES,
                   UNANSWERED_TARIFFLINE_CL_CODES, UNANSWERED_PERIODS, TOOLS_CL_CODES,
                   WORLD_SHARE_CUT and FILTERING_MOS_CODES; EVERY_CMD_CODE,
                   the ALL that validate_get alone takes; Codes and TextCodes, one code or a
                   list of them, and joined(), which sends a list as UN Comtrade's
                   comma-separated text; calls_of(), get_data's periods in calls of 12;
                   and the checks run before a call, each refusing the first problem:
                   validate_get(), validate_datasets(), validate_tariffline(),
                   validate_suv(), which takes years and the flows of SUV_FLOW_CODES,
                   validate_trade_matrix(), which takes years and what the spec lists,
                   validate_mbs(), of both getMBS, which takes what their specs list or word,
                   validate_preview(), which takes PREVIEW_PER_CALL periods and product
                   codes, validate_trade_balance(),
                   validate_bilateral_data(), validate_world_share(),
                   validate_classification_file(), validate_code_list() and
                   validate_reference_category(); then file_cmd_codes(), the product
                   codes that a classification file judges, and check_cmd_codes(), which
                   refuses the first that the file a task fetched lacks
  reference/       ten lists named after the parameter, <param>.json, and five tables named
                   after upstream's file: Reporters, partnerAreas, country_area_code_iso,
                   TradeDataItems and ListofReferences; the package holds no enums.py
scripts/
  record_values.py what upstream answers where no recording shows it, to a value the package
                   accepts, on an operation that no wrapper serves yet or to one request
                   straight after another: now public/v1/preview and
                   public/v1/previewTariffline, without the key, in five pairs, each after the
                   other and after itself; each request sent once through the package's client,
                   never retried, the client's own gap, PACE or WINDOW after the answer before
                   it, its cap in the code, each answer, a 429 without the key among them, kept
                   as a recording with a row of its manifest, which gives the seconds between
                   two answers
tests/
  fixtures/        recorded exchanges, <wrapper>/<case>.json, one directory per wrapper and
                   reference/ for the reference files, never hand-written
  test_get_suv.py  get_suv and its wrapper, offline, on the three recordings of
                   data/v1/getSUV: the rows, their names and their model against the spec,
                   what is sent, the month and the flow answered with no row and refused
                   before the call, the other refusals, the product codes against their
                   file and the note of an answer that may be cut
  test_get_trade_matrix.py  get_trade_matrix and its wrapper, offline, on the two recordings
                   of data/v1/getTradeMatrix, each beside the recording of data/v1/get for the
                   same query: the rows alike in TM, and in HS, which the task refuses before
                   the call, the schema that the spec gives both, what is sent, the other
                   refusals and the note of an answer that may be cut
  test_get_mbs.py  get_mbs, get_mbs_preview and their wrappers, offline, on the three recordings
                   of data/v1/getMBS and the three of public/v1/getMBS: the rows of both
                   tables and their model against the specs, the keyless answers beside the
                   keyed ones, the query without series_type on both, what is sent, the
                   refusals and the note of an answer that may be cut
  test_scripts.py  the reference script's declaration, offline: its lists, its provenance
                   rows against the committed ones, the spec's lists, the reading of
                   Frequency.json, its cut to the spec's frequencies, the note of a list both
                   cut and reconciled, each value written against the row served, its stops
                   before a write, and that it sends no key
  test_refresh_upstream.py  the snapshot script's declaration and hooks, offline: its
                   pages, the five OpenAPI files against the committed ones, the statements
                   of the attribution against the kept articles and the documentation
                   page's footer, the four pages that it does not fetch, each with the
                   link or the kept file its reason names, each row's note and an
                   article's Markdown
  test_record_values.py  the recording script, offline, answered from memory by the
                   package's recordings on a clock of the test's own: its cap, its order, its
                   requests as the wrappers of the two previews send them, none a recording's,
                   the wait before each, its stops at its cap, on a 429 or a 401 to the key,
                   the quota's 403, a 5xx it does not probe and a transport failure, and what
                   it keeps of each answer, a 429 or a 401 without the key, an empty one, a
                   refusal, the 500 it probes and a 403 that names no quota among them; and
                   the client's gap and the script's pace, against a slow server on this
                   machine
  test_observed.py docs/upstream/OBSERVED.md as committed: each note's probe, operation
                   and sample, the dates of its samples, that the package's own text
                   dates no answer outside it, and that the copier answers name the
                   documentation's new address and the package's own text not its old
                   host
  test_client.py   the pace of _client.py on a clock of the test's own, offline: the gap
                   after a slow answer, with the key and without, the longer one between two
                   previews, which no other operation keeps, a retry's after a 429 and after
                   a time-out, that of calls made at once, and the refusal of a call that
                   waits it out while the daily quota is spent; tests/conftest.py
                   switches the package's gap and backoff off in every offline test that is
                   not marked rate_limited
docs/
  upstream/        also apidocs/, the five OpenAPI files of the API products; help/, the
                   Help Center articles in Markdown; reference/, ListofReferences.json and
                   TradeDataItems.json; OBSERVED.md, written by hand, what UN Comtrade was
                   seen to answer beyond them, each note with its probe
```
