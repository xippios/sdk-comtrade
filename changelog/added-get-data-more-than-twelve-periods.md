- `get_data` takes up to 120 periods, 24 on the MCP server unless its `--split-periods` sets
  another, and sends more than 12 in calls of 12, all counted before any is fetched and refused
  above 100,000 records together. A call after the first that fails raises its error naming the
  periods answered before it, and `meta.notes` names the periods that no row holds.
  `aggregate_by` naming `period` and `max_records`, which one call alone answers, are refused
  past 12 periods. (sdk-core ADR-0054, https://github.com/xippios/sdk-comtrade/issues/36)
