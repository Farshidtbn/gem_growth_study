-- Dune (DuneSQL). Create a saved query, add a parameter-free list of (cid, blockchain, contract, t0) via a VALUES block
-- (generate it with `python run.py dune-values`), then put the query id in DUNE_QUERY_IDS=holders:<id>.
-- Works for ethereum, bnb, polygon, arbitrum, base, optimism, avalanche_c, solana (tokens.transfers is cross-chain).
WITH pairs(cid, blockchain, contract, t0) AS (
  VALUES (0, 'ethereum', 0x0000000000000000000000000000000000000000, DATE '2020-01-01')  -- <== replace with generated rows
),
tr AS (
  SELECT p.cid, x."from" AS fa, x."to" AS ta, x.amount AS v, x.block_date AS d, p.t0
  FROM tokens.transfers x JOIN pairs p ON x.blockchain = p.blockchain AND x.contract_address = p.contract
  WHERE x.block_date <= p.t0
),
legs AS (SELECT cid, ta AS addr, v AS delta FROM tr UNION ALL SELECT cid, fa, -v FROM tr),
bal AS (SELECT cid, addr, SUM(delta) AS b FROM legs GROUP BY 1,2 HAVING SUM(delta) > 0),
rk AS (SELECT cid, b, ROW_NUMBER() OVER (PARTITION BY cid ORDER BY b DESC) AS r, SUM(b) OVER (PARTITION BY cid) AS tot FROM bal)
SELECT r.cid, COUNT(*) AS holders, SUM(IF(r.r <= 10, r.b, 0)) / MAX(r.tot) AS top10_share
FROM rk r GROUP BY r.cid
