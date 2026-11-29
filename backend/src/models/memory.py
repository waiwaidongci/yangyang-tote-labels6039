"""In-memory repository: same locking semantics as the PostgreSQL adapter.

Per-batch reentrant locks reproduce ``SELECT … FOR UPDATE`` on the batch row,
including re-entry when a service calls another transactional service method.
Used by the API tests and by the real-thread concurrency test for the
"纠错与发布并发" invariant. Not used in production.
"""
from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MemoryTransaction:
    def __init__(self, repo: "MemoryRepository", batch_id: str):
        self.repo = repo
        self.batch_id = batch_id


class MemoryRepository:
    def __init__(self):
        self._meta = threading.RLock()          # guards table creation & non-batch rows
        self._batch_locks: dict[str, threading.RLock] = {}
        self._held: dict[str, int] = {}         # batch_id -> nesting depth
        self.users: dict[str, dict] = {}
        self.batches: dict[str, dict] = {}
        self.labels: dict[str, dict] = {}
        self.events: dict[int, dict] = {}
        self.evaluations: dict[str, dict] = {}
        self.releases: dict[tuple[str, int], dict] = {}
        self.citations: dict[str, set[int]] = {}
        self.suspensions: dict[str, list[dict]] = {}
        self.reprints: dict[str, dict] = {}
        self.label_events: list[dict] = []
        self.audit: list[dict] = {} if False else []
        self._event_seq = 0
        self._label_event_id = 0
        self._audit_id = 0
        self._citation_id = 0
        self._suspension_id = 0

    # ---- locking ------------------------------------------------------
    @contextmanager
    def transaction(self, batch_id: str):
        with self._meta:
            lock = self._batch_locks.setdefault(batch_id, threading.RLock())
        lock.acquire()
        self._held[batch_id] = self._held.get(batch_id, 0) + 1
        try:
            yield MemoryTransaction(self, batch_id)
        finally:
            self._held[batch_id] -= 1
            lock.release()

    # ---- users --------------------------------------------------------
    def user_by_username(self, username):
        with self._meta:
            return next((dict(u) for u in self.users.values() if u["username"] == username and u["active"]), None)

    def user_by_id(self, user_id):
        with self._meta:
            user = self.users.get(user_id)
            return {"id": user["id"], "username": user["username"], "role": user["role"]} if user and user["active"] else None

    def insert_user(self, user_id, username, role, password_hash):
        with self._meta:
            if username not in {u["username"] for u in self.users.values()}:
                self.users[user_id] = {"id": user_id, "username": username, "role": role,
                                       "active": True, "password_hash": password_hash}

    # ---- batches ------------------------------------------------------
    def create_batch(self, tx, batch_id, name, threshold_pct, labels, actor_id):
        batch = {"id": batch_id, "name": name, "threshold_pct": Decimal(str(threshold_pct)),
                 "last_event_seq": 0, "created_by": actor_id, "created_at": _now()}
        self.batches[batch_id] = batch
        for index, item in enumerate(labels):
            label_id = str(uuid.uuid4())
            self.labels[label_id] = {
                "id": label_id, "batch_id": batch_id, "label_code": item["label_code"],
                "gun_model": item["gun_model"], "scan_status": item.get("scan_status", "unscanned"),
                "latest_scan_event": None, "created_at": _now(), "ordinal": index,
            }
        return dict(batch)

    def get_batch_by_name(self, name):
        with self._meta:
            return next((dict(b) for b in self.batches.values() if b["name"] == name), None)

    def get_batch(self, tx, batch_id):
        batch = self.batches.get(batch_id)
        return dict(batch) if batch else None

    def list_batches(self, limit, offset):
        with self._meta:
            rows = sorted(self.batches.values(), key=lambda b: (b["created_at"], b["id"]), reverse=True)
            return [dict(b) for b in rows[offset:offset + limit]]

    # ---- labels -------------------------------------------------------
    def list_labels(self, tx, batch_id):
        rows = [dict(label) for label in self.labels.values() if label["batch_id"] == batch_id]
        return sorted(rows, key=lambda label: label["ordinal"])

    def get_label_by_code(self, tx, batch_id, label_code):
        for label in self.labels.values():
            if label["batch_id"] == batch_id and label["label_code"] == label_code:
                return dict(label)
        return None

    def get_label(self, tx, label_id):
        label = self.labels.get(label_id)
        return dict(label) if label else None

    def update_label_scan(self, tx, label_id, scan_status, event_seq):
        label = self.labels[label_id]
        label["scan_status"] = scan_status
        label["latest_scan_event"] = event_seq

    # ---- scan events --------------------------------------------------
    def insert_scan_event(self, tx, batch_id, label_id, gun_model, result, kind,
                          corrects_seq, actor_id, note):
        self._event_seq += 1
        seq = self._event_seq
        event = {"seq": seq, "batch_id": batch_id, "label_id": label_id, "gun_model": gun_model,
                 "result": result, "kind": kind, "corrects_seq": corrects_seq,
                 "actor_id": actor_id, "note": note, "created_at": _now()}
        self.events[seq] = event
        self.batches[batch_id]["last_event_seq"] = seq
        return dict(event)

    def get_event(self, seq):
        event = self.events.get(seq)
        return dict(event) if event else None

    # ---- evaluations --------------------------------------------------
    def insert_evaluation(self, tx, evaluation_id, batch_id, watermark_seq, threshold_pct,
                          decision, model_stats, actor_id):
        record = {"id": evaluation_id, "batch_id": batch_id, "watermark_seq": watermark_seq,
                  "threshold_pct": Decimal(str(threshold_pct)), "decision": decision,
                  "model_stats": [dict(item) for item in model_stats], "created_by": actor_id,
                  "created_at": _now()}
        self.evaluations[evaluation_id] = record
        return dict(record)

    def get_evaluation(self, evaluation_id):
        record = self.evaluations.get(evaluation_id)
        return dict(record) if record else None

    def latest_evaluation(self, tx, batch_id):
        rows = [e for e in self.evaluations.values() if e["batch_id"] == batch_id]
        if not rows:
            return None
        record = max(rows, key=lambda item: (item["created_at"], item["id"]))
        result = dict(record)
        result["model_stats"] = [dict(item) for item in record["model_stats"]]
        return result

    # ---- releases -----------------------------------------------------
    def insert_release(self, tx, release_id, batch_id, version, evaluation_id, watermark_seq,
                       threshold_pct, model_stats, citations, actor_id):
        record = {"id": release_id, "version": version, "batch_id": batch_id, "state": "active",
                  "evaluation_id": evaluation_id, "watermark_seq": watermark_seq,
                  "threshold_pct": Decimal(str(threshold_pct)),
                  "model_stats": [dict(item) for item in model_stats], "superseded_by": None,
                  "suspended_reason": "", "created_by": actor_id,
                  "created_at": _now(), "updated_at": _now()}
        self.releases[(batch_id, version)] = record
        self.citations[release_id] = set(citations)
        self.suspensions[release_id] = []
        return dict(record)

    def get_release(self, batch_id, version):
        record = self.releases.get((batch_id, version))
        return self._release_view(record) if record else None

    def _release_view(self, record):
        view = dict(record)
        view["model_stats"] = [dict(item) for item in record["model_stats"]]
        view["citations"] = set(self.citations.get(record["id"], set()))
        view["suspensions"] = [dict(item) for item in self.suspensions.get(record["id"], [])]
        return view

    def list_releases(self, tx, batch_id):
        rows = [self._release_view(record) for key, record in sorted(self.releases.items()) if key[0] == batch_id]
        return sorted(rows, key=lambda item: item["version"], reverse=True)

    def active_releases(self, tx, batch_id):
        return [
            self._release_view(record)
            for record in self.releases.values()
            if record["batch_id"] == batch_id and record["state"] in ("active", "suspended")
        ]

    def release_citations(self, tx, release_id):
        return set(self.citations.get(release_id, set()))

    def suspend_release(self, tx, release_id, event_seq, gun_model, reason):
        record = next(item for item in self.releases.values() if item["id"] == release_id)
        record["state"] = "suspended"
        record["updated_at"] = _now()
        record["suspended_reason"] = reason
        self._suspension_id += 1
        self.suspensions[release_id].append(
            {"id": self._suspension_id, "release_id": release_id, "gun_model": gun_model,
             "event_seq": event_seq, "reason": reason, "created_at": _now()}
        )

    def supersede_releases(self, tx, batch_id, successor_id, predecessor_ids):
        count = 0
        for record in self.releases.values():
            if record["id"] in predecessor_ids and record["batch_id"] == batch_id:
                record["state"] = "superseded"
                record["superseded_by"] = successor_id
                record["updated_at"] = _now()
                count += 1
        return count

    # ---- reprints -----------------------------------------------------
    def insert_reprint(self, tx, reprint_id, batch_id, label_id, scan_event, actor_id):
        record = {"id": reprint_id, "batch_id": batch_id, "label_id": label_id,
                  "scan_event": scan_event, "state": "dispatched", "created_by": actor_id,
                  "created_at": _now(), "fulfilled_at": None}
        self.reprints[reprint_id] = record
        return dict(record)

    def open_reprint_for_label(self, tx, label_id):
        rows = [r for r in self.reprints.values() if r["label_id"] == label_id and r["state"] == "dispatched"]
        return dict(rows[0]) if rows else None

    def list_reprints(self, tx, batch_id, limit, offset):
        rows = [dict(r) for r in self.reprints.values() if r["batch_id"] == batch_id]
        rows.sort(key=lambda item: item["created_at"], reverse=True)
        return rows[offset:offset + limit]

    def fulfill_reprint(self, tx, reprint_id):
        record = self.reprints.get(reprint_id)
        if record is None or record["state"] != "dispatched":
            return None
        record["state"] = "fulfilled"
        record["fulfilled_at"] = _now()
        return dict(record)

    def get_reprint(self, reprint_id):
        record = self.reprints.get(reprint_id)
        return dict(record) if record else None

    # ---- label history ------------------------------------------------
    def insert_label_event(self, tx, batch_id, label_id, disposition, reason, release_id, actor_id):
        self._label_event_id += 1
        self.label_events.append({
            "id": self._label_event_id, "batch_id": batch_id, "label_id": label_id,
            "disposition": disposition, "reason": reason, "release_id": release_id,
            "actor_id": actor_id, "created_at": _now(),
        })

    def label_history(self, tx, label_id):
        return [dict(item) for item in self.label_events if item["label_id"] == label_id]

    # ---- audit --------------------------------------------------------
    def record_audit(self, actor_id, action, resource, details):
        with self._meta:
            self._audit_id += 1
            self.audit.append({"id": self._audit_id, "actor_id": actor_id, "action": action,
                               "resource": str(resource), "details": details, "created_at": _now()})

    def recent_audit(self, limit):
        with self._meta:
            return [dict(item) for item in reversed(self.audit[-limit:])]
