# What UN Comtrade does but never documents

Notes, written by hand, on what UN Comtrade's API does that no file of this snapshot states
(sdk-core's conventions §3, sdk-core ADR-0028). The five OpenAPI files under `apidocs/` are
the reference for names and parameters, and the Help Center's articles under `help/` for the
limits of a key and the terms of the data. How the gateway applies those limits, the answers'
shapes, the empty answers, the refusals and the special values below come from the wire, and
`_client.py`, `models.py`, `params.py`, `tasks.py` and `tests/fixtures/` follow it.
`scripts/refresh_upstream.py` neither writes nor checks this file, and the `FETCHED.md` that
it writes lists the file in a row of its own.

Each note ends with its probe: the date, the operation by its path under
`https://comtradeapi.un.org`, as a task's `meta.endpoint` names it, and the sample. A sample
recorded as a fixture is named by its path under `tests/fixtures/`, whose `recorded_at` gives
the time of the request, and a packaged list by its file, whose `fetched` gives the time of its
fetch. A request that kept no answer is named in words beside a sample of its kind. The note on
the documentation's own address names the addresses requested and, in place of an operation and
a sample, the page they lead to with its row in `FETCHED.md`. The notes moved here on
2026-11-26 from `CLAUDE.md`, the docstrings of the wrappers and the modules, and the six tool
descriptions that 0.4.0 trimmed, and the last from
https://github.com/xippios/sdk-comtrade/issues/71; no request was sent to write them. The note
on `Q` in `Frequency.json` records what the reference refresh and one request sent without the
key answered on 2026-11-27.

## The key and the pace

### Calls spaced 1.0 s apart draw HTTP 429

The Help Center gives a free key one call a second, and the gateway's headers agree,
`x-ratelimit-limit: 1` and `x-ratelimit-operation-limit: 60`, but its one-second window is not
exact. Of 18 keyed calls spaced exactly 1.0 s apart, 9 drew HTTP 429 with
`{ "statusCode": 429, "message": "Rate limit is exceeded. Try again in 1 seconds." }` and
`Retry-After: 1`. Spaced 1.5 s apart, 2 of 39 drew one, and spaced 2.0 s apart none of 10.

Probe: 2026-10-23, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_rate_limited.json`, one of the nine refusals, and
`tests/fixtures/get/count_period_malformed.json`, which carries both headers. The other calls
of the three runs kept no answer.

### A request 0.26 s after a slow answer draws HTTP 429

The 1.5 s between the starts of two keyed calls does not keep the gateway's window when the
first answer is slow. A count answered HTTP 500 after most of that time, and the next count,
sent at its 1.5 s, drew HTTP 429 with the same body and `Retry-After: 1`: the two answers were
stored 0.26 s apart.

Probe: 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_cl_code_h0_ch_1995.json`, the slow answer, and
`tests/fixtures/get/count_cl_code_h1_ch_2000_rate_limited.json`, the refusal.

### A preview 1.5 s after an answer of `preview` draws HTTP 429

`public/v1/previewTariffline`, sent 1.5 s after the end of an answer of `public/v1/preview`, as
the client then held every call, drew HTTP 429 with `Retry-After: 2` and
`{ "statusCode": 429, "message": "Rate limit is exceeded. Try again in 2 seconds." }`, which ended
1.666 s after the answer before it. `public/v1/preview` sent so after itself drew the same header
and body, 1.662 s after. The clock that the client counts by ran slow on the machine of the run,
where its 1.5 s took about 1.64 s, so the two refusals hold for 1.5 s too.

Two runs of the live tests on the same day asked `preview` and then `previewTariffline` so with
the client's log on. The log of each shows the refusal, and the retry was answered
(https://github.com/xippios/sdk-comtrade/issues/138). Four more runs, one without the key, one
with it and two nightly ones of 0.5.0, each sent one request more than their tests name. The same
refusal would explain that, but their logs name none.

`previewTariffline` was answered both times that it was asked 3 s after the end of an answer of
`preview`, with 45 rows for 2021 and 47 for 2023. That is the shortest wait after `preview` that
a recording shows answered: none shows either preview asked 2 s after it, nor `preview` asked 3 s
after itself. The 2 s that the refusal names count from the refusal, so they end about 3.7 s after
the answer before it.

After an answer of `previewTariffline` both previews were answered, sent at the same 1.5 s of the
client's, which were about 1.64 s: the answer of `preview` ended 1.932 s after it, and that of
`previewTariffline` 7.253 s after it. So the two show nothing for 1.5 s exactly, and the run cannot
tell why they were answered. In the run an answer of `previewTariffline` took about 2.4 to 5.6 s
to come and one of `preview` about 0.3 to 1.1 s, so a gateway that counts from a request's arrival
would answer so, and so would one with a rule for `preview` alone. The first could refuse a preview
after a fast answer of `previewTariffline`, and the one for 2023 was fast, its `elapsedTime`
1.09 s.

The Help Center explains the message by "a substantial volume of Data Preview requests"
(`help/what-is-data-preview.md`), which can be every caller's, and names no pace. The run asked
each of its five pairs once, so a single answer can be chance. At the client's 1.5 s after
`preview` a preview was refused in each of the four cases seen, two in the run and two in the live
tests' logs. `previewTariffline` 3 s after `preview` was answered twice of two, and each preview
after `previewTariffline` once of one.

`previewTariffline` answered 2018, 2019 and 2020 with HTTP 200, `count` 0 and no row. Two of the
three were the first request of their pair, 90 s after the answer before it, so no pace explains
it.

Probe: 2026-12-04 and 2026-12-25, `public/v1/preview` and `public/v1/previewTariffline`, without
the key; samples
`tests/fixtures/preview_tariffline/ch_coffee_imports_from_brazil_2022_after_preview.json` and
`tests/fixtures/preview/ch_exports_2018_after_preview.json`, the two refusals,
`tests/fixtures/preview_tariffline/ch_coffee_imports_from_brazil_2018_after_preview_tariffline.json`,
the answer without a row after `previewTariffline`, and
`tests/fixtures/preview/ch_exports_2023.json` with
`tests/fixtures/preview_tariffline/ch_coffee_imports_from_brazil_2023.json`, asked 3 s after it,
both recorded 2026-12-04. The seven other answers of 2026-12-25 have the shapes of these and are
kept in no fixture: https://github.com/xippios/sdk-comtrade/issues/138#issuecomment-8076098775
lists the ten with their times.

### An unknown key: HTTP 401

A key that the gateway does not know answers HTTP 401 with `{"statusCode": 401, "message":
"Access denied due to invalid subscription key. Make sure to provide a valid key for an active
subscription."}`.

Probe: 2026-10-23, `data/v1/get` with `countOnly` and a bogus key; sample
`tests/fixtures/get/invalid_key.json`.

### A broad count can outlast a minute

A count over every reporter, `period=2022&partnerCode=0&cmdCode=AG4&flowCode=M`, outlasted a
read timeout of 60 s once, and its repeat answered in 27 s with `count` 5006385.

Probe: 2026-10-23, `data/v1/get` with `countOnly`; sample
`tests/fixtures/get/count_over_limit.json`, the repeat. The attempt that timed out kept no
answer.

## Trade data

### Over 100,000 records the answer is cut without a word

The Help Center allows a free key 100,000 records a call. Above it upstream does not refuse:
the data request of the query that counts 5,006,385 records answered HTTP 200 with the first
100,000 rows, `count` 100000 and an empty `error`, a body of about 89 MB.

Probe: 2026-10-23, `data/v1/get`; sample `tests/fixtures/get/count_over_limit.json`, the count
of the same query. The data request's answer was not kept, for its size.

### A thirteenth period: HTTP 400

A count over thirteen periods, 2010 to 2022, answers HTTP 400 with
`{"error": "Maximum number of periods is 12", "details": null}`. `tools/v1/getTradeBalance`
answers the same, while `data/v1/getDa` and `tools/v1/getBilateralData` answer thirteen periods
(below).

Probe: 2026-10-23, `data/v1/get` with `countOnly`; sample
`tests/fixtures/get/count_13_periods.json`.

### The count's own shape

An answer to `countOnly=true` carries the count in `count`, and in `data` one object of a
row's fields with placeholder values in place of the list of rows. Switzerland's exports to the
World in 2023, all goods, count 32, the rows that the data request answers.

Probe: 2026-10-23, `data/v1/get` with `countOnly` and without; samples
`tests/fixtures/get/count_ch_exports_2023.json` and `tests/fixtures/get/ch_exports_2023.json`.

### `breakdownMode` `plus` is the default

Switzerland's exports to the World in 2023, `cmdCode=TOTAL`, are 32 rows, one for each customs
procedure, mode of transport and second partner, without `breakdownMode` and with `plus` alike.
`classic` answers the total row alone, as pinning `partner2Code` 0, `customsCode` `C00` and
`motCode` 0 does, and the counts of the same queries match the rows. The total row's
`primaryValue` is `419922543423.509` and its `classificationCode` `H6`: a row asked for in `HS`
carries the edition that the reporter used.

Probe: 2026-10-23, `data/v1/get` with `countOnly` and without; samples
`tests/fixtures/get/ch_exports_2023.json`,
`tests/fixtures/get/ch_exports_2023_breakdown_mode_plus.json`,
`tests/fixtures/get/ch_exports_2023_breakdown_mode_classic.json`,
`tests/fixtures/get/ch_exports_2023_totals.json`,
`tests/fixtures/get/count_breakdown_mode_plus.json` and
`tests/fixtures/get/count_breakdown_mode_classic.json`.

### `aggregateBy` answers `-2` and `GG`

Switzerland's 2023 exports to the World by chapter, `cmdCode=AG2`, count 1,338 rows. With
`aggregateBy=cmdCode` they are 32 rows, the product code `-2`, and with
`aggregateBy=partnerCode,cmdCode` the partner code `-2` too, each row with `classificationCode`
`GG`; each count matches its rows.

Probe: 2026-10-23, `data/v1/get` with `countOnly` and without; samples
`tests/fixtures/get/count_ch_exports_2023_ag2.json`,
`tests/fixtures/get/ch_exports_2023_ag2_aggregate_by_cmd_code.json`,
`tests/fixtures/get/ch_exports_2023_ag2_aggregate_by_partner_code_cmd_code.json`,
`tests/fixtures/get/count_aggregate_by_cmd_code.json` and
`tests/fixtures/get/count_aggregate_by_partner_code_cmd_code.json`.

### `includeDesc` fills the descriptions

With `includeDesc=true` the rows carry the `*ISO` and `*Desc` fields, `reporterISO` `CHE` and
`reporterDesc` `Switzerland`; without it they are `null`.

Probe: 2026-10-23, `data/v1/get`; samples `tests/fixtures/get/ch_exports_2023_include_desc.json`
and `tests/fixtures/get/ch_exports_2023.json`.

### A code that upstream does not have counts 0

756, which is no reporter, Switzerland being 757, counts 0, and so do the period 1900 and the
product code 999998, while 999999 counts 10. Reporter 999 answers HTTP 200 with no row. An
empty answer cannot tell an unknown code from a known one without data.

Probe: 2026-10-23, `data/v1/get` with `countOnly` and without; samples
`tests/fixtures/get/count_not_a_reporter_756.json`,
`tests/fixtures/get/count_zero_ch_1900.json`, `tests/fixtures/get/count_cmd_code_absent.json`,
`tests/fixtures/get/count_cmd_code_999999.json` and `tests/fixtures/get/unknown_reporter.json`.

### A value of the wrong shape or an unknown flow or classification: HTTP 400

`period=2023-01` answers HTTP 400 with `{"error": "Invalid parameter value", "details":
[{"memberNames": ["period"], "errorMessage": "The field period is invalid"}]}`, and the flow
`Z`, the classification `BE5` and `mosCode=Mode 1` answer the same, each naming its field. The
detail of `data/v1` spells its keys `memberNames` and `errorMessage`, where those of
`public/v1` and `tools/v1` spell them `MemberNames` and `ErrorMessage` (below).

Probe: 2026-10-23, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_period_malformed.json`,
`tests/fixtures/get/count_flow_code_unknown.json`, `tests/fixtures/get/count_cl_code_be5.json`
and `tests/fixtures/get/count_services_eb10_mos_code_mode_1.json`.

### The classification `H6` answers HTTP 500

`clCode=H6`, which `ListofReferences.json` lists and the spec's enum for this operation lacks,
answered HTTP 500 with `{"error": "Something went wrong. Please try again.", "details": null}`
to all six tries, Switzerland and the USA, the product codes `TOTAL` and `01`, the last six
weeks after the first five, while a row of Switzerland's 2023 asked for in `HS` carries `H6`.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_cl_code_h6.json`, `tests/fixtures/get/count_cl_code_h6_retried.json`,
`tests/fixtures/get/count_cl_code_h6_retried_later.json`,
`tests/fixtures/get/count_cl_code_h6_usa.json`,
`tests/fixtures/get/count_cl_code_h6_cmd_code_01.json` and
`tests/fixtures/get/count_cl_code_h6_tried_again.json`.

### The other classifications

Switzerland's 2023 exports to the World, `TOTAL`, count 32 rows in `SS`, `S4`, `B4` and `B5`
and none in `H0` to `H5` and `S1` to `S3`: a classification that a reporter did not report in
answers no row, and no refusal. Counted for Switzerland in a year of each revision, 1970,
1980 and 1990, `S1`, `S2` and `S3` count 2 rows each. Over every reporter, the exports to the
World of 1995, the last year of `H0` before `H1`, counted in `H0` answered HTTP 500 with the
body that `H6` is answered with; the next note tells the classification from the breadth.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_cl_code_ss.json`, `tests/fixtures/get/count_cl_code_s4.json`,
`tests/fixtures/get/count_cl_code_b4.json`, `tests/fixtures/get/count_cl_code_b5.json`,
`tests/fixtures/get/count_cl_code_h0.json`, `tests/fixtures/get/count_cl_code_h5.json`,
`tests/fixtures/get/count_cl_code_s1.json`, `tests/fixtures/get/count_cl_code_s3.json`,
`tests/fixtures/get/count_cl_code_s1_ch_1970.json`,
`tests/fixtures/get/count_cl_code_s2_ch_1980.json`,
`tests/fixtures/get/count_cl_code_s3_ch_1990.json` and
`tests/fixtures/get/count_cl_code_h0_1995.json`.

### An HS edition answers HTTP 500 where a reporter used it

Each HS edition, counted for one reporter in a year it reported in that edition, answered
HTTP 500 with the body that `H6` is answered with: `H0` for Switzerland's 1995, `H1` for its
2000, `H2` for Iraq's 2023, and `H3`, `H4` and `H5` for Switzerland's 2010, 2015 and 2020:
from `H2` the editions that `getDa` names for those datasets, `H0` and `H1` the editions in
force in those years. The same editions count 0 with HTTP 200
for Switzerland's 2023, which it reported in `H6`. The classification fails, not the breadth
of the query, and no edition answered a row.

Probe: 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_cl_code_h0_ch_1995.json`,
`tests/fixtures/get/count_cl_code_h1_ch_2000.json`,
`tests/fixtures/get/count_cl_code_h2_iq_2023.json`,
`tests/fixtures/get/count_cl_code_h3_ch_2010.json`,
`tests/fixtures/get/count_cl_code_h4_ch_2015.json` and
`tests/fixtures/get/count_cl_code_h5_ch_2020.json`.

### `BE`, `TM`, `MIF` and `XIF`: values of the spec that the reference files lack

`clCode` `BE` and `TM`, which the spec's enum lists and `ListofReferences.json` does not, are
accepted: Switzerland's 2023 exports count 0 in `BE` and 1 in `TM`. `flowCode` `MIF` and `XIF`,
which the spec lists and `tradeRegimes.json` does not, are accepted and count 0. For
Switzerland, the USA, Germany and China in 2020, `BE`, `MIF` and `XIF` count 0 too: no
recorded count finds a row in them. Upstream serves no classification file for either
classification: `BE.json` answers HTTP 404 with an XML body whose code is `BlobNotFound`, and
`TM.json` answered so too.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly` and
`files/v1/app/reference/BE.json`; samples `tests/fixtures/get/count_cl_code_be.json`,
`tests/fixtures/get/count_cl_code_tm.json`, `tests/fixtures/get/count_flow_code_mif.json`,
`tests/fixtures/get/count_flow_code_xif.json`,
`tests/fixtures/get/count_cl_code_be_four_reporters_2020.json`,
`tests/fixtures/get/count_flow_code_mif_four_reporters_2020.json`,
`tests/fixtures/get/count_flow_code_xif_four_reporters_2020.json` and
`tests/fixtures/reference/be_absent.json`. The request for `TM.json` kept no answer.

### The totals of services

For services the classification files name `200` the total of `EB`, `EB02` and `EB10`, and
`S` that of `EB10S`. Switzerland's 2023 service exports count one row of `200` in `EB10` and in
`EB02`, and `TOTAL` counts none in `EB10`. In `EB` both `200` and `TOTAL` count 0, and in
`EB10S` `S` counts 0, which cannot be told from an unknown code. For Switzerland, the USA,
Germany and China in 2020, `200` counts 4 rows in `EB`, and `S` none in `EB10S`.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly` and without; samples
`tests/fixtures/get/count_cl_code_eb10.json`, `tests/fixtures/get/count_cl_code_eb02.json`,
`tests/fixtures/get/count_services_eb10_total.json`, `tests/fixtures/get/count_cl_code_eb.json`,
`tests/fixtures/get/count_services_eb_total.json`, `tests/fixtures/get/count_cl_code_eb10s.json`,
`tests/fixtures/get/services_ch_exports_2023_eb10.json`,
`tests/fixtures/get/count_cl_code_eb_four_reporters_2020.json` and
`tests/fixtures/get/count_cl_code_eb10s_four_reporters_2020.json`.

### `mosCode` filters, though no spec lists it

`mosCode`, which no spec lists, is accepted and filters: Switzerland's 2023 service exports in
`EB10` count one row with `0` and none with `1`, `2`, `3` or `4`, and in `EB` none with `0`.
`Mode 1`, a `mosCode` of `ModeOfSupply.json`, answers HTTP 400 naming `mosCode`. A count of
none cannot tell a mode that Switzerland did not report from a value that upstream does not
have.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_services_eb10_mos_code_0.json`,
`tests/fixtures/get/count_services_eb10_mos_code_1.json`,
`tests/fixtures/get/count_services_eb_mos_code_0.json`,
`tests/fixtures/get/count_services_eb10_mos_code_mode_1.json`,
`tests/fixtures/get/count_services_eb10_mos_code_2.json`,
`tests/fixtures/get/count_services_eb10_mos_code_3.json` and
`tests/fixtures/get/count_services_eb10_mos_code_4.json`.

### `maxRecords` caps the rows

`maxRecords=5` answers 5 rows, `count` 5, of the query that counts 5,006,385 records. The Help
Center shows the parameter as `maxrecords=500`, and no spec lists it.

Probe: 2026-10-23, `data/v1/get`; sample `tests/fixtures/get/over_limit_max_records.json`.

### A month with `A` and a year with `M` answer no row

`freqCode=A` with the month `202301` and `freqCode=M` with the year `2023` answer HTTP 200 with
`count` 0 and no row for Switzerland's exports to the World, `TOTAL`, `breakdownMode=classic`,
which `A` with the year `2023` answers with one row. Neither is refused. Five more operations
answer the two pairs for Switzerland so too, where `A` with `2023` answers its rows:
`getWorldShare`, `getDa`, `getMetadata`, `getTradeBalance` for its exports to the World and
`getBilateralData` for its exports to the USA, whose answer adds the note "EXPERIMENTAL: We are
sorry. The selected periods are outside of our coverage." No other operation was asked either
pair.

Probe: 2026-10-23, 2026-10-28 and 2026-12-04, `data/v1/get`, `public/v1/getWorldShare`,
`data/v1/getDa`, `data/v1/getMetadata`, `tools/v1/getTradeBalance` and
`tools/v1/getBilateralData`; samples `tests/fixtures/get/ch_exports_freq_code_a_period_202301.json`,
`tests/fixtures/get/ch_exports_freq_code_m_period_2023.json`,
`tests/fixtures/get/ch_exports_2023_breakdown_mode_classic.json`,
`tests/fixtures/get_world_share/ch_freq_code_a_period_202301.json`,
`tests/fixtures/get_world_share/ch_freq_code_m_period_2023.json`,
`tests/fixtures/get_world_share/ch_2023.json`,
`tests/fixtures/get_da/ch_freq_code_a_period_202301.json`,
`tests/fixtures/get_da/ch_freq_code_m_period_2023.json`,
`tests/fixtures/get_metadata/ch_freq_code_a_period_202301.json`,
`tests/fixtures/get_metadata/ch_freq_code_m_period_2023.json`,
`tests/fixtures/get_trade_balance/ch_world_freq_code_a_period_202301.json`,
`tests/fixtures/get_trade_balance/ch_world_freq_code_m_period_2023.json`,
`tests/fixtures/get_bilateral_data/ch_us_exports_freq_code_a_period_202301.json` and
`tests/fixtures/get_bilateral_data/ch_us_exports_freq_code_m_period_2023.json`.

### `cmdCode=ALL` counts more than `TOTAL`

`cmdCode=ALL`, which no spec names, counts 50,644 records of Switzerland's 2023 exports to the
World, where `TOTAL` counts 32. What the records are, every product code at every level of
`HS` or another set, the count does not tell.

Probe: 2026-10-23 and 2026-12-04, `data/v1/get` with `countOnly`; samples
`tests/fixtures/get/count_ch_exports_2023_cmd_code_all.json` and
`tests/fixtures/get/count_ch_exports_2023.json`.

### The free key reaches the tariff lines

`data/v1/getTariffline` answered the free key with 47 rows of Switzerland's 2023 imports of
`090111` from Brazil, each with `classificationCode` `H6`, `customsCode` `C01`, `mosCode` `-1`
and one of four modes of transport. With `countOnly=true` the same query counts 10, not 47:
what that count counts is unexplained. `data/v1/getDaTariffline` answered
Switzerland's 2023 as one dataset in `H6` of 2,955,451 records. Neither answered HTTP 403,
which the spec gives `getTariffline` for a free key not on its allow-list ("User not
allowed").

Probe: 2026-12-04, `data/v1/getTariffline` and `data/v1/getDaTariffline`; samples
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023.json`,
`tests/fixtures/get_tariffline/count_ch_coffee_imports_from_brazil_2023.json` and
`tests/fixtures/get_da_tariffline/ch_2023.json`.

### `includeDesc` fills the names of the tariff lines

With `includeDesc=true` the 47 tariff lines of Switzerland's 2023 imports of `090111` from
Brazil carry `reporterDesc` `Switzerland` and `reporterISO` `CHE`, `partnerDesc` `Brazil` and
`partnerISO` `BRA`, `partner2Desc` and `partner2ISO` `N/A`, `flowDesc` `Import`, `customsDesc`
`Clearance for home use`, `motDesc` `Air`, `Inland waterway`, `Railway` or `Road`, and
`qtyUnitAbbr` and `altQtyUnitAbbr` `kg`, each row otherwise as without it. `cmdDesc` stays
`null`.

Probe: 2026-12-05, `data/v1/getTariffline`; sample
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023_include_desc.json`, beside
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023.json`, recorded 2026-12-04.

### `maxRecords` caps the tariff lines

`maxRecords=5`, which the spec of `getTariffline` does not list either, answered 5 of the 47
rows, `count` 5, each one of the 47 as answered without it, all five by road, `motCode`
`3200`. No count tells that the query holds more ("The free key reaches the tariff lines").

Probe: 2026-12-05, `data/v1/getTariffline`; sample
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023_max_records_5.json`.

### The classification `H6` answers HTTP 500 on the tariff lines

`clCode=H6`, asked for the query whose 47 rows in `HS` each carry `classificationCode` `H6`,
answered HTTP 500 with the body that `data/v1/get` answers it with, `{"error": "Something went
wrong. Please try again.", "details": null}`, to its one try.

Probe: 2026-12-05, `data/v1/getTariffline`; sample
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023_cl_code_h6.json`.

### The size of a row

A row of `data/v1/get` is about 900 bytes as sent, the envelope's share included: Switzerland's
32 rows of 2023 are 28,843 bytes. One of `data/v1/getDa` is about 540, 169 rows in 91,029
bytes, one of `tools/v1/getBilateralData` about 1,400, 13 rows in 18,216 bytes, and one of
`data/v1/getTariffline` about 630, 47 rows in 29,665 bytes. One of `data/v1/getSUV` is about
260, 6 rows in 1,551 bytes, one of `data/v1/getTradeMatrix` about 900, 11 rows in 9,855 bytes,
and one of `data/v1/getMBS` about 640, 4 rows in 2,555 bytes.

Probe: 2026-10-23, 2026-10-28, 2026-12-04 and 2026-12-25, `data/v1/get`, `data/v1/getDa`,
`tools/v1/getBilateralData`, `data/v1/getTariffline`, `data/v1/getSUV`,
`data/v1/getTradeMatrix` and `data/v1/getMBS`; samples
`tests/fixtures/get/ch_exports_2023.json` and `tests/fixtures/get_da/all_reporters_2023.json`,
recorded 2026-10-23, `tests/fixtures/get_bilateral_data/ch_us_exports_13_periods.json`,
recorded 2026-10-28,
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023.json`, recorded 2026-12-04, and
`tests/fixtures/get_suv/horses_and_coffee_2022.json`,
`tests/fixtures/get_trade_matrix/ch_exports_2023_by_section.json` and
`tests/fixtures/get_mbs/us_and_jp_2022_t35.json`, recorded 2026-12-25.

## The unit values

### `getSUV` answers a row for each flow and quantity unit

`data/v1/getSUV`, which no article under `help/` names, answered the free key. For the HS codes
`010121`, purebred horses, and `090111`, coffee, in 2022, without `flowCode` and
`qtyUnitCode`, it answered six rows: `010121` in both flows, `M` and `X`, each in the units `5`
(`u`) and `8` (`kg`), and `090111` in both flows in `8` alone. `suv` lies between `uvMin` and
`uvMax` in each, coffee's imports at 5.109 a kilogram between 1.165 and 18.244, and no field
names a currency or a reporter. `isUniModalDistribution` is `false` on the rows of `010121` and
`true` on those of `090111`. `classificationCode` is `HS`, the classification asked for, where
the document's example prints an edition, `H6`.

Probe: 2026-12-25, `data/v1/getSUV`; sample
`tests/fixtures/get_suv/horses_and_coffee_2022.json`.

### `getSUV` answers a month and an unlisted flow with no row

The document words `period` "Year should be 4 digit year" beside a `freqCode` of `A` and `M`,
and `flowCode` "Allowed values (case-insensitive): M, X". For the two products that answer six
rows for 2022 with `A`, June 2022, `202206`, with `M` answered HTTP 200, `count` 0 and no row,
and so did 2022 with `flowCode=RX`, Re-export: neither value is refused, and nothing in the
answer names it. One month and one flow were asked.

Probe: 2026-12-25, `data/v1/getSUV`; samples
`tests/fixtures/get_suv/horses_and_coffee_202206.json` and
`tests/fixtures/get_suv/horses_and_coffee_2022_flow_code_rx.json`.

## The trade matrix

### `getTradeMatrix` answers the rows of `data/v1/get` in `TM`

`data/v1/getTradeMatrix`, which no article under `help/` names, answered the free key, not the
HTTP 403 "User not allowed" that its document gives a free key off the allow-list. For
Switzerland's 2023 exports to the World in `TM`, `TOTAL` and the ten one-digit codes, it
answered eleven rows, `0` to `9` and then `TOTAL`, and `data/v1/get`, asked the same query in
`TM`, answered the same eleven in the same order: each of the 47 fields of each row holds the
same value, 517 values compared, and the envelopes differ in `elapsedTime` alone. One query was
compared.

`primaryValue` is the one figure of each row: `cifvalue`, `fobvalue`, `qty`, `altQty`, `netWgt`
and `grossWgt` are `null`. The ten codes add up to `TOTAL`, 419,922,543,422.08, which is 1.429
under the total row of the same exports in `HS`, 419,922,543,423.509. `classificationCode` is
`TM`, where the document's example prints `H6`.

Probe: 2026-10-23 and 2026-12-25, `data/v1/getTradeMatrix` and `data/v1/get`; samples
`tests/fixtures/get_trade_matrix/ch_exports_2023_by_section.json` and
`tests/fixtures/get/ch_exports_2023_by_section_cl_code_tm.json`, recorded 2026-12-25, and
`tests/fixtures/get/ch_exports_2023.json`, the exports in `HS`, recorded 2026-10-23.

### `getTradeMatrix` answers `HS`, which its document does not list

The document words `clCode` "only TM (for trade matrix)" and its enum lists `TM` alone. `HS`,
asked for the `TOTAL` of Switzerland's 2023 exports to the World, is not refused: it answered
HTTP 200 and 32 rows, those that `data/v1/get` had answered the same query in `HS`, in the same
order and each field alike. They hold every customs procedure and mode of transport, for which
`getTradeMatrix` documents no parameter. No other classification was asked.

Probe: 2026-10-23 and 2026-12-25, `data/v1/getTradeMatrix` and `data/v1/get`; samples
`tests/fixtures/get_trade_matrix/ch_exports_2023_cl_code_hs.json`, recorded 2026-12-25, and
`tests/fixtures/get/ch_exports_2023.json`, recorded 2026-10-23.

## The MBS series

### `getMBS` answers an annual row and a monthly one

`data/v1/getMBS` and `public/v1/getMBS`, which no article under `help/` names, answered one row
for each country, trade flow and period, for the USA (`842`) and Japan (`392`), each with 26
fields and the partner `0`, World. `T35.A.V.$`, asked for `year=2022`, answered the imports and
the exports of each country, the USA's exports at 2,065,156.9714, where the document's example
prints 2065156.971. `T38.A.CF.`, asked by its name of `data/v1/getMBS` alone, answered for the
same query one factor for each country and flow, 1.0 for the USA and 0.00760467 for Japan.

An annual row prints `period` as `202252`, `period_Number` as 0 and `period_In_Date` as
`01/01/2022`. A row of June 2022, asked of `public/v1/getMBS` alone, by `period=202206` in
`T35.M.V.$`, prints `202206`, 6 and `6/01/2022`, so the date has the month first, with one digit
there and two on the annual row. `currency_Type` is `$` and `value_Unit` `M` on every row of
`T35`, and both are `null` on those of `T38`; no document says which dollar the `$` is or what
the `M` stands for. `base_Year` is `null` and `commodity_Classification` empty on every row.
Neither operation was asked for a quarterly series, a monthly factor, a second year or period,
`period_type` `Q` or `M`, or a `table_type`, and `data/v1/getMBS` for no `period` at all.

Probe: 2026-12-25, `data/v1/getMBS` and `public/v1/getMBS`; samples
`tests/fixtures/get_mbs/us_and_jp_2022_t35.json`,
`tests/fixtures/get_mbs/us_and_jp_2022_t38.json` and
`tests/fixtures/public_get_mbs/us_and_jp_202206_t35.json`.

### `getMBS` without `series_type`: HTTP 404 with the key, both tables without it

The document of `data/v1/getMBS` marks `series_type` as required, that of `public/v1/getMBS`
does not. The query `year=2022`, `country_code=842,392` and `period_type=A` answered the key with
HTTP 404 and `{ "statusCode": 404, "message": "Resource not found" }`, the gateway's words, which
name no parameter. Without the key it answered HTTP 200 and eight rows, those of `T35.A.V.$` and
of `T38.A.CF.` that the keyed operation answered for the same countries and year, each field
alike, the two tables mixed.

Probe: 2026-12-25, `data/v1/getMBS` and `public/v1/getMBS`; samples
`tests/fixtures/get_mbs/us_and_jp_2022_no_series_type.json` and
`tests/fixtures/public_get_mbs/us_and_jp_2022_no_series_type.json`.

### `public/v1/getMBS` answers the rows of `data/v1/getMBS`

Asked `T35.A.V.$` for the USA and Japan in 2022, the two operations answered the same four rows in
the same order, each of the 26 fields alike, 104 values compared, and the envelopes differ in
`elapsedTime` alone. One query was compared. The largest answer without the key holds eight rows,
so none shows whether the 500 records that `help/subscriptions.md` gives a preview bind it.

Probe: 2026-12-25, `data/v1/getMBS` and `public/v1/getMBS`; samples
`tests/fixtures/get_mbs/us_and_jp_2022_t35.json` and
`tests/fixtures/public_get_mbs/us_and_jp_2022_t35.json`.

## Availability, metadata and the release pipeline

### `getDa` answers one dataset for each reporter and period

Switzerland's 2023 is one dataset, and 2023 alone is 169, one for each reporter. 1900 answers
HTTP 200 with `count` 0 and no row. Thirteen periods are answered, 13 rows: the twelve periods
of `data/v1/get` do not bind here.

Probe: 2026-10-23, `data/v1/getDa`; samples `tests/fixtures/get_da/ch_2023.json`,
`tests/fixtures/get_da/all_reporters_2023.json`, `tests/fixtures/get_da/nobody_1900.json` and
`tests/fixtures/get_da/ch_13_periods.json`.

### A dataset revised in the published range counts

`publishedDateFrom=2024-01-01` with `publishedDateTo=2024-12-31` keeps two of Switzerland's
datasets: 2022, first released on 2023-02-01 and last on 2024-04-29, and 2023, first released
on 2024-02-02 and last on 2024-06-07. A dataset revised in the range counts.

Probe: 2026-10-23, `data/v1/getDa`; sample `tests/fixtures/get_da/ch_published_2024.json`.

### `getDaTariffline` takes the publication dates

`publishedDateFrom=2024-01-01` with `publishedDateTo=2024-12-31`, for Switzerland, answered
one tariff-line dataset, its 2023, first released on 2024-02-02 and last on 2024-06-07, the
dataset that its period alone answers.

Probe: 2026-12-05, `data/v1/getDaTariffline`; sample
`tests/fixtures/get_da_tariffline/ch_published_2024.json`, beside
`tests/fixtures/get_da_tariffline/ch_2023.json`, recorded 2026-12-04.

### `getDa` refuses the spec's `EBSDMX` and `BE5`

`clCode=EBSDMX`, in the spec's enum for this operation, answers HTTP 400 with
`"errorMessage": "The field clCode is invalid"`, and `BE5`, in that enum too, answered so for
Switzerland's 2023.

Probe: 2026-10-23 and 2026-12-04, `data/v1/getDa`; samples
`tests/fixtures/get_da/services_ebsdmx.json` and `tests/fixtures/get_da/ch_2023_cl_code_be5.json`.

### `getMetadata` honours `reporterCode` and `period`

The spec lists the three path parameters alone. `reporterCode=757`, which the official
`comtradeapicall` package (1.3.2) sends, answers Switzerland's 38 datasets and nobody else's,
and `period=2023` beside it narrows them to one. `clCode=H6`, which the spec's enum for this
operation lacks, is answered as `HS` is. A call without `reporterCode` was not recorded.

Probe: 2026-10-23, `data/v1/getMetadata`; samples `tests/fixtures/get_metadata/ch_all_periods.json`,
`tests/fixtures/get_metadata/ch_2023.json` and `tests/fixtures/get_metadata/ch_2023_h6.json`.

### `getLiveUpdate`: 50 rows and a `count` of 174

The answer holds 50 rows, as the spec's "50 most recently updated releases" says, but its
`count` is 174, not the number of rows. No row carries a `publishedDate`, and every row is
`releaseStatus` `Released` and `status` `Success`, so the shapes of the other states are
unseen.

Probe: 2026-10-23, `data/v1/getLiveUpdate`; sample `tests/fixtures/get_live_update/latest.json`.

### `getLiveUpdate`: four times in three formats

`startedAt` and `completedAt` read `2026-10-22 21:27:39Z`, `lastUpdated` reads
`Thursday, October 22, 2026` and `queuedAt` reads `10/22/2026 11:18:33 PM`, without an offset
and about two hours after `startedAt`: probably a local time, of a zone that no document names.
In each of the 50 rows `completedAt` is earlier than `startedAt`.

Probe: 2026-10-23, `data/v1/getLiveUpdate`; sample `tests/fixtures/get_live_update/latest.json`.

### The release times carry no zone

Every release time is printed without a UTC offset, and no document states a zone:
`firstReleased` and `lastReleased` of `getDa` and `getWorldShare`
(`2024-02-02T04:52:35.2166667`, seven fractional digits), `publicationDate` of `getMetadata`
(`2024-02-02T05:18:25.78`) and `dateRelease` of `getComtradeReleases` (`2026-10-28T00:00:00`).
Switzerland's 2023 dataset has the same `firstReleased` and `lastReleased` in `getDa` and in
`getWorldShare`.

Probe: 2026-10-23 and 2026-10-28, `data/v1/getDa`, `data/v1/getMetadata`,
`public/v1/getWorldShare` and `public/v1/getComtradeReleases`; samples
`tests/fixtures/get_da/ch_2023.json` and `tests/fixtures/get_metadata/ch_2023.json`, recorded
2026-10-23, and `tests/fixtures/get_world_share/ch_2023.json` and
`tests/fixtures/get_comtrade_releases/calendar.json`, recorded 2026-10-28.

## The Tools

### The free key was answered on both Tools

Both Tools operations answered the package's free key. The spec's HTTP 403 "User not allowed"
for a free-tier key that is not on getTradeBalance's allow-list did not occur, and no other
403 was seen.

Probe: 2026-10-28, `tools/v1/getTradeBalance` and `tools/v1/getBilateralData`; samples
`tests/fixtures/get_trade_balance/ch_world_2023_include_desc.json` and
`tests/fixtures/get_bilateral_data/ch_us_exports_2023.json`.

### `countOnly` counts nothing on the Tools

`countOnly=true`, which neither spec lists, answers getTradeBalance with `count` 0 and a
placeholder object in `data` for the query that answers 48 rows, and getBilateralData ignores
it and answers the same row as without it.

Probe: 2026-10-28, `tools/v1/getTradeBalance` and `tools/v1/getBilateralData`; samples
`tests/fixtures/get_trade_balance/count_only_ch_world_2023.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_include_desc.json` and
`tests/fixtures/get_bilateral_data/count_only_ch_us_exports_2023.json`.

### The Tools refuse `BE4`, `BE5` and `EBSDMX`

`clCode` `BE4`, `BE5` and `EBSDMX`, which the Tools spec's enum lists and the package's list
of classifications lacks, answer HTTP 400 with `"errorMessage": "The field clCode is invalid"`
on both Tools: Switzerland and the World in 2023 on getTradeBalance, Switzerland's exports to
the USA on getBilateralData.

Probe: 2026-12-04, `tools/v1/getTradeBalance` and `tools/v1/getBilateralData`; samples
`tests/fixtures/get_trade_balance/ch_world_2023_cl_code_be4.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_cl_code_be5.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_cl_code_ebsdmx.json`,
`tests/fixtures/get_bilateral_data/ch_us_exports_2023_cl_code_be4.json`,
`tests/fixtures/get_bilateral_data/ch_us_exports_2023_cl_code_be5.json` and
`tests/fixtures/get_bilateral_data/ch_us_exports_2023_cl_code_ebsdmx.json`.

### `getTradeBalance` answers every breakdown by default

Switzerland and the World in 2023, `TOTAL`, without `breakdownMode` are 48 rows, every customs
procedure and mode of transport; with `classic` the total row alone, its `primaryValueX`
`419922543423.509`, `primaryValueM` `365372487609.004` and `primaryValueBal`, the spec's
"X - M", `54550055814.504944`. `plus` answers the 48 rows of the default. With `includeDesc`
the `*ISO` and `*Desc` fields are filled; without it the 48 rows carry the same values, those
fields, `aggrLevel` and `isLeaf` `null`. `AG2` with `aggregateBy=cmdCode` and `classic`
answers one row for each chapter, 96, `isAggregate` true, whose `primaryValueX` sum to the
total's: no row of the product code `-2`, as `data/v1/get` answers. 1900 answers `count` 0
and no row, and thirteen periods HTTP 400 with "Maximum number of periods is 12".

Probe: 2026-10-28 and 2026-12-04, `tools/v1/getTradeBalance`; samples
`tests/fixtures/get_trade_balance/ch_world_2023_include_desc.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_include_desc_breakdown_mode_classic.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_breakdown_mode_plus.json`,
`tests/fixtures/get_trade_balance/ch_world_2023.json`,
`tests/fixtures/get_trade_balance/ch_world_2023_ag2_aggregate_by_cmd_code.json`,
`tests/fixtures/get_trade_balance/ch_world_1900_empty.json` and
`tests/fixtures/get_trade_balance/ch_world_13_periods.json`.

### `getBilateralData`: one flow, thirteen periods and the total row

Thirteen periods of Switzerland's exports to the USA answer 13 rows. `flowCode=M,X` answers
HTTP 400 with `"ErrorMessage": "The field flowCode is invalid"`: one flow a call, the spec's
enum, although its description reads "Multi value input should be in the form of csv". `M`
answers Switzerland's imports from the USA in 2023 as `X` answers its exports, one row,
`primaryValue` `33040039793.519` beside the mirror `27872814191.0`. Every row is the total of
every breakdown, `customsCode` `C00` and `motCode` 0, and `includeDesc=true` changes nothing:
the descriptions stay `null`.

Probe: 2026-10-28 and 2026-12-04, `tools/v1/getBilateralData`; samples
`tests/fixtures/get_bilateral_data/ch_us_exports_13_periods.json`,
`tests/fixtures/get_bilateral_data/ch_us_2023_flow_code_m_x.json`,
`tests/fixtures/get_bilateral_data/ch_us_exports_2023.json`,
`tests/fixtures/get_bilateral_data/ch_us_imports_2023.json` and
`tests/fixtures/get_bilateral_data/ch_us_exports_2023_include_desc.json`.

### The mirror and the note on a data gap

Switzerland's 2023 exports to the USA, DPRK (408) and Afghanistan (4) answer two rows,
Afghanistan's `mirrorPrimaryValue` 0, and a `note` that counts the partners with a gap and
names none: "EXPERIMENTAL: In reviewing the selection criteria, we've identified a data gap for
2 partner(s) during specific periods, which accounts for approximately 0.015% of the
accumulated world's share. ..." To DPRK alone the answer has `count` 0 and a gap for 1
partner, and `data/v1/get` answers no row for that pair either. To the USA alone the note
reads "EXPERIMENTAL: We have good news! There is no data gap among the selected partners for
bilateral trade comparison. ..." So the second gap is inferred to be Afghanistan's; no answer
states it. The note's wording varies with the answer, and it ends in HTML markup,
`<b>As a reminder, ...</b>`, where it names a gap.

Probe: 2026-10-28, `tools/v1/getBilateralData` and `data/v1/get`; samples
`tests/fixtures/get_bilateral_data/ch_us_kp_af_exports_2023.json`,
`tests/fixtures/get_bilateral_data/ch_kp_exports_2023_include_desc.json`,
`tests/fixtures/get_bilateral_data/ch_us_exports_2023.json` and
`tests/fixtures/get/ch_kp_exports_2023_totals.json`.

### `primaryValueDisc` and the `mirror2*` fields

In every recorded row `primaryValueDisc` equals (`mirrorPrimaryValue` − `primaryValue`) /
`primaryValue`: about -0.16 for Switzerland's 2023 exports to the USA and -1.0 where the mirror
is 0. The `mirror2*` fields are `null`, but `mirror2PrimaryValue`, 0. Upstream states neither
meaning.

Probe: 2026-10-28, `tools/v1/getBilateralData`; samples
`tests/fixtures/get_bilateral_data/ch_us_exports_2023.json`,
`tests/fixtures/get_bilateral_data/ch_us_kp_af_exports_2023.json` and
`tests/fixtures/get_bilateral_data/ch_us_exports_13_periods.json`.

### `timestampRequested` reads as UTC

The envelope's `timestampRequested`, "UTC, yyyy-MM-dd HH:mm:ss.fff" in the spec, has that form
in every recorded answer, `2026-10-28 16:14:25.593`, and lies within two seconds of the
answer's `Date` header.

Probe: 2026-10-28, `tools/v1/getBilateralData`; samples
`tests/fixtures/get_bilateral_data/ch_us_exports_2023_include_desc.json` and
`tests/fixtures/get_bilateral_data/ch_kp_exports_2023_include_desc.json`.

## The public operations

### `getComtradeReleases`: the recent releases, newest first

The answer is 38 rows, `count` 38, 4,502 bytes, released from 2026-10-22 to 2026-10-28,
newest first, though the spec states no order. Every `dateRelease` is a midnight and none is
after the day of the recording. `nr` is `N` (12 rows) or `R` (26), and `flagCode` two letters,
`CH` for 757; the spec states neither meaning.

Probe: 2026-10-28, `public/v1/getComtradeReleases`; sample
`tests/fixtures/get_comtrade_releases/calendar.json`.

### `getWorldShare` answers one row for each reporter and period

Without `period` it answers every period: Switzerland's are 64 annual rows, 1962 to 2025.
Without `reporterCode` it answers every reporter: 2023 is 214 rows, a body of 85,113 bytes, the
167 available rows first by reporter code and then the unavailable ones in an order that the
recording does not explain, the USA, 842, the 161st. Without both it answers every reporter and
every period whole, 12,575 rows in a body of 4,956,799 bytes, cut at no 500 rows; the answer
passes the fixtures' cap of 256 KiB and is not kept. Monthly, `C/M` with `period=202301`, it
answers one row with `month` 1, and an annual row carries `month` 52. `period=1900` answers
HTTP 200 with `count` 0.

Probe: 2026-10-28 and 2026-12-04, `public/v1/getWorldShare`; samples
`tests/fixtures/get_world_share/ch_every_period.json`,
`tests/fixtures/get_world_share/all_reporters_2023.json`,
`tests/fixtures/get_world_share/ch_202301.json` and
`tests/fixtures/get_world_share/ch_1900_empty.json`. The answer of every reporter and every
period kept no recording.

### The shares and the placeholder of an unavailable dataset

The 214 values of 2023 sum to 1.0, Switzerland's `0.01651852126450239`; whether a share is a
fraction or a percentage, and of which trade, no document states. 47 rows have `isAvailable`
false, a `worldShare` all the same and `0001-01-01T00:00:00` as both `firstReleased` and
`lastReleased`, upstream's placeholder on an unavailable dataset.

Probe: 2026-10-28, `public/v1/getWorldShare`; sample
`tests/fixtures/get_world_share/all_reporters_2023.json`.

### `period=recent` answers HTTP 500

`period=recent`, which the spec lists, answered HTTP 500 with `count` -1 and an object in
`error`, `{"error": "Something went wrong. Please try again or contact ..."}`, ending in UN
Comtrade's address, on all four tries, with `reporterCode=757` and without, the last five
weeks after the first: what it selects is unknown.

Probe: 2026-10-28 and 2026-12-04, `public/v1/getWorldShare`; samples
`tests/fixtures/get_world_share/ch_recent.json`,
`tests/fixtures/get_world_share/all_reporters_recent.json` and
`tests/fixtures/get_world_share/ch_recent_tried_again.json`. The other tries kept no answer.

### A malformed period: HTTP 400 without a `Content-Type`

`period=2023-01` answers HTTP 400 with `{"error": "Invalid parameter value", "details":
[{"MemberNames": ["period"], "ErrorMessage": "The field period is invalid"}]}` and no
`Content-Type` header.

Probe: 2026-10-28, `public/v1/getWorldShare`; sample
`tests/fixtures/get_world_share/period_malformed.json`.

### `preview` answers the total row alone

`public/v1/preview`, asked without the key for Switzerland's 2023 exports of `TOTAL` to the
World, answered one row, `count` 1: the total row, `customsCode` `C00`, `motCode` 0 and
`partner2Code` 0, equal field for field to the total row of `data/v1/get`, which answered 32
rows, one for each customs procedure and mode of transport beside it. Whether the preview
answers any other breakdown is unrecorded.

Probe: 2026-12-04, `public/v1/preview`; sample `tests/fixtures/preview/ch_exports_2023.json`,
beside `tests/fixtures/get/ch_exports_2023.json`, recorded 2026-10-23.

### `previewTariffline` answers the rows of `getTariffline`

`public/v1/previewTariffline`, asked without the key for Switzerland's 2023 imports of
`090111` from Brazil, answered the 47 rows that `data/v1/getTariffline` answered the key, in
another order, with every `*Desc` and `*ISO` field null. The rows are 11 or 12 for each of four
modes of transport, with one `customsCode`, `C01`, `partner2Code` -1 and `mosCode` `-1`, and no
column but their quantities and values tells the rows of one mode apart.

Probe: 2026-12-04, `public/v1/previewTariffline`; sample
`tests/fixtures/preview_tariffline/ch_coffee_imports_from_brazil_2023.json`, beside
`tests/fixtures/get_tariffline/ch_coffee_imports_from_brazil_2023.json`.

### The twins of `getMetadata`, `getDA` and `getDATariffline` honour `reporterCode` and `period`

The spec lists the three path parameters alone. With `reporterCode=757` and `period=2023`,
`public/v1/getMetadata`, `public/v1/getDA` and `public/v1/getDATariffline` each answered
Switzerland's 2023 alone, the dataset that its keyed operation answered, field for field.
Without both, `public/v1/getMetadata` for annual HS goods answered every reporter's every
dataset whole: 5,490 datasets of 215 reporters, periods 1988 to 2025, 6,594 notes, in a body
of 5,100,846 bytes, cut at no 500 records. The answer passes the fixtures' cap of 256 KiB and
is not kept.

Probe: 2026-12-04, `public/v1/getMetadata`, `public/v1/getDA` and `public/v1/getDATariffline`;
samples `tests/fixtures/public_get_metadata/ch_2023.json`,
`tests/fixtures/public_get_da/ch_2023.json` and
`tests/fixtures/public_get_da_tariffline/ch_2023.json`, beside the keyed
`tests/fixtures/get_metadata/ch_2023.json` and `tests/fixtures/get_da/ch_2023.json`, recorded
2026-10-23, and `tests/fixtures/get_da_tariffline/ch_2023.json`. The answer of every reporter
and every period kept no recording.

## The reference files

### The reporter and partner tables share one code space

`Reporters.json` lists 256 areas and `partnerAreas.json` 310. A code in both names the same
area, but the tables differ: 0 World and 55 other areas are partners only, and 97 European
Union and 975 ASEAN are reporters only.

Probe: 2026-11-20 and 2026-11-27, `files/v1/app/reference/Reporters.json` and
`files/v1/app/reference/partnerAreas.json`; samples
`src/xippios/comtrade/reference/Reporters.json` and
`src/xippios/comtrade/reference/partnerAreas.json`.

### The lengths of the lists

Of the packaged lists `qtyUnitCode`, from `QuantityUnits.json`, is the longest, 41 rows, about
3.4 KB of compact JSON, and the index of the files, `ListofReferences.json`, has 28 rows, about
5.5 KB.

Probe: 2026-11-20 and 2026-11-27, `files/v1/app/reference/QuantityUnits.json` and
`files/v1/app/reference/ListofReferences.json`; samples
`src/xippios/comtrade/reference/qtyUnitCode.json` and
`src/xippios/comtrade/reference/ListofReferences.json`.

### `Frequency.json` holds `Q`, which `getDA` refuses

`Frequency.json`, which `ListofReferences.json` lists for the variable Frequency, holds three
rows, `A` Annual, `Q` Quarterly and `M` Monthly, while no `freqCode` enum of the five API
documents lists a value but `A` and `M`: nineteen of the twenty list both, and that of
`getTradeMatrix` in `docs/upstream/apidocs/comtrade.json` lists `A` alone. Two of the
documents name `Q Quarterly`, `docs/upstream/apidocs/comtrade.json` and
`docs/upstream/apidocs/public.json`, each once, among the values of `period_type` of `getMBS`,
the operations `data/v1/getMBS` and `public/v1/getMBS`, neither of which was asked for it.
`public/v1/getDA/C/Q/HS`, sent without the key, answered HTTP 400 with `{"error": "Invalid
parameter value", "details": [{"memberNames": ["freqCode"], "errorMessage": "The field freqCode
is invalid"}]}`. No keyed data operation was asked for `Q`.

Probe: 2026-11-27, `files/v1/app/reference/Frequency.json` and `public/v1/getDA/C/Q/HS`,
without the key; sample `src/xippios/comtrade/reference/freqCode.json`, whose `note` names the
row that the list leaves out. The request to `public/v1/getDA` kept no answer as a fixture.

### The shapes of the product codes

The classification files that `ListofReferences.json` links hold `TOTAL` beside their codes:
digit strings for HS and BEC (`122` in `B4`), digits with a trailing `X` for SITC (`0011X`),
and letters, digits and dots for EBOPS (`SC11z` in `EB10S`, `205X`, `10.1.1.2`).

Probe: 2026-10-23, `files/v1/app/reference/B4.json` and `files/v1/app/reference/EB10S.json`;
samples `tests/fixtures/reference/b4.json` and `tests/fixtures/reference/eb10s.json`. The other
classification files read that day, those of SITC and of the other EBOPS editions among them,
kept no answer.

## The documentation

### The documentation's old address redirects to its new page

`https://comtradeplus.un.org/ApiDocs`, where the snapshot of 2026-10-28 read the documentation,
answered HTTP 302 to `https://comtrade.un.org/ApiDocs`, on another host, and that address
answered HTTP 302 to `/en/api-docs` on its own. `scripts/refresh_upstream.py` names the page
at the address that answers it and requests no page of the old one, since a capture follows no
redirect to another host.

Probe: 2026-11-26, 22:00 UTC, `https://comtradeplus.un.org/ApiDocs` and
`https://comtrade.un.org/ApiDocs`, one request each without a key, no answer kept; the page
they lead to, `https://comtrade.un.org/en/api-docs`, has the first row of the table of files
in `docs/upstream/FETCHED.md`.
