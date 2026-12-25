- The refusal of a 13th period by `get_tariffline_data` says that 12 is what the package sends
  in one call and that no recording shows UN Comtrade's answer to a 13th there, where it gave
  12 as UN Comtrade's limit. The new `get_suv` and `get_trade_matrix` refuse one in the same
  words, and `count_data` and `get_trade_balance`, whose operations were recorded refusing a
  13th, keep theirs.
  (https://github.com/xippios/sdk-comtrade/issues/133)
