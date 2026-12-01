"""room: the simulated clean room.

It receives the two pseudonymized files, checks them, joins them on the HMAC ID and answers
only aggregate questions. Rules:

- each party may send only the columns agreed in advance (`SCHEMA`);
- IDs must be 64 hex characters (an HMAC-SHA256 digest), so a raw email is rejected;
- a question can group and filter only by the agreed dimensions (`DIMENSIONS`), never by ID;
- every cell with fewer than k matched people is suppressed (numbers replaced by None);
- every question is written to an audit log.

The room never sees the key and cannot reverse the IDs. What it does NOT protect against is
listed in the README ("What this is not").
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import duckdb

SCHEMA = {
    "publisher": {"hid": "VARCHAR", "impressions": "INTEGER", "device_type": "VARCHAR", "region": "VARCHAR",
                  "watch_bucket": "VARCHAR"},
    "advertiser": {"hid": "VARCHAR", "pre_purchases": "INTEGER", "converted": "BOOLEAN"},
}
DIMENSIONS = ["exposed", "freq_bucket", "device_type", "region", "watch_bucket", "pre_bucket"]
DEFAULT_K = 50


class RoomError(ValueError):
    """A file or a question that breaks the rules of the room."""


class CleanRoom:
    def __init__(self, inbox: str | Path, k: int = DEFAULT_K, audit_path: str | Path | None = None):
        if k < 1:
            raise RoomError("k must be at least 1")
        self.k = k
        self.inbox = Path(inbox)
        self.audit_path = Path(audit_path) if audit_path else None
        self.audit: list[dict] = []
        self._con = duckdb.connect()
        for party in SCHEMA:
            self._load(party)
        self._con.execute("""
            CREATE TABLE matched AS
            SELECT
                p.impressions > 0 AS exposed,
                CASE WHEN p.impressions = 0 THEN '0' WHEN p.impressions >= 5 THEN '5+'
                     ELSE CAST(p.impressions AS VARCHAR) END AS freq_bucket,
                p.device_type, p.region, p.watch_bucket,
                CASE WHEN a.pre_purchases >= 2 THEN '2+' ELSE CAST(a.pre_purchases AS VARCHAR) END AS pre_bucket,
                a.converted
            FROM publisher p JOIN advertiser a USING (hid)
        """)

    def _load(self, party: str) -> None:
        path = self.inbox / f"{party}.parquet"
        if not path.exists():
            raise RoomError(f"missing file: {path.name}")
        src = path.as_posix()
        cols = {r[0] for r in self._con.execute(f"DESCRIBE SELECT * FROM read_parquet('{src}')").fetchall()}
        expected = SCHEMA[party]
        if set(cols) != set(expected):
            raise RoomError(f"{party}: columns {sorted(cols)} differ from the agreed {sorted(expected)}")
        casts = ", ".join(f"CAST({c} AS {t}) AS {c}" for c, t in expected.items())
        self._con.execute(f"CREATE TABLE {party} AS SELECT {casts} FROM read_parquet('{src}')")
        bad = self._con.execute(
            f"SELECT count(*) FROM {party} WHERE NOT regexp_full_match(hid, '[0-9a-f]{{64}}')").fetchone()[0]
        if bad:
            raise RoomError(f"{party}: {bad} IDs are not 64-character HMAC digests")
        dup = self._con.execute(f"SELECT count(*) - count(DISTINCT hid) FROM {party}").fetchone()[0]
        if dup:
            raise RoomError(f"{party}: {dup} duplicated IDs")
        for c, t in expected.items():
            if t == "VARCHAR" and c != "hid":
                hit = self._con.execute(f"SELECT count(*) FROM {party} WHERE {c} LIKE '%@%'").fetchone()[0]
                if hit:
                    raise RoomError(f"{party}: column {c} contains something that looks like an email")

    # --- questions ------------------------------------------------------------------------------
    def overlap(self) -> dict:
        """Size of each file and of the match (each number subject to the k threshold)."""
        q = self._con.execute("SELECT (SELECT count(*) FROM publisher), (SELECT count(*) FROM advertiser), "
                              "(SELECT count(*) FROM matched)").fetchone()
        res = {name: (v if v >= self.k else None)
               for name, v in zip(["publisher_ids", "advertiser_ids", "matched_ids"], q)}
        self._log("overlap", [], {}, 1, int(any(v is None for v in res.values())))
        return res

    def aggregate(self, by: list[str], where: dict | None = None) -> list[dict]:
        """People and conversions per cell. `where` maps a dimension to a value, or to {"not": value}.

        Cells with fewer than k people come back with users = conversions = None and suppressed = True.
        """
        by = list(by)
        where = dict(where or {})
        for d in by + list(where):
            if d not in DIMENSIONS:
                raise RoomError(f"'{d}' is not an allowed dimension: {DIMENSIONS}")
        clauses, params = [], []
        for d, v in where.items():
            neg = isinstance(v, dict)
            val = v["not"] if neg else v
            if not isinstance(val, (str, bool)):
                raise RoomError(f"filter value for '{d}' must be a string or a boolean")
            clauses.append(f"{d} {'<>' if neg else '='} ?")
            params.append(val)
        sel = ", ".join(by + ["count(*) AS users", "sum(CAST(converted AS INTEGER)) AS conversions"])
        sql = f"SELECT {sel} FROM matched"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        if by:
            sql += " GROUP BY " + ", ".join(by) + " ORDER BY " + ", ".join(by)
        rows = self._con.execute(sql, params).fetchall()
        out, suppressed = [], 0
        for r in rows:
            cell = dict(zip(by, r[:len(by)]))
            users, conv = int(r[-2]), int(r[-1] or 0)
            if users < self.k:
                suppressed += 1
                cell.update(users=None, conversions=None, suppressed=True)
            else:
                cell.update(users=users, conversions=conv, suppressed=False)
            out.append(cell)
        self._log("aggregate", by, where, len(out), suppressed)
        return out

    def _log(self, kind: str, by: list[str], where: dict, cells: int, suppressed: int) -> None:
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "question": kind, "by": by,
                 "where": where, "cells": cells, "suppressed": suppressed}
        self.audit.append(entry)
        if self.audit_path:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Open the clean room and print the overlap.")
    ap.add_argument("--data", default="data")
    ap.add_argument("--k", type=int, default=DEFAULT_K)
    a = ap.parse_args(argv)
    room = CleanRoom(Path(a.data) / "room" / "inbox", k=a.k, audit_path=Path(a.data) / "room" / "audit.jsonl")
    print(json.dumps(room.overlap(), indent=2))
    print(json.dumps(room.aggregate(["exposed"]), indent=2))


if __name__ == "__main__":
    main()
