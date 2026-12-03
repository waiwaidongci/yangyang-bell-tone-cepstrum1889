"""Transactional listening-board operations on top of an approved run."""
import hashlib

from src.database import pool
from src.domain import correction, listening
from src.domain.correction import HANDOFF_MARGIN
from src.errors import Problem
from src.models import audit, listening as store
from src.services.publication import publication


def _approved_report(run_id):
    """仅允许在已审批通过的发布上开复听看板。"""
    released = publication(run_id)
    return released


def calibration(run_id):
    released = _approved_report(run_id)
    result = correction.calibrate(released["artifact"]["records"])
    return {
        "run_id": run_id,
        "dataset_sha256": released["dataset_sha256"],
        "gate": result["gate"],
        "handoff_margin": HANDOFF_MARGIN,
        "handoff_limit": result["handoff_limit"],
        "all_cleared": result["all_cleared"],
        "striker_bias": result["striker_bias"],
        "disagreement_bells": result["disagreement_bells"],
        "bells": result["bells"],
    }


def plan(run_id, capacity):
    released = _approved_report(run_id)
    result = correction.calibrate(released["artifact"]["records"])
    return {
        **listening.schedule(result, capacity),
        "run_id": run_id,
        "dataset_sha256": released["dataset_sha256"],
    }


def admit_pair(run_id, data, actor_id):
    released = _approved_report(run_id)
    if data.striker_a == data.striker_b:
        raise Problem(422, "duplicate_striker", "A listening pair needs two distinct strikers.")
    _validate_bell_side(released, data.profile, data.bell, data.striker_a)
    _validate_bell_side(released, data.profile, data.bell, data.striker_b)
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_board_lock(run_id),))
        order = store.create_order(
            conn, run_id, actor_id, "new_pair", data.profile, data.bell, data.note,
            [(data.striker_a, data.striker_a, None), (data.striker_b, data.striker_b, None)],
        )
        audit.record(conn, actor_id, "listening_pair.accepted", run_id,
                     {"sequence": order["sequence"], "bell": data.bell})
    return order


def record(run_id, session_id, data, actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_board_lock(run_id),))
        session = store.require_session(conn, run_id, session_id, lock=True)
        if session["status"] == "withdrawn":
            raise Problem(409, "session_withdrawn",
                          "Withdrawn session cannot record; use its make-up session.")
        if store.existing_verdict(conn, session_id) is not None:
            raise Problem(409, "listening_recorded", "This session already has a listening record.")
        store.save_verdict(conn, run_id, session, data, actor_id)
        audit.record(conn, actor_id, "listening.recorded", run_id,
                     {"session_id": session_id, "verdict": data.verdict.value})
        return store.existing_verdict(conn, session_id)


def withdraw(run_id, session_id, data, actor_id):
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_board_lock(run_id),))
        session = store.require_session(conn, run_id, session_id, lock=True)
        if session["status"] == "withdrawn":
            raise Problem(409, "session_withdrawn", "Session is already withdrawn.")
        # 同单其它侧已实听的记录保留；原单先补缺失侧。
        order_row = conn.execute(
            "SELECT * FROM listening_orders WHERE id=%s", (session["order_id"],),
        ).fetchone()
        kept = conn.execute(
            """SELECT count(*) AS kept FROM listening_verdicts v
            JOIN listening_sessions s ON s.session_id=v.session_id
            WHERE s.order_id=%s AND v.session_id<>%s""",
            (session["order_id"], session_id),
        ).fetchone()["kept"]
        store.mark_withdrawn(conn, session_id)
        makeup = store.create_order(
            conn, run_id, actor_id, "makeup", session["profile"], session["bell"],
            data.reason, [(session["striker"], session["side"], session_id)],
        )
        audit.record(conn, actor_id, "listening.withdrawn", run_id,
                     {"session_id": session_id, "makeup_sequence": makeup["sequence"],
                      "kept_heard_records": int(kept)})
        return {
            "withdrawn_session": session_id,
            "kept_heard_records": int(kept),
            "makeup_order": makeup,
            "order_status": order_row["status"],
        }


def board(run_id):
    with pool.connection() as conn:
        orders = store.list_orders(conn, run_id)
        sessions = store.list_sessions(conn, run_id)
        verdicts = store.list_verdicts(conn, run_id)
    return {
        "run_id": run_id,
        "orders": orders,
        "sessions": sessions,
        "listening_records": verdicts,
        "queue": [order["sequence"] for order in orders],
    }


def bell_readback(run_id, bell):
    """回读：两锤校正前后初判 + 该铃全部场次与实听记录。"""
    released = _approved_report(run_id)
    calibration = correction.calibrate(released["artifact"]["records"])
    initial = next((entry for entry in calibration["bells"] if entry["bell"] == bell), None)
    if initial is None:
        raise Problem(404, "bell_missing", "That bell has no replica strikes in this run.")
    with pool.connection() as conn:
        sessions = conn.execute(
            "SELECT * FROM listening_sessions WHERE run_id=%s AND bell=%s ORDER BY created_at, session_id",
            (run_id, bell),
        ).fetchall()
        verdicts = conn.execute(
            """SELECT v.*, u.username AS heard_by_name FROM listening_verdicts v
            LEFT JOIN users u ON u.id=v.heard_by
            WHERE v.run_id=%s AND v.bell=%s ORDER BY v.heard_at, v.id""",
            (run_id, bell),
        ).fetchall()
    return {
        "run_id": run_id,
        "bell": bell,
        "dual_striker_initial": initial,
        "sessions": sessions,
        "listening_records": verdicts,
    }


def _validate_bell_side(released, profile, bell, striker):
    match = next(
        (row for row in released["artifact"]["records"]
         if row["reading_kind"] == "replica"
         and row["profile"] == profile and row["bell"] == bell and row["striker"] == striker),
        None,
    )
    if match is None:
        raise Problem(422, "unknown_bell_side",
                      f"No replica strike for bell {bell} ({profile}) with striker {striker}.")


def _board_lock(run_id):
    # 64 位稳定哈希作为每个 run 看板的事务咨询锁键，串行化确认序号。
    digest = hashlib.sha256(f"listening-board:{run_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF
