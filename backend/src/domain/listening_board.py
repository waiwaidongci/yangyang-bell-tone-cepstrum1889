"""Confirmation-order board for pair re-listening and make-up sessions.

补场单与新对单并发，统一按确认先后排定（单调序号 + 时间戳）。临时撤场时
已实听一侧照记，原单先补缺失侧；其它已接场次照旧。看板只维护状态机，
具体落库由 service 层完成，便于脱离数据库单测。
"""


def new_board():
    return {"sequence": 0, "orders": [], "sessions": [], "verdicts": []}


def _next_sequence(board):
    board["sequence"] += 1
    return board["sequence"]


def admit_pair(board, *, profile, bell, striker_a, striker_b, confirmed_at, note=""):
    """接一个新对：一件铃两锤两侧，两场都落实才接单，否则整体不接。"""
    if striker_a == striker_b:
        raise ValueError("A listening pair needs two distinct strikers.")
    sequence = _next_sequence(board)
    order = {
        "sequence": sequence,
        "kind": "new_pair",
        "status": "accepted",
        "profile": profile,
        "bell": bell,
        "confirmed_at": confirmed_at,
        "note": note,
        "session_ids": [],
    }
    board["orders"].append(order)
    for striker in (striker_a, striker_b):
        session = {
            "session_id": f"ord-{sequence}:{bell}:{striker}",
            "order_sequence": sequence,
            "kind": "new_pair",
            "profile": profile,
            "bell": bell,
            "striker": striker,
            "side": striker,
            "status": "scheduled",
            "replaces": None,
        }
        board["sessions"].append(session)
        order["session_ids"].append(session["session_id"])
    return order


def record_listening(board, *, session_id, verdict, actor, heard_at, note=""):
    """实听一侧照记；同一场次只记一次，结论保留在回读记录里。"""
    session = _require_session(board, session_id)
    if session["status"] == "withdrawn":
        raise ValueError("Withdrawn sessions cannot record listening; use the make-up session.")
    if any(item["session_id"] == session_id for item in board["verdicts"]):
        raise ValueError("This session already has a listening record.")
    board["verdicts"].append({
        "session_id": session_id,
        "order_sequence": session["order_sequence"],
        "bell": session["bell"],
        "profile": session["profile"],
        "striker": session["striker"],
        "verdict": verdict,
        "actor": actor,
        "heard_at": heard_at,
        "note": note,
    })
    session["status"] = "heard"
    return session


def withdraw(board, *, session_id, confirmed_at, reason=""):
    """临时撤场：场次标记撤场；已实听的一侧记录保留，缺口登记补场单。"""
    session = _require_session(board, session_id)
    if session["status"] == "withdrawn":
        raise ValueError("Session is already withdrawn.")
    # 同一单（同铃两侧）里其它场次的实听记录照记，不因本侧撤场而丢。
    order = _require_order(board, session["order_sequence"])
    kept_heard = any(
        item["session_id"] != session_id
        and any(item["session_id"] == sid for sid in order["session_ids"])
        for item in board["verdicts"]
    )
    session["status"] = "withdrawn"
    sequence = _next_sequence(board)
    makeup = {
        "sequence": sequence,
        "kind": "makeup",
        "status": "accepted",
        "profile": session["profile"],
        "bell": session["bell"],
        "confirmed_at": confirmed_at,
        "note": reason,
        "session_ids": [],
    }
    board["orders"].append(makeup)
    replacement = {
        "session_id": f"ord-{sequence}:{session['bell']}:{session['striker']}",
        "order_sequence": sequence,
        "kind": "makeup",
        "profile": session["profile"],
        "bell": session["bell"],
        "striker": session["striker"],
        "side": session["striker"],
        "status": "scheduled",
        "replaces": session_id,
    }
    board["sessions"].append(replacement)
    makeup["session_ids"].append(replacement["session_id"])
    return {"makeup_order": makeup, "replacement": replacement, "kept_heard_record": kept_heard}


def queue(board):
    """补场与新对按确认先后（序号即确认次序）统一排队。"""
    return sorted(board["orders"], key=lambda order: order["sequence"])


def bell_readback(board, bell):
    """回读一件铃的两锤初判侧场次状态与全部实听记录。"""
    sessions = [session for session in board["sessions"] if session["bell"] == bell]
    verdicts = [item for item in board["verdicts"] if item["bell"] == bell]
    sides = {}
    for session in sessions:
        sides.setdefault(session["striker"], []).append({
            "session_id": session["session_id"],
            "kind": session["kind"],
            "status": session["status"],
            "replaces": session["replaces"],
        })
    return {"bell": bell, "sides": sides, "listening_records": verdicts}


def _require_order(board, sequence):
    for order in board["orders"]:
        if order["sequence"] == sequence:
            return order
    raise KeyError(f"Unknown order sequence: {sequence}")


def _require_session(board, session_id):
    for session in board["sessions"]:
        if session["session_id"] == session_id:
            return session
    raise KeyError(f"Unknown session: {session_id}")
