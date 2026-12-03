"""Dual-striker cepstral-difference correction.

换锤后同一件复制铃在两把锤头下可能得到相反初判。本模块用同件参考铃在两锤
下的倒谱向量之差估计锤头偏置，再把偏置从每条倒谱中扣除，使整件在统一口径下
重新过原始门槛。原始倒谱与原始距离保持不动，校正量与两锤初判一并落档回读。
"""
from collections import defaultdict

# 原始门槛：倒谱距离不超过该值才判正常（与 algorithm.evaluate 的 0.34 同口径）。
DISTANCE_GATE = 0.34
# 交班时整件必须留出的安全量：校正后距离至多为门槛减去该余量。
HANDOFF_MARGIN = 0.02


def _vectors(records):
    vectors = {}
    for record in records:
        encoded = record.get("cepstral_vector") or ""
        if encoded:
            vectors[record["id"]] = [float(part) for part in encoded.split(",")]
    return vectors


def striker_bias(records):
    """估计每个款型下各锤头的倒谱偏置。

    对同一件参考铃在两把锤头下的倒谱均值做差，按款型跨铃平均。两锤偏置
    互为相反数，因此款型内偏置均值为零，校正不改变参考音色中心的位置。
    返回 ``{profile: {striker: 偏置向量}}``。
    """
    vectors = _vectors(records)
    # profile -> bell -> striker -> 该铃该锤的若干倒谱向量
    grouped = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for record in records:
        if record.get("reading_kind") == "reference" and record["id"] in vectors:
            grouped[record["profile"]][record["bell"]][record["striker"]].append(vectors[record["id"]])

    bias = {}
    for profile, bells in grouped.items():
        # striker -> 各参考铃给出的偏置样本
        samples = defaultdict(list)
        for striker_vectors in bells.values():
            if len(striker_vectors) != 2:
                continue
            first, second = sorted(striker_vectors)
            mean_first = [
                sum(vector[term] for vector in striker_vectors[first]) / len(striker_vectors[first])
                for term in range(len(striker_vectors[first][0]))
            ]
            mean_second = [
                sum(vector[term] for vector in striker_vectors[second]) / len(striker_vectors[second])
                for term in range(len(striker_vectors[second][0]))
            ]
            delta = [b - a for a, b in zip(mean_first, mean_second)]
            # 零均值约束 b_a + b_b = 0，且 b_b - b_a = delta，故各取半差互为相反数。
            samples[first].append([-x / 2 for x in delta])
            samples[second].append([x / 2 for x in delta])
        if not samples:
            continue
        width = len(next(iter(next(iter(samples.values())))))
        bias[profile] = {
            striker: [
                sum(sample[term] for sample in draws) / len(draws) for term in range(width)
            ]
            for striker, draws in samples.items()
        }
    return bias


def _profile_centers(records, vectors, bias):
    """用校正后的参考倒谱求每款型的中心向量。"""
    corrected = defaultdict(list)
    for record in records:
        if record.get("reading_kind") != "reference" or record["id"] not in vectors:
            continue
        offset = bias.get(record["profile"], {}).get(record["striker"])
        vector = vectors[record["id"]]
        aligned = [
            coef - (shift if offset is not None else 0.0)
            for coef, shift in zip(vector, offset or [0.0] * len(vector))
        ]
        corrected[record["profile"]].append(aligned)
    return {
        profile: [
            sum(vector[term] for vector in draws) / len(draws)
            for term in range(len(draws[0]))
        ]
        for profile, draws in corrected.items()
    }


def calibrate(records, gate=DISTANCE_GATE, margin=HANDOFF_MARGIN):
    """返回逐条双锤初判、校正后判定与整件交班结论。"""
    bias = striker_bias(records)
    vectors = _vectors(records)
    centers = _profile_centers(records, vectors, bias)

    details = []
    for record in records:
        if record.get("reading_kind") != "replica":
            continue
        raw = record.get("reference_distance")
        vector = vectors.get(record["id"])
        corrected_distance = None
        if vector is not None and record["profile"] in centers:
            offset = bias.get(record["profile"], {}).get(record["striker"])
            aligned = [
                coef - (shift if offset is not None else 0.0)
                for coef, shift in zip(vector, offset or [0.0] * len(vector))
            ]
            center = centers[record["profile"]]
            corrected_distance = sum(
                (coef - base) ** 2 for coef, base in zip(aligned, center)
            ) ** 0.5
        faint = record.get("reason") == "repeat_faint_capture"
        details.append({
            "id": record["id"],
            "profile": record["profile"],
            "bell": record["bell"],
            "striker": record["striker"],
            "raw_distance": None if raw is None else round(float(raw), 8),
            "raw_verdict": (
                None if raw is None else ("normal" if raw <= gate else "off_tune")
            ),
            "corrected_distance": (
                None if corrected_distance is None else round(corrected_distance, 8)
            ),
            "corrected_verdict": (
                None if corrected_distance is None
                else ("normal" if corrected_distance <= gate else "off_tune")
            ),
            "faint": faint,
        })

    by_bell = defaultdict(list)
    for item in details:
        by_bell[item["bell"]].append(item)

    bells = []
    disagreement = []
    for bell in sorted(by_bell):
        strikes = by_bell[bell]
        raw_verdicts = {item["raw_verdict"] for item in strikes if item["raw_verdict"] is not None}
        corrected_verdicts = {
            item["corrected_verdict"] for item in strikes if item["corrected_verdict"] is not None
        }
        faint = any(item["faint"] for item in strikes)
        raw_split = len(raw_verdicts) > 1
        corrected_split = faint or len(corrected_verdicts) > 1
        # 整件留出门槛：两锤校正后距离都要压到门槛减余量之内，弱音铃直接不通过。
        cleared = bool(strikes) and not faint and all(
            item["corrected_distance"] is not None
            and item["corrected_distance"] <= gate - margin
            for item in strikes
        )
        entry = {
            "bell": bell,
            "profile": strikes[0]["profile"],
            "strikers": sorted(item["striker"] for item in strikes),
            "raw_split": raw_split,
            "corrected_split": corrected_split,
            "handoff_cleared": cleared,
            "strikes": strikes,
        }
        bells.append(entry)
        if raw_split or corrected_split:
            disagreement.append(entry)

    return {
        "gate": gate,
        "handoff_margin": margin,
        "handoff_limit": round(gate - margin, 8),
        "striker_bias": {
            profile: {
                striker: [round(coef, 8) for coef in vector]
                for striker, vector in strikers.items()
            }
            for profile, strikers in bias.items()
        },
        "bells": bells,
        "disagreement_bells": [entry["bell"] for entry in disagreement],
        "all_cleared": bool(bells) and all(entry["handoff_cleared"] for entry in bells),
    }
