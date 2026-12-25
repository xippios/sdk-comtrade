- `get_mbs` and its keyless twin `get_mbs_preview`, the time series of the Monthly Bulletin of
  Statistics, `data/v1/getMBS` and `public/v1/getMBS`: the total trade of `T35` and the
  conversion factors of `T38`, a row for each country, trade flow and period, as `MbsRecord`.
  `series_type` names the series, which `get_mbs` requires and `get_mbs_preview` may leave out.
  `year`, `country_code` and `period` take lists, and a value that upstream's documents do not
  list is refused before the call.
  (https://github.com/xippios/sdk-comtrade/issues/43)
