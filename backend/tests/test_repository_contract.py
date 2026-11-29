"""仓储协议一致性测试。

同一套行为用例跑在内存适配器上；PostgreSQL 适配器实现同一协议，在设置了
TEST_DATABASE_URL 的环境（CI 或本机起了 Postgres 时）会额外执行完全相同的用例，
从而保证两种存储的锁与状态语义一致。
"""
import os
import uuid

import pytest

from src.domain.contract import BatchInput, CorrectionInput, LabelInput, ScanResult
from src.enums import ReleaseState
from src.errors import Problem
from src.services import batches, releases, scanning


def _drive_full_lifecycle(repo, actor_factory):
    analyst = actor_factory("analyst")
    reviewer = actor_factory("reviewer")
    rows = [LabelInput(label_code=f"a-{i:02d}", gun_model="GA") for i in range(8)]
    rows += [LabelInput(label_code=f"b-{i:02d}", gun_model="GB") for i in range(10)]
    batch = batches.create_batch(BatchInput(name=f"contract-{uuid.uuid4().hex[:8]}",
                                            threshold_pct=10.0, labels=rows), analyst)
    batch_id = str(batch["id"])

    for i in range(8):
        scanning.record_scan(batch_id, f"a-{i:02d}", ScanResult(result="ok", note="x"), analyst)
    for i in range(10):
        scanning.record_scan(batch_id, f"b-{i:02d}", ScanResult(result="ok", note="x"), analyst)
    v1 = releases.publish(batch_id, reviewer)
    assert v1["state"] == ReleaseState.ACTIVE.value

    correction = scanning.record_correction(
        batch_id, "a-07", CorrectionInput(result="bad", note="late correction"), analyst)
    assert correction["suspended"], "cited correction must suspend the in-use release"

    with repo.transaction(batch_id) as tx:
        active = repo.active_releases(tx, batch_id)
        assert len(active) == 1 and active[0]["state"] == ReleaseState.SUSPENDED.value
        citations = repo.release_citations(tx, active[0]["id"])
        assert correction["corrects_seq"] in citations

    # Recompute blocks while above threshold; restore then republish.
    assert releases.recompute(batch_id, analyst)["decision"] == "rescan_required"
    scanning.record_correction(batch_id, "a-07",
                               CorrectionInput(result="ok", note="reprinted clean"), analyst)
    v2 = releases.publish(batch_id, reviewer)
    assert v2["version"] == 2 and v2["state"] == ReleaseState.ACTIVE.value
    with repo.transaction(batch_id) as tx:
        states = {item["version"]: item["state"] for item in repo.list_releases(tx, batch_id)}
    assert states == {1: "superseded", 2: "active"}
    return batch_id


def test_memory_repository_contract(repo):
    def actor(role):
        user_id = str(uuid.uuid4())
        repo.insert_user(user_id, role, role, f"hash-{role}")
        return repo.user_by_username(role)["id"]

    batch_id = _drive_full_lifecycle(repo, actor)

    # Ledger invariants: events are gap-free and labels point at the latest.
    with repo.transaction(batch_id) as tx:
        labels = repo.list_labels(tx, batch_id)
        batch = repo.get_batch(tx, batch_id)
    seqs = sorted(event["seq"] for event in repo.events.values() if event["batch_id"] == batch_id)
    assert seqs == list(range(1, batch["last_event_seq"] + 1))
    for label in labels:
        event = repo.get_event(label["latest_scan_event"])
        assert event["result"] == label["scan_status"]

    # A missing batch is reported as None by reads; the service layer turns that
    # into a 404. The lock itself is advisory and works even before creation.
    missing_id = str(uuid.uuid4())
    with repo.transaction(missing_id) as tx:
        assert repo.get_batch(tx, missing_id) is None
    with pytest.raises(Problem) as exc:
        batches.get_batch(missing_id)
    assert exc.value.code == "batch_missing"


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"),
                    reason="set TEST_DATABASE_URL to run the same contract against PostgreSQL")
def test_postgres_repository_contract():
    from src.models.postgres import PostgresRepository
    pg = PostgresRepository()

    def actor(role):
        user_id = str(uuid.uuid4())
        pg.insert_user(user_id, role, f"{role}-{uuid.uuid4().hex[:6]}", f"hash-{role}")
        return user_id

    _drive_full_lifecycle(pg, actor)
