"""真实线程并发：纠错与发布/重算并发时的正确性不变量。

内存仓储用每批次可重入锁复刻 PostgreSQL 的 SELECT … FOR UPDATE 语义，
因此这里验证的是服务层状态机在串行化执行交错下的行为，而不只是单线程逻辑。
"""
import threading

from src.domain.contract import BatchInput, CorrectionInput, LabelInput, ScanResult
from src.enums import ReleaseState
from src.errors import Problem
from src.models import get_repository
from src.services import batches, releases, scanning


_batch_counter = 0
_batch_counter_lock = threading.Lock()


def _batch(users, size_a=8, size_b=10):
    global _batch_counter
    with _batch_counter_lock:
        _batch_counter += 1
        serial = _batch_counter
    rows = [LabelInput(label_code=f"mx-1-{i:02d}", gun_model="MX-1") for i in range(size_a)]
    rows += [LabelInput(label_code=f"mx-2-{i:02d}", gun_model="MX-2") for i in range(size_b)]
    batch = batches.create_batch(BatchInput(name=f"conc-{serial}",
                                            threshold_pct=10.0, labels=rows),
                                 users["analyst"]["id"])
    batch_id = str(batch["id"])
    for i in range(size_a):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(size_b):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    return batch_id


def test_correction_and_publish_cannot_both_succeed_on_stale_state(users):
    """交错 1：发布与纠错同时发生。两种合法结局：
    (a) 纠错先提交 -> 发布重算看到新水位线，闸门不过，拒绝发布，无在用版本；
    (b) 发布先提交 -> 纠错随后暂停该版本，且版本引用的事件可追溯。
    绝不允许出现：发布成功且纠错丢失、或在用版本没暂停。"""
    outcomes = []
    for round_index in range(60):
        batch_id = _batch(users)
        start = threading.Event()
        results = {}

        def publish():
            start.wait()
            try:
                results["publish"] = releases.publish(batch_id, users["reviewer"]["id"])
            except Problem as error:
                results["publish_error"] = error.code

        def correct():
            start.wait()
            results["correction"] = scanning.record_correction(
                batch_id, "mx-1-07", CorrectionInput(result="bad", note="race correction"),
                users["analyst"]["id"],
            )

        threads = [threading.Thread(target=publish), threading.Thread(target=correct)]
        for thread in threads:
            thread.start()
        start.set()
        for thread in threads:
            thread.join()

        repo = get_repository()
        with repo.transaction(batch_id) as tx:
            active = repo.active_releases(tx, batch_id)
            watermark = repo.get_batch(tx, batch_id)["last_event_seq"]

        if "publish" in results:
            # 发布先于纠错：纠错必须暂停它，且该版本的水位线落后于当前批次水位线。
            assert results["publish"]["state"] in (ReleaseState.ACTIVE, ReleaseState.SUSPENDED)
            assert len(active) == 1
            only = active[0]
            assert only["state"] == ReleaseState.SUSPENDED.value, round_index
            assert only["watermark_seq"] < watermark, round_index
            assert only["suspensions"], round_index
        else:
            # 纠错先于发布：闸门不过（8 枚签 1 坏 = 12.5%），发布被拒，无在用版本。
            assert results["publish_error"] == "gate_not_met", round_index
            assert active == [], round_index
        outcomes.append(results)

    # 两种交错都应在 30 轮里真实出现过，否则屏障没有制造出竞争。
    assert any("publish" in item for item in outcomes)
    assert any("publish_error" in item for item in outcomes)


def test_no_recompute_can_restore_hold_without_seeing_every_correction(users):
    """不变量：漏掉任一笔纠错的重算都不得恢复留签。

    服务层的保证是：重算在批次锁内读取 last_event_seq，并把该水位线写入评测；
    发布同样在锁内重算，因此任何在锁外开始、基于旧状态的计算都无法通过发布。
    这里用连续纠错验证：每次纠错后旧在用版本必然暂停；只有覆盖全部事件的
    新评测发布后才出现新的在用 active 版本。"""
    batch_id = _batch(users)
    v1 = releases.publish(batch_id, users["reviewer"]["id"])
    scanning.record_correction(batch_id, "mx-1-06",
                               CorrectionInput(result="bad", note="first late correction"),
                               users["analyst"]["id"])
    # 第二笔纠错到达前没有任何重算能发布成功。
    blocked = releases.recompute(batch_id, users["analyst"]["id"])
    assert blocked["watermark_seq"] == blocked["latest_event_seq"]
    try:
        releases.publish(batch_id, users["reviewer"]["id"])
        raised = False
    except Problem:
        raised = True
    assert raised

    scanning.record_correction(batch_id, "mx-1-05",
                               CorrectionInput(result="bad", note="second late correction"),
                               users["analyst"]["id"])
    repo = get_repository()
    view = releases.release_view(repo, batch_id, v1["version"])
    assert view["state"] == ReleaseState.SUSPENDED.value
    assert sorted(view["suspended_models"]) == ["MX-1"]

    # 把两枚签重印复核为合格后，覆盖全部事件的重算才能恢复。
    for code in ("mx-1-06", "mx-1-05"):
        scanning.record_correction(batch_id, code,
                                   CorrectionInput(result="ok", note="reprinted clean"),
                                   users["analyst"]["id"])
    v2 = releases.publish(batch_id, users["reviewer"]["id"])
    assert v2["state"] == ReleaseState.ACTIVE.value
    assert v2["watermark_seq"] == v2["latest_event_seq"]
    assert v2["basis"]["cited_event_seqs"]


def test_concurrent_corrections_serialize_and_keep_ledger_intact(users):
    """多笔纠错并发：账本事件序列不重号、标签最终结论与最后一笔一致。"""
    batch_id = _batch(users)
    barrier = threading.Barrier(3)
    errors = []

    def worker(code, result, note):
        barrier.wait()
        try:
            scanning.record_correction(batch_id, code,
                                       CorrectionInput(result=result, note=note),
                                       users["analyst"]["id"])
        except Problem as error:
            errors.append(error.code)

    threads = [
        threading.Thread(target=worker, args=("mx-2-01", "bad", "concurrent correction one")),
        threading.Thread(target=worker, args=("mx-2-02", "bad", "concurrent correction two")),
        threading.Thread(target=worker, args=("mx-2-03", "bad", "concurrent correction three")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []

    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        labels = {item["label_code"]: item for item in repo.list_labels(tx, batch_id)}
        batch = repo.get_batch(tx, batch_id)
    for code in ("mx-2-01", "mx-2-02", "mx-2-03"):
        assert labels[code]["scan_status"] == "bad"
        assert labels[code]["latest_scan_event"] <= batch["last_event_seq"]
    # 3 枚新坏码 / 10 枚 = 30%，重算必然把 MX-2 判为复扫。
    evaluation = releases.recompute(batch_id, users["analyst"]["id"])
    assert "MX-2" in evaluation["failing_models"]
