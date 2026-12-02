-- BigQuery (public dataset bigquery-public-data.crypto_ethereum). Parameter @pairs: ARRAY<STRUCT<cid INT64, token STRING, t0 DATE>>
-- Output per (cid): holders at t0 (approx., FLOAT sums), top10 share, transfers & active addresses 7d/30d before t0, token age at t0.
-- NOTE: balances use FLOAT64 sums -> small dust errors; treat holder counts as approximate. Dry-run cost guard is in onchain.py.
WITH t AS (SELECT * FROM UNNEST(@pairs)),
tr AS (
  SELECT t.cid, x.from_address AS fa, x.to_address AS ta, SAFE_CAST(x.value AS FLOAT64) AS v, x.block_timestamp AS ts, t.t0
  FROM `bigquery-public-data.crypto_ethereum.token_transfers` x JOIN t ON x.token_address = t.token
  WHERE DATE(x.block_timestamp) <= t.t0
),
legs AS (
  SELECT cid, ta AS addr, v AS d FROM tr UNION ALL SELECT cid, fa AS addr, -v AS d FROM tr
),
bal AS (
  SELECT cid, addr, SUM(d) AS b FROM legs
  WHERE addr NOT IN ('0x0000000000000000000000000000000000000000','0x000000000000000000000000000000000000dead')
  GROUP BY cid, addr
),
pos AS (SELECT cid, addr, b, ROW_NUMBER() OVER (PARTITION BY cid ORDER BY b DESC) AS rk, SUM(b) OVER (PARTITION BY cid) AS tot
        FROM bal WHERE b > 0),
hold AS (SELECT cid, COUNT(*) AS holders, SAFE_DIVIDE(SUM(IF(rk<=10, b, 0)), ANY_VALUE(tot)) AS top10_share,
                SAFE_DIVIDE(SUM(IF(rk<=1, b, 0)), ANY_VALUE(tot)) AS top1_share FROM pos GROUP BY cid),
act AS (
  SELECT cid,
    COUNTIF(DATE(ts) > DATE_SUB(t0, INTERVAL 7 DAY)) AS transfers_7d,
    COUNTIF(DATE(ts) > DATE_SUB(t0, INTERVAL 30 DAY)) AS transfers_30d,
    COUNT(DISTINCT IF(DATE(ts) > DATE_SUB(t0, INTERVAL 30 DAY), fa, NULL)) AS senders_30d,
    DATE_DIFF(ANY_VALUE(t0), DATE(MIN(ts)), DAY) AS token_age_days
  FROM tr GROUP BY cid)
SELECT h.cid, h.holders, h.top10_share, h.top1_share, a.transfers_7d, a.transfers_30d, a.senders_30d, a.token_age_days
FROM hold h JOIN act a USING (cid)
