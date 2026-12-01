"""Lift: the arithmetic on hand-made cells, then the behaviour on generated data."""

import json

import pytest

import report
from lift import analyse, frequency_curve, naive_lift, stratified_lift
from room import CleanRoom


def cell(exposed, users, conv, **dims):
    return {"exposed": exposed, "users": users, "conversions": conv, "suppressed": False, **dims}


def test_naive_lift_arithmetic():
    r = naive_lift([cell(True, 1000, 60), cell(False, 2000, 80)])
    assert r["diff_pp"] == pytest.approx(2.0)
    assert r["relative_pct"] == pytest.approx(50.0)
    lo, hi = r["ci_pp"]
    assert lo < 2.0 < hi


def test_stratified_lift_removes_a_simpson_paradox():
    """Inside each group exposure changes nothing; the naive comparison sees a big effect."""
    rows = [cell(True, 1000, 100, g="heavy"), cell(False, 100, 10, g="heavy"),
            cell(True, 100, 1, g="light"), cell(False, 1000, 10, g="light")]
    naive = naive_lift([cell(True, 1100, 101), cell(False, 1100, 20)])
    strat = stratified_lift(rows, ["g"])
    assert naive["diff_pp"] > 7
    assert strat["diff_pp"] == pytest.approx(0.0, abs=1e-12)


def test_suppressed_groups_are_dropped_and_counted():
    rows = [cell(True, 500, 50, g="a"), cell(False, 500, 25, g="a"),
            cell(True, 300, 30, g="b"),
            {"exposed": False, "users": None, "conversions": None, "suppressed": True, "g": "b"}]
    r = stratified_lift(rows, ["g"])
    assert r["dropped"] == [{"g": "b"}]
    assert r["exposed_users_used"] == 500
    assert r["exposed_users_dropped_known"] == 300
    assert r["diff_pp"] == pytest.approx(5.0)


def test_naive_refuses_a_suppressed_side():
    with pytest.raises(ValueError):
        naive_lift([cell(True, 1000, 60), {"exposed": False, "users": None, "conversions": None,
                                           "suppressed": True}])


def test_frequency_curve_marks_suppressed_buckets():
    rows = [{"freq_bucket": "0", "users": 1000, "conversions": 30, "suppressed": False},
            {"freq_bucket": "1", "users": 500, "conversions": 20, "suppressed": False},
            {"freq_bucket": "5+", "users": None, "conversions": None, "suppressed": True}]
    out = frequency_curve(rows)
    assert out[0]["diff_pp"] == pytest.approx(1.0)
    assert out[1] == {"freq_bucket": "5+", "suppressed": True}


def test_confounding_inflates_the_naive_lift(data):
    """Generated data: exposed people already buy more, so the naive lift overshoots the truth."""
    truth = json.loads((data / "truth" / "world_truth.json").read_text())
    assert truth["base_rate_exposed_pct"] > truth["base_rate_unexposed_pct"] + 0.5
    res = analyse(CleanRoom(data / "room" / "inbox"))
    assert res["naive"]["diff_pp"] > truth["true_effect_pp"]
    assert abs(res["stratified_full"]["diff_pp"] - truth["true_effect_pp"]) < \
        abs(res["naive"]["diff_pp"] - truth["true_effect_pp"])


def test_without_confounding_the_naive_interval_covers_the_truth(data_random):
    truth = json.loads((data_random / "truth" / "world_truth.json").read_text())
    lo, hi = analyse(CleanRoom(data_random / "room" / "inbox"))["naive"]["ci_pp"]
    assert lo <= truth["true_effect_pp"] <= hi


def test_report_writes_files(data, tmp_path):
    report.write(data, tmp_path)
    for name in ("report.md", "lift.png", "k_threshold.png", "results.json"):
        assert (tmp_path / name).stat().st_size > 0
