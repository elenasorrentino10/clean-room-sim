"""The room: input checks, k threshold, allowed questions, audit, and a known weakness."""

import json
import shutil

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from room import DIMENSIONS, CleanRoom, RoomError


def _inbox_copy(data, tmp_path):
    inbox = tmp_path / "inbox"
    shutil.copytree(data / "room" / "inbox", inbox)
    return inbox


def test_extra_column_is_refused(data, tmp_path):
    inbox = _inbox_copy(data, tmp_path)
    t = pq.read_table(inbox / "advertiser.parquet")
    pq.write_table(t.append_column("email", pa.array(["x"] * t.num_rows)), inbox / "advertiser.parquet")
    with pytest.raises(RoomError, match="columns"):
        CleanRoom(inbox)


def test_raw_email_as_id_is_refused(data, tmp_path):
    inbox = _inbox_copy(data, tmp_path)
    t = pq.read_table(inbox / "advertiser.parquet")
    hid = t.column("hid").to_pylist()
    hid[0] = "someone@example.com"
    pq.write_table(t.set_column(0, "hid", pa.array(hid)), inbox / "advertiser.parquet")
    with pytest.raises(RoomError, match="HMAC"):
        CleanRoom(inbox)


def test_email_in_an_attribute_is_refused(data, tmp_path):
    inbox = _inbox_copy(data, tmp_path)
    t = pq.read_table(inbox / "publisher.parquet")
    reg = t.column("region").to_pylist()
    reg[3] = "someone@example.com"
    i = t.column_names.index("region")
    pq.write_table(t.set_column(i, "region", pa.array(reg)), inbox / "publisher.parquet")
    with pytest.raises(RoomError, match="email"):
        CleanRoom(inbox)


def test_duplicated_ids_are_refused(data, tmp_path):
    inbox = _inbox_copy(data, tmp_path)
    t = pq.read_table(inbox / "advertiser.parquet")
    pq.write_table(pa.concat_tables([t, t.slice(0, 1)]), inbox / "advertiser.parquet")
    with pytest.raises(RoomError, match="duplicated"):
        CleanRoom(inbox)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(RoomError, match="missing"):
        CleanRoom(tmp_path)


def test_id_is_not_a_question(data):
    room = CleanRoom(data / "room" / "inbox")
    for bad in (["hid"], ["converted"], ["impressions"]):
        with pytest.raises(RoomError):
            room.aggregate(bad)
    with pytest.raises(RoomError):
        room.aggregate([], where={"hid": "abc"})
    with pytest.raises(RoomError):
        room.aggregate([], where={"region": 3})


def test_no_cell_below_k_is_shown(data):
    room = CleanRoom(data / "room" / "inbox", k=200)
    rows = room.aggregate(DIMENSIONS[:5])
    assert any(r["suppressed"] for r in rows)
    for r in rows:
        if r["suppressed"]:
            assert r["users"] is None and r["conversions"] is None
        else:
            assert r["users"] >= 200
        assert set(r) <= set(DIMENSIONS) | {"users", "conversions", "suppressed"}


def test_k_one_shows_everything_and_sums_to_the_match(data):
    room = CleanRoom(data / "room" / "inbox", k=1)
    rows = room.aggregate(["exposed", "region"])
    assert not any(r["suppressed"] for r in rows)
    assert sum(r["users"] for r in rows) == room.overlap()["matched_ids"]


def test_every_question_is_logged(data, tmp_path):
    log = tmp_path / "audit.jsonl"
    room = CleanRoom(data / "room" / "inbox", audit_path=log)
    room.overlap()
    room.aggregate(["exposed"])
    room.aggregate(["region"], where={"exposed": True})
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["question"] for x in lines] == ["overlap", "aggregate", "aggregate"]
    assert lines[2]["where"] == {"exposed": True}


def test_differencing_attack_reveals_a_suppressed_cell(data):
    """Known limit, shown on purpose: two allowed questions, each above k, subtract to a cell below k."""
    k = 50
    room = CleanRoom(data / "room" / "inbox", k=k)
    oracle = CleanRoom(data / "room" / "inbox", k=1)   # only to check the attack, not available to a party
    dims = ["region", "device_type", "watch_bucket"]
    target = next(r for r in room.aggregate(dims) if r["suppressed"])
    outer = {"region": target["region"], "device_type": target["device_type"]}
    q1 = room.aggregate([], where=outer)[0]
    q2 = room.aggregate([], where={**outer, "watch_bucket": {"not": target["watch_bucket"]}})[0]
    assert not q1["suppressed"] and not q2["suppressed"]
    recovered = (q1["users"] - q2["users"], q1["conversions"] - q2["conversions"])
    real = oracle.aggregate([], where={**outer, "watch_bucket": target["watch_bucket"]})[0]
    assert 0 < recovered[0] < k
    assert recovered == (real["users"], real["conversions"])
