"""PostgreSQL adapter. Batch transactions take ``FOR UPDATE`` on the batch row,
so concurrent correction and publish calls on one batch are serialized; the
first committer advances ``last_event_seq`` and the second recomputes against the
new watermark."""
from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb


class PgTransaction:
    def __init__(self, conn, batch_id: str):
        self.conn = conn
        self.batch_id = batch_id


class PostgresRepository:
    # ---- locking ------------------------------------------------------
    @contextmanager
    def transaction(self, batch_id: str):
        from src.database import pool
        with pool.connection() as conn:
            # The row lock serializes every writer of this batch; it is held
            # until commit. If the batch does not exist yet (creation path), an
            # advisory lock on the same key still serializes concurrent creators
            # while the UNIQUE(name) constraint settles the final winner.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"batch:{batch_id}",))
            conn.execute("SELECT id FROM batches WHERE id=%s FOR UPDATE", (batch_id,)).fetchone()
            yield PgTransaction(conn, batch_id)

    # ---- users --------------------------------------------------------
    def user_by_username(self, username):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute(
                "SELECT id, username, role, password_hash FROM users WHERE username=%s AND active",
                (username,),
            ).fetchone()

    def user_by_id(self, user_id):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute(
                "SELECT id, username, role FROM users WHERE id=%s AND active", (user_id,)
            ).fetchone()

    def insert_user(self, user_id, username, role, password_hash):
        from src.database import pool
        with pool.connection() as conn:
            conn.execute(
                "INSERT INTO users(id, username, role, password_hash) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT(username) DO NOTHING",
                (user_id, username, role, password_hash),
            )

    # ---- batches ------------------------------------------------------
    def create_batch(self, tx, batch_id, name, threshold_pct, labels, actor_id):
        conn = tx.conn
        batch = conn.execute(
            "INSERT INTO batches(id,name,threshold_pct,created_by) VALUES (%s,%s,%s,%s) RETURNING *",
            (batch_id, name, Decimal(str(threshold_pct)), actor_id),
        ).fetchone()
        for ordinal, item in enumerate(labels):
            conn.execute(
                "INSERT INTO labels(id,batch_id,label_code,gun_model,scan_status,ordinal) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (str(uuid4()), batch_id, item["label_code"], item["gun_model"],
                 item.get("scan_status", "unscanned"), ordinal),
            )
        return batch

    def get_batch_by_name(self, name):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute("SELECT * FROM batches WHERE name=%s", (name,)).fetchone()

    def get_batch(self, tx, batch_id):
        return tx.conn.execute("SELECT * FROM batches WHERE id=%s", (batch_id,)).fetchone()

    def list_batches(self, limit, offset):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute(
                "SELECT id,name,threshold_pct,last_event_seq,created_by,created_at "
                "FROM batches ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s",
                (limit, offset),
            ).fetchall()

    # ---- labels -------------------------------------------------------
    def list_labels(self, tx, batch_id):
        return tx.conn.execute(
            "SELECT * FROM labels WHERE batch_id=%s ORDER BY ordinal,id", (batch_id,)
        ).fetchall()

    def get_label_by_code(self, tx, batch_id, label_code):
        return tx.conn.execute(
            "SELECT * FROM labels WHERE batch_id=%s AND label_code=%s", (batch_id, label_code)
        ).fetchone()

    def get_label(self, tx, label_id):
        return tx.conn.execute("SELECT * FROM labels WHERE id=%s", (label_id,)).fetchone()

    def update_label_scan(self, tx, label_id, scan_status, event_seq):
        tx.conn.execute(
            "UPDATE labels SET scan_status=%s, latest_scan_event=%s WHERE id=%s",
            (scan_status, event_seq, label_id),
        )

    # ---- scan events --------------------------------------------------
    def insert_scan_event(self, tx, batch_id, label_id, gun_model, result, kind,
                          corrects_seq, actor_id, note):
        event = tx.conn.execute(
            """INSERT INTO scan_events(batch_id,label_id,gun_model,result,kind,corrects_seq,actor_id,note)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (batch_id, label_id, gun_model, result, kind, corrects_seq, actor_id, note),
        ).fetchone()
        tx.conn.execute("UPDATE batches SET last_event_seq=%s WHERE id=%s", (event["seq"], batch_id))
        return event

    def get_event(self, seq):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute("SELECT * FROM scan_events WHERE seq=%s", (seq,)).fetchone()

    # ---- evaluations --------------------------------------------------
    def insert_evaluation(self, tx, evaluation_id, batch_id, watermark_seq, threshold_pct,
                          decision, model_stats, actor_id):
        return tx.conn.execute(
            """INSERT INTO evaluations(id,batch_id,watermark_seq,threshold_pct,decision,model_stats,created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (evaluation_id, batch_id, watermark_seq, Decimal(str(threshold_pct)),
             decision, Jsonb(_jsonable(model_stats)), actor_id),
        ).fetchone()

    def get_evaluation(self, evaluation_id):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute("SELECT * FROM evaluations WHERE id=%s", (evaluation_id,)).fetchone()

    def latest_evaluation(self, tx, batch_id):
        return tx.conn.execute(
            "SELECT * FROM evaluations WHERE batch_id=%s ORDER BY created_at DESC,id DESC LIMIT 1",
            (batch_id,),
        ).fetchone()

    # ---- releases -----------------------------------------------------
    def insert_release(self, tx, release_id, batch_id, version, evaluation_id, watermark_seq,
                       threshold_pct, model_stats, citations, actor_id):
        conn = tx.conn
        record = conn.execute(
            """INSERT INTO releases(id,version,batch_id,state,evaluation_id,watermark_seq,
               threshold_pct,model_stats,created_by)
            VALUES (%s,%s,%s,'active',%s,%s,%s,%s,%s) RETURNING *""",
            (release_id, version, batch_id, evaluation_id, watermark_seq,
             Decimal(str(threshold_pct)), Jsonb(_jsonable(model_stats)), actor_id),
        ).fetchone()
        conn.executemany(
            "INSERT INTO release_citations(release_id,event_seq) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            [(release_id, seq) for seq in sorted(citations)],
        )
        return record

    def get_release(self, batch_id, version):
        from src.database import pool
        with pool.connection() as conn:
            record = conn.execute(
                "SELECT * FROM releases WHERE batch_id=%s AND version=%s", (batch_id, version)
            ).fetchone()
            return self._hydrate(conn, record) if record else None

    def _hydrate(self, conn, record):
        citations = {
            row["event_seq"]
            for row in conn.execute(
                "SELECT event_seq FROM release_citations WHERE release_id=%s", (record["id"],)
            )
        }
        suspensions = conn.execute(
            "SELECT id,gun_model,event_seq,reason,created_at FROM release_suspensions "
            "WHERE release_id=%s ORDER BY id",
            (record["id"],),
        ).fetchall()
        return {**record, "citations": citations, "suspensions": suspensions}

    def list_releases(self, tx, batch_id):
        rows = tx.conn.execute(
            "SELECT * FROM releases WHERE batch_id=%s ORDER BY version DESC", (batch_id,)
        ).fetchall()
        return [self._hydrate(tx.conn, row) for row in rows]

    def active_releases(self, tx, batch_id):
        rows = tx.conn.execute(
            "SELECT * FROM releases WHERE batch_id=%s AND state IN ('active','suspended') ORDER BY version",
            (batch_id,),
        ).fetchall()
        return [self._hydrate(tx.conn, row) for row in rows]

    def release_citations(self, tx, release_id):
        return {
            row["event_seq"]
            for row in tx.conn.execute(
                "SELECT event_seq FROM release_citations WHERE release_id=%s", (release_id,)
            )
        }

    def suspend_release(self, tx, release_id, event_seq, gun_model, reason):
        conn = tx.conn
        conn.execute(
            "UPDATE releases SET state='suspended', suspended_reason=%s, updated_at=now() WHERE id=%s",
            (reason, release_id),
        )
        conn.execute(
            "INSERT INTO release_suspensions(release_id,gun_model,event_seq,reason) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (release_id, gun_model, event_seq, reason),
        )

    def supersede_releases(self, tx, batch_id, successor_id, predecessor_ids):
        if not predecessor_ids:
            return 0
        from uuid import UUID
        return tx.conn.execute(
            "UPDATE releases SET state='superseded', superseded_by=%s, updated_at=now() "
            "WHERE batch_id=%s AND id = ANY(%s)",
            (successor_id, batch_id, [UUID(value) for value in predecessor_ids]),
        ).rowcount

    # ---- reprints -----------------------------------------------------
    def insert_reprint(self, tx, reprint_id, batch_id, label_id, scan_event, actor_id):
        return tx.conn.execute(
            "INSERT INTO reprint_orders(id,batch_id,label_id,scan_event,created_by) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING *",
            (reprint_id, batch_id, label_id, scan_event, actor_id),
        ).fetchone()

    def open_reprint_for_label(self, tx, label_id):
        return tx.conn.execute(
            "SELECT * FROM reprint_orders WHERE label_id=%s AND state='dispatched' "
            "ORDER BY created_at DESC LIMIT 1",
            (label_id,),
        ).fetchone()

    def list_reprints(self, tx, batch_id, limit, offset):
        return tx.conn.execute(
            "SELECT * FROM reprint_orders WHERE batch_id=%s ORDER BY created_at DESC,id DESC "
            "LIMIT %s OFFSET %s",
            (batch_id, limit, offset),
        ).fetchall()

    def fulfill_reprint(self, tx, reprint_id):
        return tx.conn.execute(
            "UPDATE reprint_orders SET state='fulfilled', fulfilled_at=now() "
            "WHERE id=%s AND state='dispatched' RETURNING *",
            (reprint_id,),
        ).fetchone()

    def get_reprint(self, reprint_id):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute("SELECT * FROM reprint_orders WHERE id=%s", (reprint_id,)).fetchone()

    # ---- label history ------------------------------------------------
    def insert_label_event(self, tx, batch_id, label_id, disposition, reason, release_id, actor_id):
        tx.conn.execute(
            "INSERT INTO label_events(batch_id,label_id,disposition,reason,release_id,actor_id) "
            "VALUES (%s,%s,%s,%s,%s,%s)",
            (batch_id, label_id, disposition, reason, release_id, actor_id),
        )

    def label_history(self, tx, label_id):
        return tx.conn.execute(
            "SELECT * FROM label_events WHERE label_id=%s ORDER BY id", (label_id,)
        ).fetchall()

    # ---- audit --------------------------------------------------------
    def record_audit(self, actor_id, action, resource, details):
        from src.database import pool
        with pool.connection() as conn:
            conn.execute(
                "INSERT INTO audit_events(actor_id,action,resource,details) VALUES (%s,%s,%s,%s)",
                (actor_id, action, str(resource), Jsonb(details)),
            )

    def recent_audit(self, limit):
        from src.database import pool
        with pool.connection() as conn:
            return conn.execute(
                """SELECT a.id,a.action,a.resource,a.details,a.created_at,u.username AS actor
                FROM audit_events a LEFT JOIN users u ON u.id=a.actor_id
                ORDER BY a.id DESC LIMIT %s""",
                (limit,),
            ).fetchall()


def _jsonable(stats):
    # JSON has no Decimal type; persist percentages as floats so reads from both
    # adapters expose numeric values (the service layer formats them for output).
    return [
        {key: (float(value) if isinstance(value, Decimal) else value) for key, value in item.items()}
        for item in stats
    ]
