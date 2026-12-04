- `get_data` takes `max_records`, upstream's `maxRecords`, the most rows it returns, from 1 to
  100,000. The count still comes first and gives `meta.total`, a count above 100,000 is then
  no refusal, and a note says that the rows are a sample of the query.
  (https://github.com/xippios/sdk-comtrade/issues/26)
