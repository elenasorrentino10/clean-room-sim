"""publisher: what the publisher sends to the clean room.

Input (its own data): ad server logs, registered accounts, device IDs seen with a login.
Output: room/inbox/publisher.parquet with one row per registered account:
    hid           HMAC of the account email
    impressions   impressions of the target campaign measured on the logs (0 = not exposed)
    device_type   main device of the account
    region        broad region (5 values)
    watch_bucket  hours watched on the campaign's content before the flight, in 4 bands
No email, no device ID, no timestamps and no exact viewing hours leave the publisher.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from idhash import load_or_create_key, pseudonymize

TARGET = "C2"


def measured_impressions(pub: Path, campaign: str = TARGET) -> pa.Table:
    """Impressions per account: valid timestamps, one per request ID, only device IDs with a login.

    Bots and devices without a login drop out because they have no account.
    Rows without a device ID cannot be attributed to anyone and are lost.
    """
    cfg = json.loads((pub / "campaigns.json").read_text())
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    logs = (pub / "logs" / "*" / "*.parquet").as_posix()
    res = con.sql(f"""
        WITH imp AS (
            SELECT DISTINCT request_id, device_id
            FROM read_parquet('{logs}', hive_partitioning = true)
            WHERE event = 'impression' AND campaign_id = ? AND device_id IS NOT NULL
              AND ts >= CAST(? AS DATE) AND ts < CAST(? AS DATE) + INTERVAL 1 DAY
        ),
        per_account AS (
            SELECT d.account_id, count(*) AS impressions
            FROM imp JOIN read_parquet('{(pub / "devices.parquet").as_posix()}') d USING (device_id)
            GROUP BY d.account_id
        )
        SELECT a.account_id, a.email, coalesce(p.impressions, 0)::INTEGER AS impressions,
               a.device_type, a.region,
               CASE WHEN a.watch_hours_pre < 5 THEN '0-4' WHEN a.watch_hours_pre < 10 THEN '5-9'
                    WHEN a.watch_hours_pre < 20 THEN '10-19' ELSE '20+' END AS watch_bucket
        FROM read_parquet('{(pub / "accounts.parquet").as_posix()}') a
        LEFT JOIN per_account p USING (account_id)
        ORDER BY a.account_id
    """, params=[campaign, cfg["flight_start"], cfg["flight_end"]])
    # DuckDB 2.x renamed .arrow() to .to_arrow_table()
    fetch = getattr(res, "to_arrow_table", None) or res.arrow
    return fetch()


def run(data: str | Path = "data", key_file: str | Path | None = None) -> Path:
    data = Path(data)
    key = load_or_create_key(key_file or data / "shared.key")
    t = measured_impressions(data / "publisher")
    hid = pseudonymize(t.column("email").to_pylist(), key)
    out = pa.table({"hid": hid, "impressions": t.column("impressions"),
                    "device_type": t.column("device_type"), "region": t.column("region"),
                    "watch_bucket": t.column("watch_bucket")})
    inbox = data / "room" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / "publisher.parquet"
    pq.write_table(out, path)
    return path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Publisher side: measure exposure and pseudonymize.")
    ap.add_argument("--data", default="data")
    ap.add_argument("--key-file", default=None, help="shared secret (default: <data>/shared.key)")
    a = ap.parse_args(argv)
    print(run(a.data, a.key_file))


if __name__ == "__main__":
    main()
