- `scripts/record_values.py` asks UN Comtrade the unit values, the trade matrix and the MBS
  series, `getSUV`, `getTradeMatrix` and both `getMBS`, in at most 12 requests, 9 of them with
  the key, so that their wrappers follow recorded answers. No task changes with it.
  (https://github.com/xippios/sdk-comtrade/issues/43)
