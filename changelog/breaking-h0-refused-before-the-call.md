- `count_data` and `get_data` refuse `cl_code="H0"` before the call and name `"HS"`, as they
  refuse `"H6"`: UN Comtrade answered `H0` with HTTP 500 for one reporter as for every
  reporter. (https://github.com/xippios/sdk-comtrade/issues/29)
