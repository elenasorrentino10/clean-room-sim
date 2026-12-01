"""world: the invented world behind the two companies (generator only).

A real clean room has no such step: each company already owns its data. Here one script
invents both sides from the same people, so that the true effect of the campaign is known.

What it writes (inside --out, default ./data):
    publisher/logs/...            ad server logs from adserver-log-analyzer's loggen (seed 42)
    publisher/campaigns.json      flight dates, caps, publishers
    publisher/accounts.parquet    registered viewers: account_id, email, device_type, region,
                                  hours watched in the weeks before the flight
    publisher/devices.parquet     device IDs seen with a login: device_id -> account_id
    advertiser/crm.parquet        customers: email, purchases before the flight, purchase after it
    truth/                        what only the generator knows (never given to the room)

The publisher and the advertiser folders are the only inputs the two parties use.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from third_party import loggen

TARGET = "C2"                 # the campaign whose effect is measured
LOGIN_RATE = [0.70, 0.60, 0.45]   # share of devices with a logged-in account, by type (ctv, mobile, desktop)
CRM_SHARE = 0.45              # share of the publisher's audience that is also a customer of the advertiser
CRM_ONLY_SHARE = 0.15         # extra customers who never use the publisher (relative to the audience size)
PRE_PERIODS = 12              # history window before the flight, in periods as long as the flight
MAX_EFFECT = 0.012            # largest possible uplift of the purchase probability (1.2 points)
WATCH_HOURS_PER_LAMBDA = 6.0  # pre-flight viewing hours per unit of latent interest
DOMAINS = ["example.com", "example.org", "example.net"]   # reserved for examples (RFC 2606)


def interest(lam: np.ndarray) -> np.ndarray:
    """Interest in the content where the campaign runs, from 0 to 1."""
    return 1.0 - np.exp(-lam / 2.0)


def base_rate(lam: np.ndarray, dev_type: np.ndarray) -> np.ndarray:
    """Probability of a purchase in one period without the campaign. Heavier viewers buy more."""
    return 0.015 + 0.04 * interest(lam) + 0.005 * (dev_type == 0)


def effect(d: np.ndarray) -> np.ndarray:
    """Extra purchase probability after d impressions: grows with frequency and saturates."""
    return MAX_EFFECT * (1.0 - 0.5 ** np.asarray(d, float))


def replay(rows: int, seed: int, days: int, dirt: loggen.Dirt,
           campaigns: list[loggen.Campaign] | None = None) -> dict:
    """Replay the random draws of loggen.generate to get, for every physical device, its type,
    region, ID reset flag, latent interest (gamma draw) and delivered impressions per campaign.

    loggen does not export these values; replaying the same generator with the same seed gives
    them back exactly. `build` checks the replay against loggen's own truth file.
    """
    campaigns = campaigns or loggen.CAMPAIGNS
    rng = np.random.default_rng(seed)
    n_dev = loggen._calibrate_devices(rows, seed, campaigns, dirt)
    dev_type = rng.choice(3, n_dev, p=loggen.DEVICE_MIX).astype(np.int8)
    region = rng.choice(5, n_dev, p=loggen.REGION_MIX).astype(np.int8)
    reset = (dev_type == 0) & (rng.random(n_dev) < dirt.reset_share_ctv)
    leak = rng.random(n_dev) < dirt.leak_share
    lam, delivered = {}, {}
    for c in campaigns:
        g = rng.gamma(c.k, c.mean / c.k, n_dev)   # same order of draws as loggen._latent
        n = rng.poisson(g)
        lam[c.id] = g
        delivered[c.id] = loggen._deliver(n, c, leak, reset)
    return dict(n_dev=n_dev, dev_type=dev_type, region=region, reset=reset, lam=lam, delivered=delivered)


def device_ids(person: np.ndarray, reset: np.ndarray, days: int) -> tuple[np.ndarray, np.ndarray]:
    """All device IDs that loggen gives to these physical devices (one per day for reset devices)."""
    keep = person[~reset[person]]
    ids = [loggen._pseudo_id(keep.astype(np.int64) + 1)]
    owners = [keep]
    rs = person[reset[person]]
    if rs.size:
        day = np.tile(np.arange(days, dtype=np.int64), rs.size)
        own = np.repeat(rs, days)
        ids.append(loggen._pseudo_id(1_000_000_000 + own.astype(np.int64) * days + day))
        owners.append(own)
    return np.concatenate(ids), np.concatenate(owners)


def _messy(rng: np.random.Generator, emails: np.ndarray, styles: list[str]) -> list[str]:
    """Write the same address the way a real form might store it (case, spaces)."""
    pick = rng.integers(0, len(styles), emails.size)
    out = []
    for e, s in zip(emails, pick):
        style = styles[s]
        if style == "upper":
            e = e.upper()
        elif style == "title":
            e = e.capitalize()
        elif style == "space":
            e = f"  {e} "
        out.append(e)
    return out


def build(out: str | Path = "data", rows: int = 5_000_000, seed: int = 42, days: int = 14,
          confounding: bool = True, clean_logs: bool = False, verbose: bool = False) -> dict:
    """Generate both parties' data and the truth. Returns the truth summary."""
    out = Path(out)
    for sub in ("publisher", "advertiser", "truth", "room"):
        shutil.rmtree(out / sub, ignore_errors=True)
    pub, adv, tru = out / "publisher", out / "advertiser", out / "truth"
    dirt = loggen.CLEAN if clean_logs else loggen.Dirt()

    log_truth = loggen.generate(rows, seed, pub, days=days, dirt=dirt, verbose=verbose)
    tru.mkdir(parents=True)
    shutil.move(str(pub / "truth.json"), str(tru / "loggen_truth.json"))

    w = replay(rows, seed, days, dirt)
    n = w["n_dev"]
    if n != log_truth["physical_devices"] or any(
            int(w["delivered"][c.id].sum()) != log_truth["campaigns"][c.id]["impressions_generated"]
            for c in loggen.CAMPAIGNS):
        raise RuntimeError("replay of loggen does not match its truth file")

    rng = np.random.default_rng(seed + 1000)
    person = np.arange(n)
    logged = rng.random(n) < np.array(LOGIN_RATE)[w["dev_type"]]
    in_crm = rng.random(n) < CRM_SHARE
    emails = np.array([f"viewer{i:07d}@{DOMAINS[i % 3]}" for i in person])

    # --- publisher: registered accounts and the device IDs they logged in from ---------------
    acc = person[logged]
    # hours spent on the content where the campaign runs, in the weeks before the flight:
    # a noisy measure of the same interest that drives exposure (and, with confounding, purchases)
    watch = rng.poisson(WATCH_HOURS_PER_LAMBDA * w["lam"][TARGET])
    pq.write_table(pa.table({
        "account_id": pa.array(acc, pa.int64()),
        "email": pa.array(_messy(rng, emails[acc], ["plain", "plain", "upper", "space"])),
        "device_type": pa.array(np.array(loggen.DEVICE_TYPES)[w["dev_type"][acc]]),
        "region": pa.array(np.array(loggen.REGIONS)[w["region"][acc]]),
        "watch_hours_pre": pa.array(watch[acc], pa.int32()),
    }), pub / "accounts.parquet")
    ids, owners = device_ids(acc, w["reset"], days)
    pq.write_table(pa.table({"device_id": pa.array(ids, pa.int64()),
                             "account_id": pa.array(owners, pa.int64())}), pub / "devices.parquet")

    # --- advertiser: purchases before and after the flight -----------------------------------
    d = w["delivered"][TARGET]
    lam = w["lam"][TARGET]
    lam_for_sales = lam if confounding else rng.permutation(lam)
    p0 = base_rate(lam_for_sales, w["dev_type"])
    pre = rng.poisson(PRE_PERIODS * p0)
    u = rng.random(n)
    y0 = u < p0                      # purchase without the campaign
    y1 = u < p0 + effect(d)          # purchase with the campaign actually delivered
    cust = person[in_crm]
    n_extra = int(round(CRM_ONLY_SHARE * n))
    lam_x = rng.gamma(1.5, 2.0 / 1.5, n_extra)
    p0_x = base_rate(lam_x, rng.choice(3, n_extra, p=loggen.DEVICE_MIX))
    extra_emails = np.array([f"shopper{j:07d}@{DOMAINS[j % 3]}" for j in range(n_extra)])
    crm_emails = np.concatenate([emails[cust], extra_emails])
    order = rng.permutation(crm_emails.size)
    adv.mkdir(parents=True)
    pq.write_table(pa.table({
        "email": pa.array(_messy(rng, crm_emails[order], ["plain", "title", "space"])),
        "pre_purchases": pa.array(np.concatenate([pre[cust], rng.poisson(PRE_PERIODS * p0_x)])[order], pa.int32()),
        "converted": pa.array(np.concatenate([y1[cust], rng.random(n_extra) < p0_x])[order]),
    }), adv / "crm.parquet")

    # --- truth --------------------------------------------------------------------------------
    matched = logged & in_crm
    exp = matched & (d > 0)
    truth = {
        "note": "Known only because the data is synthetic. Never given to the clean room.",
        "seed": seed, "rows": rows, "target_campaign": TARGET, "confounding": confounding,
        "clean_logs": clean_logs,
        "people": int(n), "publisher_accounts": int(logged.sum()), "crm_customers": int(crm_emails.size),
        "matched_people": int(matched.sum()),
        "matched_truly_exposed": int(exp.sum()),
        "true_effect_pp": float(effect(d[exp]).mean() * 100),
        "true_effect_realized_pp": float((y1[exp].astype(float) - y0[exp]).mean() * 100),
        "base_rate_exposed_pct": float(p0[exp].mean() * 100),
        "base_rate_unexposed_pct": float(p0[matched & (d == 0)].mean() * 100),
        "effect_by_impressions_pp": {str(f): float(effect(f) * 100) for f in range(1, 6)},
    }
    (tru / "world_truth.json").write_text(json.dumps(truth, indent=2))
    pq.write_table(pa.table({
        "person": pa.array(person, pa.int64()), "email": pa.array(emails), "logged_in": pa.array(logged),
        "in_crm": pa.array(in_crm), "delivered": pa.array(d, pa.int32()), "base_rate": pa.array(p0),
        "converted": pa.array(y1),
    }), tru / "people.parquet")
    if verbose:
        print(f"{n:,} people, {logged.sum():,} publisher accounts, {crm_emails.size:,} CRM customers, "
              f"{matched.sum():,} in both")
    return truth


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Invent the publisher's and the advertiser's data (seed 42).")
    ap.add_argument("--rows", type=int, default=5_000_000, help="approximate number of log rows")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data")
    ap.add_argument("--no-confounding", action="store_true",
                    help="purchases do not depend on viewing interest (exposure is as good as random)")
    ap.add_argument("--clean-logs", action="store_true", help="logs without duplicates, bots or ID resets")
    a = ap.parse_args(argv)
    build(a.out, a.rows, a.seed, confounding=not a.no_confounding, clean_logs=a.clean_logs, verbose=True)


if __name__ == "__main__":
    main()
