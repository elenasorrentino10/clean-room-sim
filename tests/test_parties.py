"""The two parties: matching rule, what leaves each company, link with loggen."""

import json
import shutil

import numpy as np
import pyarrow.parquet as pq
import pytest

import advertiser
import publisher
import world
from idhash import normalize, pseudonymize
from lift import analyse
from room import SCHEMA, CleanRoom

KEY = b"k" * 32


def test_same_email_written_differently_gives_same_id():
    variants = ["viewer0000001@example.org", "  VIEWER0000001@EXAMPLE.ORG ", "Viewer0000001@example.org"]
    ids = pseudonymize(variants, KEY)
    assert len(set(ids)) == 1 and len(ids[0]) == 64


def test_without_normalization_the_match_is_lost():
    ids = pseudonymize(["a@example.com", "A@example.com"], KEY, normalized=False)
    assert ids[0] != ids[1]


def test_id_depends_on_the_key():
    assert pseudonymize(["a@example.com"], KEY) != pseudonymize(["a@example.com"], b"x" * 32)


def test_short_key_is_refused():
    with pytest.raises(ValueError):
        pseudonymize(["a@example.com"], b"short")


def test_normalize():
    assert normalize("  Some.One@Example.COM ") == "some.one@example.com"


def test_replay_matches_loggen(data):
    """world.build stops if the replay differs; here we also check the files agree."""
    lt = json.loads((data / "truth" / "loggen_truth.json").read_text())
    people = pq.read_table(data / "truth" / "people.parquet")
    assert people.num_rows == lt["physical_devices"]
    assert int(np.sum(people.column("delivered").to_numpy())) == lt["campaigns"]["C2"]["impressions_generated"]


@pytest.mark.parametrize("party", ["publisher", "advertiser"])
def test_inbox_has_only_agreed_columns_and_no_email(data, party):
    t = pq.read_table(data / "room" / "inbox" / f"{party}.parquet")
    assert set(t.column_names) == set(SCHEMA[party])
    for name in t.column_names:
        col = t.column(name)
        if str(col.type) == "string":
            assert not any("@" in v for v in col.to_pylist())
    assert all(len(h) == 64 for h in t.column("hid").to_pylist())


def test_room_folder_never_gets_the_key(data):
    assert not list((data / "room").rglob("*.key"))


def test_match_equals_people_in_both_lists(data):
    truth = json.loads((data / "truth" / "world_truth.json").read_text())
    assert CleanRoom(data / "room" / "inbox").overlap()["matched_ids"] == truth["matched_people"]


def test_measured_exposure_equals_delivery_on_clean_logs(data_clean_logs):
    """With clean logs, the publisher's count per account equals what loggen delivered."""
    m = publisher.measured_impressions(data_clean_logs / "publisher")
    people = pq.read_table(data_clean_logs / "truth" / "people.parquet")
    delivered = people.column("delivered").to_numpy()
    acc = m.column("account_id").to_numpy()
    assert np.array_equal(m.column("impressions").to_numpy(), delivered[acc])


def test_dirty_logs_lose_some_exposure(data):
    """Rows without a device ID cannot be attributed: measured <= delivered, never more."""
    m = publisher.measured_impressions(data / "publisher")
    delivered = pq.read_table(data / "truth" / "people.parquet").column("delivered").to_numpy()
    acc = m.column("account_id").to_numpy()
    measured = m.column("impressions").to_numpy()
    assert (measured <= delivered[acc]).all()
    assert measured.sum() < delivered[acc].sum()


def test_results_do_not_depend_on_the_key(data, tmp_path):
    """A new project key changes every ID but none of the answers."""
    copy = tmp_path / "copy"
    shutil.copytree(data, copy, ignore=shutil.ignore_patterns("room", "shared.key"))
    (copy / "other.key").write_bytes(b"z" * 32)
    publisher.run(copy, copy / "other.key")
    advertiser.run(copy, copy / "other.key")
    a = analyse(CleanRoom(data / "room" / "inbox"))
    b = analyse(CleanRoom(copy / "room" / "inbox"))
    assert a == b
    ha = pq.read_table(data / "room" / "inbox" / "publisher.parquet").column("hid").to_pylist()
    hb = pq.read_table(copy / "room" / "inbox" / "publisher.parquet").column("hid").to_pylist()
    assert not set(ha) & set(hb)


def test_world_is_reproducible(tmp_path):
    t1 = world.build(tmp_path / "a", rows=50_000, seed=7)
    t2 = world.build(tmp_path / "b", rows=50_000, seed=7)
    assert t1 == t2
