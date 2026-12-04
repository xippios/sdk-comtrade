- `count_data`, `get_data`, `get_trade_balance` and `get_bilateral_data` check each
  `cmd_code` against the classification file of `cl_code`, fetched without the key once per
  process, and refuse a code that the file lacks, or a wildcard that begins none of its
  codes, with `InvalidRequestError` naming the closest codes and `list_commodities`, before
  the keyed call, where UN Comtrade answered such a code with a count of 0. `TOTAL` and `AG1`
  to `AG6` read no file, and `BE` and `TM`, which have none, keep the check by shape.
  (https://github.com/xippios/sdk-comtrade/issues/32,
  https://github.com/xippios/sdk-core/issues/657)
