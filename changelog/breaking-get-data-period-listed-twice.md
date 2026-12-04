- `get_data` refuses a period listed twice before the call, naming it, in a list of any
  length, `"2023"` and `2023` being one period: past 12 periods its calls would return its rows
  twice. `count_data` sends a list as given.
  (https://github.com/xippios/sdk-comtrade/issues/36)
