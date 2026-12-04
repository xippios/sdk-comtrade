- `count_data` and `get_data` refuse every HS edition from `cl_code="H0"` to `"H5"` before
  the call and name `"HS"`, as they refuse `"H6"`: UN Comtrade answered each with HTTP 500
  for a reporter in a year it used that edition, and counted none where it did not.
  (https://github.com/xippios/sdk-comtrade/issues/29)
