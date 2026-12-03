| Code | Scenario | Expected | Detected | Missed | Additional | Score % | Crit | Warn | Anom |
|---|---|---|---|---|---|---|---|---|---|
| S00 | Clean baseline | 0 | 0 | 0 | 0 | 100.0 | 0 | 0 | 1 |
| S01 | Duplicate event identifier | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S02 | Invalid timestamp (31 September) | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S03 | Event refers to an identifier absent from the mapping | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S04 | Unsupported postback status | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S05 | Missing required click identifier | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S06 | Numeric value with a decimal comma | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S07 | Duplicate internal identifier in the mapping | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
| S08 | Identifier with a leading space | 1 | 1 | 0 | 0 | 100.0 | 0 | 1 | 1 |
| S09 | Event refers to a paused mapping entry | 1 | 1 | 0 | 0 | 100.0 | 0 | 1 | 1 |
| S10 | Three extreme purchase values | 3 | 3 | 0 | 0 | 100.0 | 0 | 0 | 4 |
| S11 | Collection gap: 70 % of one day's events removed | 1 | 1 | 0 | 0 | 100.0 | 0 | 0 | 2 |
| S12 | Traffic spike: 2.6 times the usual events on one day | 1 | 1 | 0 | 0 | 100.0 | 0 | 0 | 2 |
| S13 | Generic CSV with an empty cell and a repeated row | 2 | 2 | 0 | 0 | 99.99 | 1 | 1 | 1 |
| S14 | Events file without the user_id column (recognised by file name) | 1 | 1 | 0 | 0 | 15.26 | 18345 | 0 | 1 |
| S15 | Unsupported mapping status | 1 | 1 | 0 | 0 | 99.99 | 1 | 0 | 1 |
