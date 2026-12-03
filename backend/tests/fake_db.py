"""Minimal in-memory SQL surface for service-layer integration tests.

只实现本工程 models/ 实际使用的 SQL 形态（INSERT/UPDATE/SELECT/WITH...UPDATE），
按字符串模式分派到表操作，用以在没有 PostgreSQL 的环境验证事务与状态机。
"""
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc)


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, db):
        self.db = db

    def execute(self, sql, params=()):
        text = " ".join(sql.split())
        if text.startswith("SELECT pg_advisory_xact_lock"):
            return FakeResult([])
        if text.startswith("SELECT coalesce(max(sequence)"):
            run_id = params[0]
            value = max((r["sequence"] for r in self.db.tables["listening_orders"]
                         if r["run_id"] == run_id), default=0) + 1
            return FakeResult([{"sequence": value}])
        if text.startswith("INSERT INTO listening_orders"):
            return self._insert_order(text, params)
        if text.startswith("INSERT INTO listening_sessions"):
            return self._insert_session(text, params)
        if text.startswith("INSERT INTO listening_verdicts"):
            return self._insert_verdict(text, params)
        if text.startswith("UPDATE listening_sessions SET status='heard'"):
            for row in self.db.tables["listening_sessions"]:
                if row["session_id"] == params[0]:
                    row["status"] = "heard"
            return FakeResult([])
        if text.startswith("UPDATE listening_sessions SET status='withdrawn'"):
            for row in self.db.tables["listening_sessions"]:
                if row["session_id"] == params[0]:
                    row["status"] = "withdrawn"
            return FakeResult([])
        if text.startswith("SELECT * FROM listening_sessions WHERE run_id=%s AND session_id=%s FOR UPDATE"):
            row = next((r for r in self.db.tables["listening_sessions"]
                        if r["run_id"] == params[0] and r["session_id"] == params[1]), None)
            return FakeResult([row] if row else [])
        if text.startswith("SELECT count(*) AS kept FROM listening_verdicts v"):
            order_id, session_id = params
            order_sessions = {s["session_id"] for s in self.db.tables["listening_sessions"]
                              if s["order_id"] == order_id}
            kept = sum(1 for v in self.db.tables["listening_verdicts"]
                       if v["session_id"] in order_sessions and v["session_id"] != session_id)
            return FakeResult([{"kept": kept}])
        if text.startswith("SELECT * FROM listening_orders WHERE id=%s"):
            row = next((r for r in self.db.tables["listening_orders"] if r["id"] == params[0]), None)
            return FakeResult([row] if row else [])
        if text.startswith("SELECT * FROM listening_verdicts WHERE session_id=%s"):
            row = next((r for r in self.db.tables["listening_verdicts"]
                        if r["session_id"] == params[0]), None)
            return FakeResult([row] if row else [])
        if "FROM listening_orders o WHERE o.run_id=%s AND o.sequence=%s" in text:
            row = next((r for r in self.db.tables["listening_orders"]
                        if r["run_id"] == params[0] and r["sequence"] == params[1]), None)
            return FakeResult([self._hydrate_order(row)] if row else [])
        if "FROM listening_orders o WHERE o.run_id=%s ORDER BY o.sequence" in text:
            return FakeResult(self._orders_with_sessions(params[0]))
        if text.startswith("SELECT * FROM listening_sessions WHERE run_id=%s AND bell=%s ORDER BY"):
            return FakeResult([r for r in self.db.tables["listening_sessions"]
                               if r["run_id"] == params[0] and r["bell"] == params[1]])
        if text.startswith("SELECT * FROM listening_sessions WHERE run_id=%s ORDER BY"):
            return FakeResult([r for r in self.db.tables["listening_sessions"]
                               if r["run_id"] == params[0]])
        if "FROM listening_verdicts v" in text:
            return FakeResult(self._verdicts(params))
        if text.startswith("SELECT 1 FROM listening_orders WHERE run_id=%s"):
            exists = any(r["run_id"] == params[0] for r in self.db.tables["listening_orders"])
            return FakeResult([1] if exists else [])
        if text.startswith("INSERT INTO audit_events"):
            self.db.tables["audit_events"].append({
                "id": len(self.db.tables["audit_events"]) + 1,
                "actor_id": params[0], "action": params[1],
                "resource": params[2], "details": params[3], "created_at": _now(),
            })
            return FakeResult([])
        if text.startswith("SELECT * FROM runs WHERE id=%s"):
            row = next((r for r in self.db.tables["runs"] if r["id"] == params[0]), None)
            return FakeResult([row] if row else [])
        if text.startswith("SELECT r.run_id, r.verdict, r.note, r.created_at"):
            review = self.db.reviews.get(params[0])
            return FakeResult([review] if review else [])
        raise AssertionError(f"Unhandled SQL in fake: {text[:80]}")

    # -- 表写入 -------------------------------------------------------------
    def _insert_order(self, text, params):
        order_id, run_id, sequence, kind, profile, bell, note, actor_id = params
        row = {"id": order_id, "run_id": run_id, "sequence": sequence, "kind": kind,
               "status": "accepted", "profile": profile, "bell": bell, "note": note,
               "confirmed_at": _now(), "created_by": actor_id}
        self.db.tables["listening_orders"].append(row)
        return FakeResult([self._hydrate_order(row)])

    def _insert_session(self, text, params):
        (session_id, run_id, order_id, kind, profile, bell,
         striker, side, replaces) = params
        self.db.tables["listening_sessions"].append({
            "session_id": session_id, "run_id": run_id, "order_id": order_id,
            "kind": kind, "profile": profile, "bell": bell, "striker": striker,
            "side": side, "status": "scheduled",
            "replaces_session": replaces, "created_at": _now(),
        })
        return FakeResult([])

    def _insert_verdict(self, text, params):
        run_id, session_id, bell, profile, striker, verdict, note, actor_id = params
        self.db.tables["listening_verdicts"].append({
            "id": len(self.db.tables["listening_verdicts"]) + 1,
            "run_id": run_id, "session_id": session_id, "bell": bell,
            "profile": profile, "striker": striker, "verdict": verdict,
            "note": note, "heard_by": actor_id, "heard_by_name": str(actor_id),
            "heard_at": _now(),
        })
        return FakeResult([])

    def _hydrate_order(self, order):
        sessions = [s["session_id"] for s in self.db.tables["listening_sessions"]
                    if s["order_id"] == order["id"]]
        return {**order, "session_ids": sorted(sessions)}

    def _orders_with_sessions(self, run_id):
        return [self._hydrate_order(r) for r in self.db.tables["listening_orders"]
                if r["run_id"] == run_id]

    def _verdicts(self, params):
        if len(params) == 1:  # run 级列表
            run_id = params[0]
            return [v for v in self.db.tables["listening_verdicts"] if v["run_id"] == run_id]
        run_id, bell = params
        return [v for v in self.db.tables["listening_verdicts"]
                if v["run_id"] == run_id and v["bell"] == bell]


class FakePool:
    def __init__(self, db):
        self.db = db

    def connection(self):
        return _PoolCtx(self.db)

    def open(self, *a, **k):
        return self

    def close(self):
        pass


class _PoolCtx:
    def __init__(self, db):
        self.conn = FakeConn(db)

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        return False


class FakeDB:
    def __init__(self, run, review):
        self.tables = {
            "listening_orders": [], "listening_sessions": [],
            "listening_verdicts": [], "audit_events": [],
            "runs": [run],
        }
        self.reviews = {run["id"]: review} if review else {}
