# Reference data for UN Comtrade

Code lists and reference tables UN Comtrade publishes ship here, versioned with the
package, and load through `xippios.core.PackagedList` and `xippios.comtrade.params`:

```python
from xippios.core import PackagedList

from xippios.comtrade.models import Reporter

flow_code = PackagedList.load("xippios.comtrade", "flowCode")
[record["flowCode"] for record in flow_code.records]  # ['M', 'X', 'DX', ...], no network call
reporters = PackagedList.load("xippios.comtrade", "Reporters")
reporters.parse(Reporter, source="comtrade")  # 256 Reporter rows, no network call
```

Each file is `reference/<name>.json`, `{"param", "endpoint", "fetched", "records"}` and an
optional `"note"` (conventions §3, sdk-core ADR-0041): `endpoint` the upstream operation it
came from, `fetched` when, `records` upstream's records under upstream's field names, and
`note` its provenance in words. A list's record holds the value under the parameter's name
and, beside it, the fields upstream words the value in, under upstream's names
(`{"motCode": "2100", "text": "Sea"}`); a value without words is a record of one field.
A table's records are upstream's rows. In the table below, Origin names the endpoint or
URL a file was fetched from, or the `docs/upstream/` file it was rebuilt from; Fetched is
that fetch's UTC time, the answer's `retrieved_at` (for a file the client's cache answered,
the time its entry was stored), or the snapshot's `Fetched` time in
`docs/upstream/FETCHED.md`. `scripts/refresh_reference.py` wrote every file again on
2026-11-27, keyless. Against the files it replaced, `freqCode.json` comes from
`Frequency.json`, whose words its `A` and `M` take, `Annual` and `Monthly`, where the spec's
description had given `annual` and `monthly`, and it leaves out the file's row `Q`
Quarterly, which its `note` names. `typeCode.json` holds `C` and `S` without words, and the
`note` of `breakdownMode.json` is reworded; no record of any other list or table changed, and
the three lists read from the spec snapshot keep its time.

| File | Origin | Fetched |
| --- | --- | --- |
| `clCode.json` | the `cmd:<clCode>` categories of https://comtradeapi.un.org/files/v1/app/reference/ListofReferences.json with their `variable` and `description`, plus `BE` and `TM`, values alone, from the `clCode` enum of `docs/upstream/apidocs/comtrade.json` (operation `get`), which upstream accepted (`tests/fixtures/get/count_cl_code_be.json`, `count_cl_code_tm.json`); the enum's `BE5` left out, refused (`count_cl_code_be5.json`). Every other value rests on a recorded count too: the HS editions `H0` to `H6` answered HTTP 500 and stay, refused before the call by `count_data` and `get_data`, and `EB10S`, like `BE`, counted no row and stays unproven. Exceptions and evidence are in the file's `note` | 2026-11-27T12:01:30Z |
| `flowCode.json` | `id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/tradeRegimes.json, plus `MIF` and `XIF`, values alone, from the `flowCode` description of `docs/upstream/apidocs/comtrade.json` (operation `get`), which lists values without wording; upstream accepted both and counted no row, so both are unproven (`tests/fixtures/get/count_flow_code_mif.json`, `count_flow_code_xif.json` and the two of four reporters in 2020, HTTP 200). Exceptions and evidence are in the file's `note` | 2026-11-27T12:01:31Z |
| `customsCode.json` | `id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/CustomsCodes.json | 2026-11-27T12:01:33Z |
| `motCode.json` | `id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/ModeOfTransportCodes.json | 2026-11-27T12:01:34Z |
| `typeCode.json` | `docs/upstream/apidocs/comtrade.json`, operation `get`, the `typeCode` enum, values alone: no reference file of UN Comtrade's lists them (snapshot of https://comtradeapi.un.org/files/v1/app/apim/comtrade.json) | 2026-11-27T14:30:04Z |
| `freqCode.json` | `id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/Frequency.json, which `ListofReferences.json` lists for the variable Frequency, the rows whose id the `freqCode` enum of `docs/upstream/apidocs/comtrade.json` (operation `get`) lists; the file's `Q` left out, as the file's `note` says | 2026-11-27T12:01:42Z |
| `breakdownMode.json` | `docs/upstream/apidocs/comtrade.json`, operation `get`, the `breakdownMode` enum, values alone: the description ("Breakdown mode to choose from") words none (same snapshot) | 2026-11-27T14:30:04Z |
| `aggregateBy.json` | `docs/upstream/apidocs/comtrade.json`, operation `get`, the names `aggregateBy`'s description lists, values alone (same snapshot) | 2026-11-27T14:30:04Z |
| `mosCode.json` | `id` and `text` of https://comtradeapi.un.org/files/v1/app/reference/ModeOfSupply.json. The file's ids (`0`, `Mode 1` to `Mode 4`), of which `mosCode` takes `0` alone: `data/v1/get` accepts `mosCode` though the spec does not list it, refused `Mode 1` and filtered by `0` to `4` (`tests/fixtures/get/count_services_eb10_mos_code_*.json`), so `mos_code` of `count_data` and `get_data` takes `0` to `4`; the file's `note` says the same | 2026-11-27T12:01:35Z |
| `qtyUnitCode.json` | `qtyCode`, as text, with `qtyAbbr` and `qtyDescription`, of https://comtradeapi.un.org/files/v1/app/reference/QuantityUnits.json, the codes `qtyUnitCode` and `altQtyUnitCode` carry on trade rows | 2026-11-27T12:01:40Z |
| `Reporters.json` | https://comtradeapi.un.org/files/v1/app/reference/Reporters.json, every column (256 rows) | 2026-11-27T12:01:43Z |
| `partnerAreas.json` | https://comtradeapi.un.org/files/v1/app/reference/partnerAreas.json, every column (310 rows) | 2026-11-27T12:01:44Z |
| `country_area_code_iso.json` | https://comtradeapi.un.org/files/v1/app/reference/country_area_code_iso.json (312 rows). Not in `ListofReferences.json`; it is the table the official `comtradeapicall` package (1.3.2, `convertCountryIso3ToCode`) reads to map ISO alpha-3 codes to UN Comtrade's | 2026-11-27T12:01:46Z |
| `TradeDataItems.json` | https://comtradeapi.un.org/files/v1/app/reference/TradeDataItems.json, every column (50 rows); also in the snapshot as `docs/upstream/reference/TradeDataItems.json` | 2026-11-27T12:01:47Z |
| `ListofReferences.json` | https://comtradeapi.un.org/files/v1/app/reference/ListofReferences.json, the index of the reference files, every column (28 rows: `category`, `variable`, `description`, `fileuri`); also in the snapshot as `docs/upstream/reference/ListofReferences.json` | 2026-11-27T12:01:30Z |
