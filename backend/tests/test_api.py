"""HTTP 端到端：鉴权、角色边界、校验与完整业务故事线。"""
from tests.conftest import login


def _batch_payload(name="api-batch-1", size_a=8, size_b=10):
    labels = [{"label_code": f"mx-1-{i:02d}", "gun_model": "MX-1"} for i in range(size_a)]
    labels += [{"label_code": f"mx-2-{i:02d}", "gun_model": "MX-2"} for i in range(size_b)]
    return {"name": name, "threshold_pct": 10.0, "labels": labels}


def test_auth_and_role_enforcement(client):
    bad = client.post("/api/auth/login",
                      json={"username": "analyst", "password": "wrong-password"})
    assert bad.status_code == 401
    assert client.get("/api/batches").status_code == 401

    analyst = login(client, "analyst")
    reader = login(client, "reader")
    reviewer = login(client, "reviewer")

    created = client.post("/api/batches", json=_batch_payload(), headers=analyst)
    assert created.status_code == 201, created.text
    # reader 是只读角色，不能建档。
    assert client.post("/api/batches", json=_batch_payload("reader-blocked"),
                       headers=reader).status_code == 403
    # analyst 不能发布（reviewer 专属）。
    batch_id = created.json()["id"]
    assert client.post(f"/api/batches/{batch_id}/releases", headers=analyst).status_code in (403, 409)
    # reviewer 不能录入复扫。
    code = _batch_payload()["labels"][0]["label_code"]
    response = client.put(f"/api/batches/{batch_id}/labels/{code}/scan",
                          json={"result": "ok", "note": "x"}, headers=reviewer)
    assert response.status_code == 403


def test_batch_validation_errors(client):
    analyst = login(client, "analyst")
    duplicate = _batch_payload("dup-codes")
    duplicate["labels"][1]["label_code"] = duplicate["labels"][0]["label_code"]
    response = client.post("/api/batches", json=duplicate, headers=analyst)
    assert response.status_code == 422 and response.json()["code"] == "duplicate_label"

    payload = _batch_payload("unique-name-1")
    first = client.post("/api/batches", json=payload, headers=analyst)
    assert first.status_code == 201
    second = client.post("/api/batches", json=payload, headers=analyst)
    assert second.status_code == 409 and second.json()["code"] == "batch_name_conflict"


def test_full_http_storyline(client):
    analyst = login(client, "analyst")
    reviewer = login(client, "reviewer")
    reader = login(client, "reader")

    created = client.post("/api/batches", json=_batch_payload("storyline"), headers=analyst)
    batch_id = created.json()["id"]

    # 部分复扫：MX-2 只扫 3 枚且 1 坏 -> 上界 80%，评测判复扫。
    for i, result in enumerate(["ok", "ok", "bad"]):
        response = client.put(f"/api/batches/{batch_id}/labels/mx-2-{i:02d}/scan",
                              json={"result": result, "note": "partial"}, headers=analyst)
        assert response.status_code == 201
    for i in range(8):
        client.put(f"/api/batches/{batch_id}/labels/mx-1-{i:02d}/scan",
                   json={"result": "ok", "note": "full"}, headers=analyst)

    evaluation = client.post(f"/api/batches/{batch_id}/evaluations", headers=analyst)
    assert evaluation.status_code == 201
    body = evaluation.json()
    assert body["decision"] == "rescan_required"
    assert body["failing_models"] == ["MX-2"]
    assert body["watermark_current"] is True

    # 闸门不过时发布被拒。
    blocked = client.post(f"/api/batches/{batch_id}/releases", headers=reviewer)
    assert blocked.status_code == 409 and blocked.json()["code"] == "gate_not_met"

    # 完成 MX-2 复扫后发布 v1。
    for i in range(3, 10):
        client.put(f"/api/batches/{batch_id}/labels/mx-2-{i:02d}/scan",
                   json={"result": "ok", "note": "done"}, headers=analyst)
    v1 = client.post(f"/api/batches/{batch_id}/releases", headers=reviewer)
    assert v1.status_code == 201
    assert v1.json()["version"] == 1 and v1.json()["state"] == "active"

    # 晚到纠错：ok -> bad，v1 暂停 MX-1，重印照派。
    correction = client.put(f"/api/batches/{batch_id}/labels/mx-1-07/correction",
                            json={"result": "bad", "note": "late QC correction"}, headers=analyst)
    assert correction.status_code == 201
    corrected = correction.json()
    assert corrected["suspended"][0]["version"] == 1
    assert corrected["reprint_id"]

    view = client.get(f"/api/batches/{batch_id}/releases/1", headers=reader)
    assert view.status_code == 200
    view_body = view.json()
    assert view_body["state"] == "suspended"
    assert view_body["suspended_models"] == ["MX-1"]
    held = next(item for item in view_body["dispositions"] if item["label_code"] == "mx-1-00")
    other = next(item for item in view_body["dispositions"] if item["label_code"] == "mx-2-00")
    assert held["disposition"] == "held" and other["disposition"] == "released"
    # 原放行依据仍可回读。
    assert view_body["basis"]["cited_event_seqs"]
    assert view_body["watermark_current"] is False

    # 纠错后重算不达标，禁止发布恢复。
    recheck = client.post(f"/api/batches/{batch_id}/evaluations", headers=analyst).json()
    assert recheck["decision"] == "rescan_required"

    # 重印履约后复核合格，再次纠错恢复 ok，重算达标发布 v2。
    reprints = client.get(f"/api/batches/{batch_id}/reprints", headers=analyst).json()["items"]
    order = next(item for item in reprints if item["label_code"] == "mx-1-07")
    fulfilled = client.post(
        f"/api/batches/{batch_id}/reprints/{order['reprint_id']}/fulfill", headers=analyst)
    assert fulfilled.status_code == 200
    client.put(f"/api/batches/{batch_id}/labels/mx-1-07/correction",
               json={"result": "ok", "note": "reprinted clean"}, headers=analyst)
    v2 = client.post(f"/api/batches/{batch_id}/releases", headers=reviewer)
    assert v2.status_code == 201 and v2.json()["version"] == 2

    releases = client.get(f"/api/batches/{batch_id}/releases", headers=reader).json()
    assert [item["state"] for item in releases] == ["active", "superseded"]

    # 标签回读：眼下的去向与完整轨迹。
    detail = client.get(f"/api/batches/{batch_id}/labels/mx-1-07", headers=reader)
    detail_body = detail.json()
    assert detail_body["where_now"] == "released"
    assert detail_body["in_use_release"] == 2
    assert any(item["disposition"] == "reprint_fulfilled" for item in detail_body["history"])

    # 型号状态与审计。
    status = client.get(f"/api/batches/{batch_id}/model-status", headers=reader)
    assert status.status_code == 200
    audit = client.get("/api/audit?limit=5", headers=reviewer)
    assert audit.status_code == 200 and len(audit.json()) <= 5
    assert client.get("/api/audit", headers=reader).status_code == 403


def test_scan_endpoint_guards(client):
    analyst = login(client, "analyst")
    created = client.post("/api/batches", json=_batch_payload("guards"), headers=analyst)
    batch_id = created.json()["id"]
    # 不存在的签。
    missing = client.put(f"/api/batches/{batch_id}/labels/nope-00/scan",
                         json={"result": "ok", "note": "x"}, headers=analyst)
    assert missing.status_code == 404 and missing.json()["code"] == "label_missing"
    # 非法结论被 schema 拒绝。
    invalid = client.put(f"/api/batches/{batch_id}/labels/mx-1-00/scan",
                         json={"result": "weird"}, headers=analyst)
    assert invalid.status_code == 422
    # 未复扫的签不能纠错。
    no_prior = client.put(f"/api/batches/{batch_id}/labels/mx-1-00/correction",
                          json={"result": "bad", "note": "need eight chars"}, headers=analyst)
    assert no_prior.status_code == 409 and no_prior.json()["code"] == "label_not_scanned"
    # 正常复扫后不能重复复扫，必须走纠错。
    client.put(f"/api/batches/{batch_id}/labels/mx-1-00/scan",
               json={"result": "ok", "note": "first scan"}, headers=analyst)
    repeat = client.put(f"/api/batches/{batch_id}/labels/mx-1-00/scan",
                        json={"result": "ok", "note": "again"}, headers=analyst)
    assert repeat.status_code == 409 and repeat.json()["code"] == "label_already_scanned"
    # 纠错必须改变结论。
    same = client.put(f"/api/batches/{batch_id}/labels/mx-1-00/correction",
                      json={"result": "ok", "note": "no actual change here"}, headers=analyst)
    assert same.status_code == 409 and same.json()["code"] == "correction_no_change"


def test_workflow_and_health_endpoints(client):
    workflow = client.get("/api/workflow")
    assert workflow.status_code == 200
    assert workflow.json()["threshold_pct"] == 10.0
    health = client.get("/healthz")
    assert health.status_code == 200 and health.json()["status"] == "healthy"
