import json, sqlite3, zlib
from .config import DB_PATH

SCHEMA = """
create table if not exists jobs(stage text, key text, note text, primary key(stage,key));
create table if not exists http_cache(k text primary key, ts real, body text);
create table if not exists snapshots(day integer, cid integer, symbol text, name text, slug text, rank integer,
  price real, vol real, mcap real, circ real, maxs real, pairs integer, primary key(day,cid));
create index if not exists ix_snap_cid on snapshots(cid, day);
create table if not exists coins(cid integer primary key, symbol text, name text, slug text, first_day integer, last_day integer, best_rank integer);
create table if not exists price_blobs(cid integer primary key, src text, n integer, blob blob);
create table if not exists gecko(cid integer primary key, gid text, meta text);
create table if not exists llama(cid integer, day integer, tvl real, fees real, rev real, dex real, primary key(cid,day));
create table if not exists llama_map(cid integer primary key, kind text, slugs text, category text);
create table if not exists raises(name text, day integer, amount real, round text, sector text, leads text);
create table if not exists listings(venue text, kind text, symbol text, day integer, src text);
create index if not exists ix_list on listings(symbol);
create table if not exists github(cid integer primary key, repo text, created integer, commits_pre integer,
  commits_90 integer, contributors integer, stars integer);
create table if not exists regime(day integer, k text, v real, primary key(day,k));
create table if not exists extras(cid integer, k text, v text, primary key(cid,k));
create table if not exists dex_pools(day integer, net text, pool text, base text, name text, created text, price real, liq real,
  fdv real, mcap real, vol24 real, tx24 integer, buyers24 integer, kind text, primary key(day,net,pool,kind));
create table if not exists dex_holders(day integer, net text, token text, holders integer, top1 real, top10 real, lp_count integer,
  honeypot integer, buy_tax real, sell_tax real, mintable integer, owner_pct real, creator_pct real, primary key(day,net,token));
create table if not exists dex_ohlcv(net text, pool text, upd integer, blob blob, primary key(net,pool));
create table if not exists entries(cid integer primary key, t0 integer, era text, macro text, feats text, labels text);
"""


class DB:
    def __init__(self, path=None):
        self.c = sqlite3.connect(str(path or DB_PATH), timeout=120)
        self.c.execute("pragma journal_mode=wal")
        self.c.execute("pragma synchronous=normal")
        self.c.executescript(SCHEMA)

    def q(self, sql, a=()):
        return self.c.execute(sql, a).fetchall()

    def x(self, sql, a=()):
        return self.c.execute(sql, a)

    def many(self, sql, rows):
        self.c.executemany(sql, rows)

    def commit(self):
        self.c.commit()

    # ---- resumable job bookkeeping ----
    def done(self, stage, key):
        return bool(self.q("select 1 from jobs where stage=? and key=?", (stage, str(key))))

    def mark(self, stage, key, note=""):
        self.x("insert or replace into jobs values(?,?,?)", (stage, str(key), note))

    # ---- price blobs: [[day,o,h,l,c,vol,mcap],...] compressed ----
    def put_prices(self, cid, rows, src):
        old = {r[0]: r for r in self.get_prices(cid)}
        for r in rows:
            old[r[0]] = r
        merged = [old[k] for k in sorted(old)]
        blob = zlib.compress(json.dumps(merged, separators=(",", ":")).encode())
        self.x("insert or replace into price_blobs values(?,?,?,?)", (cid, src, len(merged), blob))

    def get_prices(self, cid):
        r = self.q("select blob from price_blobs where cid=?", (cid,))
        return json.loads(zlib.decompress(r[0][0])) if r else []

    def build_coins(self):
        self.x("delete from coins")
        self.x("""insert into coins select cid, max(symbol), max(name), max(slug), min(day), max(day), min(rank)
                  from snapshots group by cid""")
        self.commit()
