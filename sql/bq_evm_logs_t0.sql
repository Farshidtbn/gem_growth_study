-- BigQuery, Google Blockchain Analytics logs (non-Ethereum EVM chains). Placeholders are filled by the notebook:
--   {DATASET} e.g. bigquery-public-data.goog_blockchain_polygon_mainnet_us   {PAIRS} array of STRUCT<cid INT64, token STRING, t0 DATE>   {SINCE} start of scan window
-- ERC-20 Transfer(from,to,value): topic0 = ddf252ad..., 3 topics. Values are decoded from hex with ~52-bit precision (balances are approximate).
WITH t AS (SELECT * FROM UNNEST({PAIRS})),
tr AS (
  SELECT t.cid, t.t0,
         CONCAT('0x', SUBSTR(l.topics[OFFSET(1)], 27)) AS fa,
         CONCAT('0x', SUBSTR(l.topics[OFFSET(2)], 27)) AS ta,
         LTRIM(SUBSTR(l.data, 3), '0') AS h,
         l.block_timestamp AS ts
  FROM `{DATASET}.logs` l JOIN t ON l.address = t.token
  WHERE l.block_timestamp >= TIMESTAMP('{SINCE}')
    AND ARRAY_LENGTH(l.topics) = 3
    AND l.topics[OFFSET(0)] = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
    AND DATE(l.block_timestamp) <= t.t0
),
val AS (
  SELECT cid, t0, fa, ta, ts,
         IF(h = '', 0.0, IF(LENGTH(h) <= 13, CAST(SAFE_CAST(CONCAT('0x', h) AS INT64) AS FLOAT64),
            CAST(SAFE_CAST(CONCAT('0x', SUBSTR(h, 1, 13)) AS INT64) AS FLOAT64) * POW(16, LENGTH(h) - 13))) AS v
  FROM tr
),
legs AS (SELECT cid, ta AS addr, v AS d FROM val UNION ALL SELECT cid, fa AS addr, -v AS d FROM val),
bal AS (SELECT cid, addr, SUM(d) AS b FROM legs
        WHERE addr NOT IN ('0x0000000000000000000000000000000000000000','0x000000000000000000000000000000000000dead') GROUP BY cid, addr),
tot AS (SELECT cid, SUM(IF(b > 0, b, 0)) AS s FROM bal GROUP BY cid),
pos AS (SELECT b.cid, b.addr, b.b, ROW_NUMBER() OVER (PARTITION BY b.cid ORDER BY b.b DESC) AS rk, t.s
        FROM bal b JOIN tot t USING (cid) WHERE b.b > 1e-9 * t.s),
hold AS (SELECT cid, COUNT(*) AS holders, SAFE_DIVIDE(SUM(IF(rk <= 10, b, 0)), ANY_VALUE(s)) AS top10_share,
                SAFE_DIVIDE(SUM(IF(rk <= 1, b, 0)), ANY_VALUE(s)) AS top1_share FROM pos GROUP BY cid),
act AS (SELECT cid,
          COUNTIF(DATE(ts) > DATE_SUB(t0, INTERVAL 7 DAY)) AS transfers_7d,
          COUNTIF(DATE(ts) > DATE_SUB(t0, INTERVAL 30 DAY)) AS transfers_30d,
          COUNT(DISTINCT IF(DATE(ts) > DATE_SUB(t0, INTERVAL 30 DAY), fa, NULL)) AS senders_30d,
          DATE_DIFF(ANY_VALUE(t0), DATE(MIN(ts)), DAY) AS token_age_days
        FROM val GROUP BY cid)
SELECT h.cid, h.holders, h.top10_share, h.top1_share, a.transfers_7d, a.transfers_30d, a.senders_30d, a.token_age_days
FROM hold h JOIN act a USING (cid)
