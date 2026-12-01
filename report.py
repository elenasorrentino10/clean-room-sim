"""report: run the room questions, compare with the truth, write docs/report.md and two charts.

This is the only script that reads data/truth/, and only to show how far each estimate is from
the effect set in the generator. The room and lift.py never see it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from lift import STRATA_CRM, STRATA_FULL, analyse, stratified_lift  # noqa: E402
from room import CleanRoom  # noqa: E402

K_SWEEP = [10, 25, 50, 100, 200, 400]
# reference palette (dataviz skill, light mode)
BLUE, INK, INK2, GRID, SURFACE = "#2a78d6", "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"


def _style(ax):
    ax.set_facecolor(SURFACE)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def k_sweep(inbox: Path) -> list[dict]:
    out = []
    for k in K_SWEEP:
        room = CleanRoom(inbox, k=k)
        try:
            s = stratified_lift(room.aggregate(["exposed", *STRATA_FULL]), STRATA_FULL)
        except ValueError:          # every group is below k (small data)
            continue
        total = sum(r["users"] for r in room.aggregate(["exposed"]) if r["exposed"] and not r["suppressed"])
        out.append({"k": k, "diff_pp": s["diff_pp"], "ci_pp": s["ci_pp"], "strata_dropped": len(s["dropped"]),
                    "exposed_used_pct": 100 * s["exposed_users_used"] / total})
    return out


def chart_estimates(res: dict, truth: dict, path: Path) -> None:
    rows = [("Naive: exposed vs not exposed", res["naive"]),
            ("Groups: past purchases × device", res["stratified_crm"]),
            ("Groups: + publisher viewing hours", res["stratified_full"])]
    fig, ax = plt.subplots(figsize=(8, 3.2), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    true = truth["true_effect_pp"]
    ax.axvline(true, color=INK2, linestyle="--", linewidth=1.5)
    ax.text(true, len(rows) - 0.35, f" true effect {true:.2f}", color=INK2, fontsize=9, va="bottom")
    for i, (name, r) in enumerate(reversed(rows)):
        lo, hi = r["ci_pp"]
        ax.plot([lo, hi], [i, i], color=BLUE, linewidth=2, solid_capstyle="round")
        ax.plot(r["diff_pp"], i, "o", color=BLUE, markersize=8, markeredgecolor=SURFACE, markeredgewidth=2)
        ax.text(hi + 0.06, i, f"{r['diff_pp']:.2f}", color=INK, fontsize=9, va="center")
    ax.set_yticks(range(len(rows)), [n for n, _ in reversed(rows)], color=INK)
    ax.set_ylim(-0.6, len(rows) - 0.1)
    ax.set_xlim(0, max(r["ci_pp"][1] for _, r in rows) + 0.5)
    ax.set_xlabel("Extra purchases per 100 exposed people (percentage points, 95% CI)", color=INK2, fontsize=9)
    ax.set_title("Campaign lift measured in the clean room vs the true effect (k = 50)",
                 color=INK, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def chart_k(sweep: list[dict], truth: dict, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(8, 3.4), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    _style(ax)
    true = truth["true_effect_pp"]
    ax.axvline(true, color=INK2, linestyle="--", linewidth=1.5)
    ax.text(true, len(sweep) - 0.35, f" true effect {true:.2f}", color=INK2, fontsize=9, va="bottom")
    for i, r in enumerate(reversed(sweep)):
        lo, hi = r["ci_pp"]
        ax.plot([lo, hi], [i, i], color=BLUE, linewidth=2, solid_capstyle="round")
        ax.plot(r["diff_pp"], i, "o", color=BLUE, markersize=8, markeredgecolor=SURFACE, markeredgewidth=2)
        ax.text(hi + 0.06, i, f"{r['diff_pp']:.2f}  ·  {r['exposed_used_pct']:.0f}% of exposed kept",
                color=INK, fontsize=9, va="center")
    ax.set_yticks(range(len(sweep)), [f"k = {r['k']}" for r in reversed(sweep)], color=INK)
    ax.set_ylim(-0.6, len(sweep) - 0.1)
    ax.set_xlim(min(0, min(r["ci_pp"][0] for r in sweep) - 0.2), max(r["ci_pp"][1] for r in sweep) + 1.6)
    ax.set_xlabel("Lift with groups past purchases × device × viewing hours (pp, 95% CI)", color=INK2, fontsize=9)
    ax.set_title("A higher threshold hides more groups and leaves fewer people to compare",
                 color=INK, fontsize=11, loc="left")
    fig.tight_layout()
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)


def _f(x, nd=2):
    return "–" if x is None else f"{x:,.{nd}f}"


def write(data: str | Path = "data", out: str | Path = "docs", k: int = 50) -> dict:
    data, out = Path(data), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    inbox = data / "room" / "inbox"
    room = CleanRoom(inbox, k=k, audit_path=data / "room" / "audit.jsonl")
    res = analyse(room)
    truth = json.loads((data / "truth" / "world_truth.json").read_text())
    sweep = k_sweep(inbox)
    chart_estimates(res, truth, out / "lift.png")
    chart_k(sweep, truth, out / "k_threshold.png")
    (out / "results.json").write_text(json.dumps({"results": res, "k_sweep": sweep, "truth": truth}, indent=2))

    ov, nv, sc, sf = res["overlap"], res["naive"], res["stratified_crm"], res["stratified_full"]
    lines = [
        "# Example report",
        "",
        f"Generated by `report.py` on invented data (seed {truth['seed']}, about {truth['rows']:,} log rows). "
        "These are outputs of the code, not market facts.",
        "",
        "## Match",
        "",
        "| | IDs |",
        "|---|---:|",
        f"| Publisher (registered viewers) | {ov['publisher_ids']:,} |",
        f"| Advertiser (CRM customers) | {ov['advertiser_ids']:,} |",
        f"| In both (matched on the HMAC ID) | {ov['matched_ids']:,} |",
        "",
        f"Truth check: the generator put {truth['matched_people']:,} people in both lists.",
        "",
        f"## Lift (k = {res['k']})",
        "",
        "| Method | Lift (pp) | 95% CI | Relative | Exposed people used | Groups dropped by k |",
        "|---|---:|---|---:|---:|---:|",
        f"| Naive | {_f(nv['diff_pp'])} | {_f(nv['ci_pp'][0])} – {_f(nv['ci_pp'][1])} | "
        f"{_f(nv['relative_pct'], 0)}% | {nv['exposed_users']:,} | 0 |",
        f"| Groups: {' × '.join(STRATA_CRM)} | {_f(sc['diff_pp'])} | {_f(sc['ci_pp'][0])} – {_f(sc['ci_pp'][1])} | "
        f"{_f(sc['relative_pct'], 0)}% | {sc['exposed_users_used']:,} | {len(sc['dropped'])} |",
        f"| Groups: {' × '.join(STRATA_FULL)} | {_f(sf['diff_pp'])} | {_f(sf['ci_pp'][0])} – {_f(sf['ci_pp'][1])} | "
        f"{_f(sf['relative_pct'], 0)}% | {sf['exposed_users_used']:,} | {len(sf['dropped'])} |",
        f"| **True effect (generator)** | **{truth['true_effect_pp']:.2f}** | | | {truth['matched_truly_exposed']:,} "
        "truly exposed | |",
        "",
        f"Naive purchase rates: exposed {nv['exposed_rate_pct']:.2f}%, not exposed {nv['unexposed_rate_pct']:.2f}%. "
        f"Without the campaign the exposed people would have bought at {truth['base_rate_exposed_pct']:.2f}% "
        f"against {truth['base_rate_unexposed_pct']:.2f}% for the others: that gap is the bias.",
        "",
        "![Lift estimates](lift.png)",
        "",
        "## Threshold k: privacy against precision",
        "",
        "| k | Lift (pp) | 95% CI | Groups dropped | Exposed people kept |",
        "|---:|---:|---|---:|---:|",
    ]
    for r in sweep:
        lines.append(f"| {r['k']} | {_f(r['diff_pp'])} | {_f(r['ci_pp'][0])} – {_f(r['ci_pp'][1])} | "
                     f"{r['strata_dropped']} | {r['exposed_used_pct']:.0f}% |")
    lines += ["", "![k threshold](k_threshold.png)", "",
              "## Frequency", "",
              "Purchase rate by measured impressions, compared with people with 0 impressions. "
              "This comparison is naive (no groups), so it carries the same bias as the first row above.", "",
              "| Impressions | People | Purchase rate | Difference vs 0 (pp) | True effect at this frequency (pp) |",
              "|---|---:|---:|---:|---:|"]
    for r in res["frequency"]:
        tf = truth["effect_by_impressions_pp"].get(r["freq_bucket"].rstrip("+"))
        if r["suppressed"]:
            lines.append(f"| {r['freq_bucket']} | < k | – | – | {_f(tf)} |")
        else:
            lines.append(f"| {r['freq_bucket']} | {r['users']:,} | {r['rate_pct']:.2f}% | {_f(r['diff_pp'])} | "
                         f"{_f(tf)}{' (at 5)' if r['freq_bucket'] == '5+' else ''} |")
    lines += ["", f"The room answered {len(room.audit)} questions in this run; each one is in `data/room/audit.jsonl`.", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return res


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Write the example report.")
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="docs")
    ap.add_argument("--k", type=int, default=50)
    a = ap.parse_args(argv)
    write(a.data, a.out, a.k)
    print(Path(a.out) / "report.md")


if __name__ == "__main__":
    main()
