"""advertiser: what the advertiser sends to the clean room.

Input (its own data): the CRM, with purchases before the flight and after it.
Output: room/inbox/advertiser.parquet with one row per customer:
    hid             HMAC of the customer email
    pre_purchases   purchases in the 12 periods before the flight
    converted       bought at least once in the period after the flight start
No email, no name, no order details leave the advertiser.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from idhash import load_or_create_key, pseudonymize


def run(data: str | Path = "data", key_file: str | Path | None = None) -> Path:
    data = Path(data)
    key = load_or_create_key(key_file or data / "shared.key")
    crm = pq.read_table(data / "advertiser" / "crm.parquet")
    out = pa.table({"hid": pseudonymize(crm.column("email").to_pylist(), key),
                    "pre_purchases": crm.column("pre_purchases"),
                    "converted": crm.column("converted")})
    inbox = data / "room" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / "advertiser.parquet"
    pq.write_table(out, path)
    return path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Advertiser side: pseudonymize the CRM.")
    ap.add_argument("--data", default="data")
    ap.add_argument("--key-file", default=None, help="shared secret (default: <data>/shared.key)")
    a = ap.parse_args(argv)
    print(run(a.data, a.key_file))


if __name__ == "__main__":
    main()
