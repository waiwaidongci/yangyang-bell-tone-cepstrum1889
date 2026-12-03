"""Persistence for pair listening orders, sessions and hearing records."""
from uuid import uuid4

from src.database import pool
from src.errors import Problem


def next_sequence(conn, run_id):
    row = conn.execute(
        "SELECT coalesce(max(sequence), 0) + 1 AS sequence FROM listening_orders WHERE run_id=%s",
        (run_id,),
    ).fetchone()
    return row["sequence"]


def create_order(conn, run_id, actor_id, kind, profile, bell, note, session_specs):
    """在同一事务内落订单与其场次；session_specs 为 (striker, side, replaces) 列表。"""
    sequence = next_sequence(conn, run_id)
    order_id = uuid4()
    conn.execute(
        """INSERT INTO listening_orders(id,run_id,sequence,kind,status,profile,bell,note,created_by)
        VALUES (%s,%s,%s,%s,'accepted',%s,%s,%s,%s)""",
        (order_id, run_id, sequence, kind, profile, bell, note, actor_id),
    )
    sessions = []
    for striker, side, replaces in session_specs:
        session_id = f"ord-{sequence}:{bell}:{striker}"
        conn.execute(
            """INSERT INTO listening_sessions
            (session_id,run_id,order_id,kind,profile,bell,striker,side,status,replaces_session)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'scheduled',%s)""",
            (session_id, run_id, order_id, kind, profile, bell, striker, side, replaces),
        )
        sessions.append(session_id)
    return fetch_order(conn, run_id, sequence)


def fetch_order(conn, run_id, sequence):
    return conn.execute(
        """SELECT o.*, (
            SELECT coalesce(jsonb_agg(s.session_id ORDER BY s.side), '[]'::jsonb)
            FROM listening_sessions s WHERE s.order_id=o.id
        ) AS session_ids
        FROM listening_orders o WHERE o.run_id=%s AND o.sequence=%s""",
        (run_id, sequence),
    ).fetchone()


def require_session(conn, run_id, session_id, *, lock=False):
    clause = " FOR UPDATE" if lock else ""
    session = conn.execute(
        f"SELECT * FROM listening_sessions WHERE run_id=%s AND session_id=%s{clause}",
        (run_id, session_id),
    ).fetchone()
    if session is None:
        raise Problem(404, "listening_session_missing", "Listening session was not found.")
    return session


def existing_verdict(conn, session_id):
    return conn.execute(
        "SELECT * FROM listening_verdicts WHERE session_id=%s", (session_id,),
    ).fetchone()


def save_verdict(conn, run_id, session, data, actor_id):
    conn.execute(
        """INSERT INTO listening_verdicts
        (run_id,session_id,bell,profile,striker,verdict,note,heard_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (run_id, session["session_id"], session["bell"], session["profile"], session["striker"],
         data.verdict.value, data.note, actor_id),
    )
    conn.execute(
        "UPDATE listening_sessions SET status='heard' WHERE session_id=%s",
        (session["session_id"],),
    )


def mark_withdrawn(conn, session_id):
    conn.execute(
        "UPDATE listening_sessions SET status='withdrawn' WHERE session_id=%s", (session_id,),
    )


def list_orders(conn, run_id):
    return conn.execute(
        """SELECT o.*, (
            SELECT coalesce(jsonb_agg(s.session_id ORDER BY s.side), '[]'::jsonb)
            FROM listening_sessions s WHERE s.order_id=o.id
        ) AS session_ids
        FROM listening_orders o WHERE o.run_id=%s ORDER BY o.sequence""",
        (run_id,),
    ).fetchall()


def list_sessions(conn, run_id):
    return conn.execute(
        "SELECT * FROM listening_sessions WHERE run_id=%s ORDER BY created_at, session_id",
        (run_id,),
    ).fetchall()


def list_verdicts(conn, run_id):
    return conn.execute(
        """SELECT v.*, u.username AS heard_by_name
        FROM listening_verdicts v LEFT JOIN users u ON u.id=v.heard_by
        WHERE v.run_id=%s ORDER BY v.heard_at, v.id""",
        (run_id,),
    ).fetchall()


def board_exists(run_id):
    with pool.connection() as conn:
        return conn.execute(
            "SELECT 1 FROM listening_orders WHERE run_id=%s LIMIT 1", (run_id,),
        ).fetchone() is not None
