"""End-to-end service tests for correction, planning, board and readback."""
import unittest
import unittest.mock
from uuid import uuid4

from src.domain.correction import DISTANCE_GATE, HANDOFF_MARGIN
from src.domain.signal_frame import transform
from src.enums import ListeningVerdict
from src.errors import Problem
from src.schemas.listening import ListeningInput, PairOrderInput, WithdrawInput
from src.services import listening as service
from tests.fake_db import FakeDB, FakePool


def _vector(record_id, profile, bell, striker, kind, base, shift=0.0, faint=False):
    frame = {"id": record_id, "profile": profile, "bell": bell, "striker": striker,
             "reading_kind": kind}
    if faint:
        frame.update({f"x{i:02d}": 0.001 for i in range(1, 33)})
    else:
        # 32 点正弦衰减帧，shift 模拟锤头偏置带来的小幅增益扰动。
        import math
        for i in range(1, 33):
            frame[f"x{i:02d}"] = math.sin(i * 0.7 + shift) * math.exp(-i / 20) + base * 0.02
    return frame


def _record(row, terms=6):
    vector, rms = transform(row, terms)
    if vector is None:
        return {"id": row["id"], "profile": row["profile"], "bell": row["bell"],
                "striker": row["striker"], "reading_kind": row["reading_kind"],
                "reference_distance": None, "cepstral_vector": "",
                "reason": "repeat_faint_capture"}
    return {"id": row["id"], "profile": row["profile"], "bell": row["bell"],
            "striker": row["striker"], "reading_kind": row["reading_kind"],
            "reference_distance": round(0.1 + abs(row["bell"].count("x")) * 0.0, 6),
            "cepstral_vector": ",".join(f"{c:.6f}" for c in vector),
            "reason": "reference_match"}


class ServiceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.run_id = uuid4()
        rows = self._synthetic_records()
        review = {"run_id": self.run_id, "verdict": "approve", "note": "gate met",
                  "created_at": None, "reviewer": "reviewer"}
        run = {"id": self.run_id, "dataset_id": uuid4(), "state": "succeeded",
               "report": {
                   "dataset_sha256": "a" * 64,
                   "handoff": {"eligible": True},
                   "artifact": {"columns": list(rows[0]), "records": rows},
               }}
        self.db = FakeDB(run, review)
        self.fake_pool = FakePool(self.db)
        self._patches = [
            unittest.mock.patch("src.services.publication.pool", self.fake_pool),
            unittest.mock.patch("src.services.listening.pool", self.fake_pool),
            unittest.mock.patch("src.models.listening.pool", self.fake_pool),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in self._patches:
            patch.stop()

    def _synthetic_records(self):
        # 三个款型各 3 件参考铃、每铃两锤；复制铃中 r-split 两锤初判相反，
        # r-faint 一侧弱音。
        records = []
        for profile_index, profile in enumerate(("short", "rounded", "open")):
            for bell_index in range(3):
                bell = f"ref-{profile}-{bell_index}"
                for striker, shift in (("felt_small", 0.0), ("softwood_flat", 0.12)):
                    row = _vector(f"{bell}:{striker}", profile, bell, striker,
                                  "reference", profile_index, shift)
                    rec = _record(row)
                    records.append(rec)
        # 正常复制铃：两锤距离都低。
        for striker, shift in (("felt_small", 0.0), ("softwood_flat", 0.12)):
            row = _vector("r-ok:" + striker, "short", "r-ok", striker, "replica", 0, shift)
            rec = _record(row)
            rec["reference_distance"] = 0.10
            records.append(rec)
        # 分歧复制铃：a 锤正常、b 锤原始超门槛（偏置所致），校正后应收敛。
        row = _vector("r-split:felt_small", "short", "r-split", "felt_small", "replica", 0, 0.0)
        rec_a = _record(row)
        rec_a["reference_distance"] = 0.20
        records.append(rec_a)
        row = _vector("r-split:softwood_flat", "short", "r-split", "softwood_flat",
                      "replica", 0, 0.12)
        rec_b = _record(row)
        rec_b["reference_distance"] = DISTANCE_GATE + 0.05
        records.append(rec_b)
        # 弱音复制铃：一侧无倒谱。
        row = _vector("r-faint:felt_small", "open", "r-faint", "felt_small",
                      "replica", 0, 0.0)
        records.append(_record(row))
        faint = _vector("r-faint:softwood_flat", "open", "r-faint", "softwood_flat",
                        "replica", 0, faint=True)
        records.append(_record(faint))
        return records

    def test_calibration_readback_flags_split_and_faint(self):
        result = service.calibration(self.run_id)
        by_bell = {entry["bell"]: entry for entry in result["bells"]}
        self.assertTrue(by_bell["r-split"]["raw_split"])
        self.assertFalse(by_bell["r-split"]["corrected_split"])
        self.assertTrue(by_bell["r-faint"]["corrected_split"])
        self.assertFalse(by_bell["r-faint"]["handoff_cleared"])
        self.assertEqual(result["handoff_limit"],
                         round(DISTANCE_GATE - HANDOFF_MARGIN, 8))

    def test_plan_caps_two_per_session_and_keeps_pairs_together(self):
        plan = service.plan(self.run_id, capacity=50)
        for session in plan["sessions"]:
            self.assertLessEqual(len(session["queue"]), 2)
        # 听齐的铃都有两侧场次，无单侧孤儿。
        self.assertEqual(plan["bells_partial"], [])
        self.assertIn("r-faint", plan["waiting_bells"] + plan["bells_fully_heard"])

    def test_admit_record_withdraw_makeup_and_readback(self):
        actor = uuid4()
        order = service.admit_pair(
            self.run_id,
            PairOrderInput(profile="short", bell="r-split",
                           striker_a="felt_small", striker_b="softwood_flat"),
            actor,
        )
        self.assertEqual(order["sequence"], 1)
        self.assertEqual(len(order["session_ids"]), 2)
        side_a, side_b = sorted(order["session_ids"])

        service.record(
            self.run_id, side_a,
            ListeningInput(verdict=ListeningVerdict.NORMAL, note="sounds clean"),
            actor,
        )
        # 重复实听被拒绝。
        with self.assertRaises(Problem) as conflict:
            service.record(self.run_id, side_a,
                           ListeningInput(verdict=ListeningVerdict.OFF_TUNE), actor)
        self.assertEqual(conflict.exception.code, "listening_recorded")

        outcome = service.withdraw(
            self.run_id, side_b, WithdrawInput(reason="technician recalled"), actor,
        )
        self.assertEqual(outcome["kept_heard_records"], 1)
        self.assertEqual(outcome["makeup_order"]["sequence"], 2)
        self.assertEqual(outcome["makeup_order"]["kind"], "makeup")
        replacement = outcome["makeup_order"]["session_ids"][0]

        # 撤场场次不能再录，补场场次可以录。
        with self.assertRaises(Problem) as withdrawn:
            service.record(self.run_id, side_b,
                           ListeningInput(verdict=ListeningVerdict.NORMAL), actor)
        self.assertEqual(withdrawn.exception.code, "session_withdrawn")
        service.record(self.run_id, replacement,
                       ListeningInput(verdict=ListeningVerdict.NORMAL), actor)

        board = service.board(self.run_id)
        self.assertEqual(board["queue"], [1, 2])
        readback = service.bell_readback(self.run_id, "r-split")
        self.assertEqual(len(readback["listening_records"]), 2)
        self.assertTrue(readback["dual_striker_initial"]["raw_split"])
        statuses = {s["session_id"]: s["status"] for s in readback["sessions"]}
        self.assertEqual(statuses[side_b], "withdrawn")
        self.assertEqual(statuses[replacement], "heard")

    def test_unknown_bell_side_rejected(self):
        with self.assertRaises(Problem) as problem:
            service.admit_pair(
                self.run_id,
                PairOrderInput(profile="short", bell="ghost",
                               striker_a="felt_small", striker_b="softwood_flat"),
                uuid4(),
            )
        self.assertEqual(problem.exception.code, "unknown_bell_side")


if __name__ == "__main__":
    unittest.main()
