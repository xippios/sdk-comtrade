- `get_trade_matrix`, the trade matrix of `data/v1/getTradeMatrix`: a year's trade in the
  classification `"TM"`, as the `TradeDataRecord` of `get_data`, with one keyed request where
  `get_data` with `cl_code="TM"` reads the same rows with two. It takes years, at most 12 a
  call, and the flows `"M"` and `"X"`, and refuses a month and another frequency, flow or
  classification before the call. An answer of 100,000 rows carries a note that it may be cut.
  (https://github.com/xippios/sdk-comtrade/issues/43)
