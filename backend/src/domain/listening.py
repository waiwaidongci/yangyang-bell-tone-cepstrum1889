"""Pair re-listening scheduling after dual-striker correction.

规则（对应交接约定）：

* 只有校正后仍有分歧（含弱音重录）的铃才进入复听，且按同款同锤成对排班，
  每场最多两件同款同锤的铃。
* 一件铃有两把锤头两侧，两侧场次都落实才算“听齐”；容量不足时整件不接，
  保证最多的铃听齐而不是留下单侧孤儿。
* 补场单与新对单并发，统一按确认先后（单调序号）排队；临时撤场时已实听的
  一侧照记，原单先补缺失侧，其它已接场次照旧。
"""
from collections import defaultdict

SESSION_SIZE = 2


def _severity(bell_entry):
    """越严重越优先：弱音重录在前，其次校正后仍超门槛，再按铃号稳定排序。"""
    faint = any(strike["faint"] for strike in bell_entry["strikes"])
    worst = max(
        (strike["corrected_distance"] or 0.0) for strike in bell_entry["strikes"]
    )
    return (0 if faint else 1, -worst, bell_entry["bell"])


def build_backlog(calibration):
    """把校正结论整理成 (profile, striker) 分组的待听铃。"""
    groups = defaultdict(list)
    for bell in calibration["bells"]:
        if not bell["corrected_split"]:
            continue
        for striker in bell["strikers"]:
            groups[(bell["profile"], striker)].append(bell)
    for key in groups:
        groups[key].sort(key=_severity)
    return dict(groups)


def _session_chunks(bells):
    """每场两件；不足两件的尾场也只占一个场次槽。"""
    return [bells[index:index + SESSION_SIZE] for index in range(0, len(bells), SESSION_SIZE)]


def schedule(calibration, capacity):
    """在容量内排班，优先让整件铃两侧都落实，最大化听齐的铃数。"""
    groups = build_backlog(calibration)
    ordered_keys = sorted(groups, key=lambda key: (_severity(groups[key][0]), key))

    # 每件铃出现在自己每个锤头侧的组里；按铃接纳，任何一侧放不下就整件不接。
    bell_groups = defaultdict(list)
    bell_entry = {}
    for key in ordered_keys:
        for bell in groups[key]:
            bell_groups[bell["bell"]].append(key)
            bell_entry[bell["bell"]] = bell
    bell_order = sorted(bell_groups, key=lambda name: (_severity(bell_entry[name]), name))

    group_count = {key: 0 for key in ordered_keys}
    admitted = set()
    remaining = capacity

    def sessions_for(count):
        return (count + SESSION_SIZE - 1) // SESSION_SIZE

    # 多轮扫描：能零增量拼进未坐满场次的铃会先被吸纳，再开新场次，直到无变化。
    progress = True
    while progress:
        progress = False
        for bell in bell_order:
            if bell in admitted:
                continue
            keys = bell_groups[bell]
            if any(group_count[key] + 1 > len(groups[key]) for key in keys):
                continue  # 某侧组容量已尽，整件不接，避免单侧孤儿。
            current = sum(sessions_for(group_count[key]) for key in keys)
            projected = sum(sessions_for(group_count[key] + 1) for key in keys)
            delta = projected - current
            if delta > remaining:
                continue
            for key in keys:
                group_count[key] += 1
            remaining -= delta
            admitted.add(bell)
            progress = True

    planned = []
    for key in ordered_keys:
        profile, striker = key
        chosen = [bell for bell in groups[key] if bell["bell"] in admitted][:group_count[key]]
        for index, chunk in enumerate(_session_chunks(chosen)):
            planned.append({
                "session_id": f"listen:{profile}:{striker}:{index + 1}",
                "profile": profile,
                "striker": striker,
                "queue": [
                    {"bell": bell["bell"], "step": (
                        "repeat_faint_capture"
                        if any(s["faint"] and s["striker"] == striker for s in bell["strikes"])
                        else "compare_sustain_color"
                    )}
                    for bell in chunk
                ],
            })

    all_bells = set(bell_groups)
    confirmed_bells = {item["bell"] for session in planned for item in session["queue"]}

    # 只有两侧场次都落实的铃才算听齐。
    sides = defaultdict(set)
    for session in planned:
        for item in session["queue"]:
            sides[item["bell"]].add(session["striker"])
    fully_heard = sorted(bell for bell, strikers in sides.items() if len(strikers) >= 2)
    partial = sorted(bell for bell, strikers in sides.items() if len(strikers) < 2)
    return {
        "capacity": capacity,
        "capacity_unit": "one_striker_reference_listening_setup",
        "sessions": planned,
        "sessions_used": len(planned),
        "unused_slots": capacity - len(planned),
        "bells_fully_heard": fully_heard,
        "bells_partial": partial,
        "waiting_bells": sorted(all_bells - confirmed_bells),
    }
