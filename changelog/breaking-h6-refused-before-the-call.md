- `count_data` and `get_data` refuse `cl_code="H6"` before the call and name `"HS"`, whose rows
  carry the edition each reporter used in `classification_code`: UN Comtrade answered `H6`
  with HTTP 500 on every try, which raised `UpstreamError` after four attempts.
  (https://github.com/xippios/sdk-comtrade/issues/28)
