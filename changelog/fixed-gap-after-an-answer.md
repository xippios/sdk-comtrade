- The client sends a call, with the key or without, no sooner than 1.5 s after the end of the
  answer before it, where it spaced the starts of its requests alone, so a call that followed a
  slow answer closely could draw HTTP 429 and its retry spend one more call of the daily quota.
  A retry waits at least as long: 1.5 to 3 s before the first and 10.5 to 21 s over the three
  that a call makes at most, where core's default is 0.25 to 0.5 s and 1.75 to 3.5 s.
  (sdk-core ADR-0037, https://github.com/xippios/sdk-comtrade/issues/115)
