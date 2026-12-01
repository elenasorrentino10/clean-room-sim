"""lift: campaign lift from the aggregates the clean room returns.

Everything here works on cells (people and conversions per group), never on people.

- naive lift: purchase rate of exposed minus purchase rate of not exposed;
- stratified lift: the same difference inside groups of similar people, averaged with the number
  of exposed people as weights (effect on the exposed). Two versions: groups built only from
  purchases before the flight and device type, and groups that also use the publisher's viewing
  history. Groups where either side was suppressed by the k threshold are dropped and counted;
- frequency curve: purchase rate by number of impressions.

Confidence intervals: normal approximation for a difference of two proportions (95%).
"""

from __future__ import annotations

import math

Z95 = 1.959964


def _diff(e_users: int, e_conv: int, u_users: int, u_conv: int) -> tuple[float, float, float, float]:
    pe, pu = e_conv / e_users, u_conv / u_users
    se = math.sqrt(pe * (1 - pe) / e_users + pu * (1 - pu) / u_users)
    return pe, pu, pe - pu, se


def _pack(d: float, se: float, base: float, **extra) -> dict:
    return {"diff_pp": 100 * d, "ci_pp": [100 * (d - Z95 * se), 100 * (d + Z95 * se)],
            "relative_pct": 100 * d / base if base else None, **extra}


def naive_lift(rows: list[dict]) -> dict:
    """Rows from room.aggregate(["exposed"])."""
    cell = {r["exposed"]: r for r in rows}
    e, u = cell.get(True), cell.get(False)
    if not e or not u or e["suppressed"] or u["suppressed"]:
        raise ValueError("exposed or unexposed group is missing or suppressed")
    pe, pu, d, se = _diff(e["users"], e["conversions"], u["users"], u["conversions"])
    return _pack(d, se, pu, exposed_users=e["users"], unexposed_users=u["users"],
                 exposed_rate_pct=100 * pe, unexposed_rate_pct=100 * pu)


def stratified_lift(rows: list[dict], strata: list[str]) -> dict:
    """Rows from room.aggregate(["exposed", *strata])."""
    groups: dict[tuple, dict] = {}
    for r in rows:
        groups.setdefault(tuple(r[s] for s in strata), {})[r["exposed"]] = r
    w_sum = d_sum = var_sum = base_sum = 0.0
    used, dropped, dropped_exposed = [], [], 0
    for key, g in sorted(groups.items(), key=lambda kv: str(kv[0])):
        e, u = g.get(True), g.get(False)
        if not e or not u or e["suppressed"] or u["suppressed"]:
            dropped.append(dict(zip(strata, key)))
            if e and not e["suppressed"]:
                dropped_exposed += e["users"]
            continue
        pe, pu, d, se = _diff(e["users"], e["conversions"], u["users"], u["conversions"])
        w = e["users"]
        w_sum += w
        d_sum += w * d
        var_sum += (w * se) ** 2
        base_sum += w * pu
        used.append({**dict(zip(strata, key)), "exposed_users": e["users"], "unexposed_users": u["users"],
                     "diff_pp": 100 * d})
    if not w_sum:
        raise ValueError("no stratum has both groups above the threshold")
    d, se, base = d_sum / w_sum, math.sqrt(var_sum) / w_sum, base_sum / w_sum
    return _pack(d, se, base, strata=strata, used=used, dropped=dropped,
                 exposed_users_used=int(w_sum), exposed_users_dropped_known=dropped_exposed)


def frequency_curve(rows: list[dict]) -> list[dict]:
    """Rows from room.aggregate(["freq_bucket"]). Difference of each bucket from bucket '0'."""
    cell = {r["freq_bucket"]: r for r in rows}
    zero = cell.get("0")
    out = []
    for b in ["1", "2", "3", "4", "5+"]:
        r = cell.get(b)
        if r is None:
            continue
        if r["suppressed"] or not zero or zero["suppressed"]:
            out.append({"freq_bucket": b, "suppressed": True})
            continue
        pe, pu, d, se = _diff(r["users"], r["conversions"], zero["users"], zero["conversions"])
        out.append({"freq_bucket": b, "suppressed": False, "users": r["users"], "rate_pct": 100 * pe,
                    **_pack(d, se, pu)})
    return out


STRATA_CRM = ["pre_bucket", "device_type"]                    # what the advertiser knows + device
STRATA_FULL = ["pre_bucket", "device_type", "watch_bucket"]   # + the publisher's viewing history


def analyse(room) -> dict:
    """Ask the room only the questions needed and compute the results."""
    return {
        "k": room.k,
        "overlap": room.overlap(),
        "naive": naive_lift(room.aggregate(["exposed"])),
        "stratified_crm": stratified_lift(room.aggregate(["exposed", *STRATA_CRM]), STRATA_CRM),
        "stratified_full": stratified_lift(room.aggregate(["exposed", *STRATA_FULL]), STRATA_FULL),
        "frequency": frequency_curve(room.aggregate(["freq_bucket"])),
    }
