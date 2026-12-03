"""Domain-level tests for dual-striker correction and listening scheduling."""
import unittest

from src.domain.correction import calibrate, striker_bias
from src.domain import listening, listening_board


def strike(identifier, profile, bell, striker, kind, distance, vector, reason="reference_match"):
    return {
        "id": identifier, "profile": profile, "bell": bell, "striker": striker,
        "reading_kind": kind, "reference_distance": distance,
        "cepstral_vector": ",".join(f"{coef:.6f}" for coef in vector),
        "reason": reason,
    }


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        # 两个款型，每款三件参考铃，每件两锤；两锤倒谱相差一个固定偏置。
        self.records = []
        for profile in ("short", "open"):
            base = [1.0, 0.4, 0.1] if profile == "short" else [0.7, 0.9, 0.2]
            for bell_index in range(3):
                bell = f"ref-{profile}-{bell_index}"
                wobble = [bell_index * 0.01] * 3
                self.records.append(strike(
                    f"{bell}-a", profile, bell, "hammer_a", "reference",
                    0.1, [b + w for b, w in zip(base, wobble)]))
                self.records.append(strike(
                    f"{bell}-b", profile, bell, "hammer_b", "reference",
                    0.1, [b + w + 0.05 for b, w in zip(base, wobble)]))

    def test_bias_is_opposite_and_zero_mean(self):
        bias = striker_bias(self.records)
        short = bias["short"]
        for term in range(3):
            self.assertAlmostEqual(short["hammer_a"][term] + short["hammer_b"][term], 0.0, places=8)

    def test_split_verdict_resolved_after_correction(self):
        # 同一件复制铃：a 锤原始判正常，b 锤因偏置被推高判走音。
        self.records.append(strike("rep-1-a", "short", "rep-1", "hammer_a", "replica", 0.30,
                                   [1.05, 0.42, 0.11], "reference_match"))
        self.records.append(strike("rep-1-b", "short", "rep-1", "hammer_b", "replica", 0.36,
                                   [1.10, 0.47, 0.16], "compare_sustain_color"))
        result = calibrate(self.records)
        bell = next(item for item in result["bells"] if item["bell"] == "rep-1")
        self.assertTrue(bell["raw_split"])
        self.assertFalse(bell["corrected_split"])
        # 两锤校正后距离应一致（同一音色），且都压到留余量的交班线内。
        distances = {item["striker"]: item["corrected_distance"] for item in bell["strikes"]}
        self.assertAlmostEqual(distances["hammer_a"], distances["hammer_b"], places=6)
        self.assertTrue(bell["handoff_cleared"])
        self.assertTrue(result["all_cleared"])

    def test_faint_bell_blocks_handoff_and_keeps_disagreement(self):
        self.records.append(strike("rep-2-a", "open", "rep-2", "hammer_a", "replica", 0.2,
                                   [0.72, 0.91, 0.21]))
        self.records.append(strike("rep-2-b", "open", "rep-2", "hammer_b", "replica", None,
                                   [], reason="repeat_faint_capture"))
        result = calibrate(self.records)
        bell = next(item for item in result["bells"] if item["bell"] == "rep-2")
        self.assertTrue(bell["corrected_split"])
        self.assertFalse(bell["handoff_cleared"])
        self.assertFalse(result["all_cleared"])
        self.assertIn("rep-2", result["disagreement_bells"])


class SchedulingTests(unittest.TestCase):
    def _bell(self, bell, profile, strikers, faint=False):
        return {
            "bell": bell, "profile": profile,
            "strikers": list(strikers), "raw_split": True,
            "corrected_split": True, "handoff_cleared": False,
            "strikes": [
                {"bell": bell, "striker": striker, "faint": faint,
                 "corrected_distance": 0.4, "raw_verdict": "off_tune",
                 "corrected_verdict": "off_tune"}
                for striker in strikers
            ],
        }

    def test_sessions_hold_two_same_profile_same_striker(self):
        calibration = {"bells": [
            self._bell("r1", "short", ("a", "b")),
            self._bell("r2", "short", ("a", "b")),
        ]}
        plan = listening.schedule(calibration, capacity=10)
        # 两组 (short,a)/(short,b)，每组两铃合并成一场两件。
        self.assertEqual(plan["sessions_used"], 2)
        for session in plan["sessions"]:
            self.assertLessEqual(len(session["queue"]), 2)
        self.assertEqual(plan["bells_fully_heard"], ["r1", "r2"])

    def test_capacity_prefers_fully_heard_bells(self):
        # 每件铃需两侧；容量 4 场最多听齐 4 件，第 5 件整件等待，不留单侧孤儿。
        calibration = {"bells": [
            self._bell(f"r{i}", "short", ("a", "b")) for i in range(5)
        ]}
        plan = listening.schedule(calibration, capacity=4)
        self.assertEqual(len(plan["bells_fully_heard"]), 4)
        self.assertEqual(plan["bells_partial"], [])
        self.assertEqual(set(plan["waiting_bells"]), {"r0", "r1", "r2", "r3", "r4"} - set(plan["bells_fully_heard"]))
        self.assertEqual(len(plan["waiting_bells"]), 1)

    def test_capacity_zero_plans_nothing(self):
        calibration = {"bells": [self._bell("r1", "short", ("a", "b"))]}
        plan = listening.schedule(calibration, capacity=0)
        self.assertEqual(plan["sessions"], [])
        self.assertEqual(plan["waiting_bells"], ["r1"])


class LegacyHandoffTests(unittest.TestCase):
    def test_legacy_plan_keeps_capacity_contract(self):
        from src.domain import handoff
        records = [
            {"id": "s1", "profile": "short", "bell": "r1", "striker": "a",
             "reason": "repeat_faint_capture", "reference_distance": None, "review": True},
            {"id": "s2", "profile": "short", "bell": "r2", "striker": "a",
             "reason": "compare_sustain_color", "reference_distance": 0.5, "review": True},
        ]
        plan = handoff.plan(records, 1)
        self.assertEqual(plan["capacity_unit"], "one_striker_reference_listening_setup")
        self.assertEqual(plan["unused_setup_slots"], 0)
        self.assertEqual(len(plan["items"]), 1)
        self.assertLessEqual(len(plan["items"][0]["queue"]), 2)


class BoardTests(unittest.TestCase):
    def test_pair_requires_both_sides_and_orders_by_confirmation(self):
        board = listening_board.new_board()
        first = listening_board.admit_pair(
            board, profile="short", bell="r1", striker_a="a", striker_b="b",
            confirmed_at="2026-12-03T09:00:00Z")
        second = listening_board.admit_pair(
            board, profile="open", bell="r2", striker_a="a", striker_b="b",
            confirmed_at="2026-12-03T09:05:00Z")
        self.assertEqual([order["sequence"] for order in listening_board.queue(board)], [1, 2])
        self.assertEqual(len(first["session_ids"]), 2)
        self.assertEqual(second["sequence"], 2)

    def test_withdraw_keeps_heard_side_and_makes_up_missing_side(self):
        board = listening_board.new_board()
        listening_board.admit_pair(board, profile="short", bell="r1",
                                   striker_a="a", striker_b="b",
                                   confirmed_at="2026-12-03T09:00:00Z")
        side_a = "ord-1:r1:a"
        side_b = "ord-1:r1:b"
        listening_board.record_listening(
            board, session_id=side_a, verdict="normal", actor="tech-1",
            heard_at="2026-12-03T10:00:00Z")
        outcome = listening_board.withdraw(
            board, session_id=side_b, confirmed_at="2026-12-03T10:30:00Z",
            reason="technician recalled")
        self.assertTrue(outcome["kept_heard_record"])
        self.assertEqual(outcome["replacement"]["replaces"], side_b)
        # 补场单排在原单之后，确认序号单调。
        sequences = [order["sequence"] for order in listening_board.queue(board)]
        self.assertEqual(sequences, [1, 2])
        readback = listening_board.bell_readback(board, "r1")
        self.assertEqual(len(readback["listening_records"]), 1)
        self.assertEqual(readback["listening_records"][0]["session_id"], side_a)
        self.assertEqual(readback["sides"]["b"][-1]["status"], "scheduled")

    def test_double_recording_rejected(self):
        board = listening_board.new_board()
        listening_board.admit_pair(board, profile="short", bell="r1",
                                   striker_a="a", striker_b="b",
                                   confirmed_at="2026-12-03T09:00:00Z")
        listening_board.record_listening(
            board, session_id="ord-1:r1:a", verdict="normal", actor="tech-1",
            heard_at="2026-12-03T10:00:00Z")
        with self.assertRaises(ValueError):
            listening_board.record_listening(
                board, session_id="ord-1:r1:a", verdict="off_tune", actor="tech-1",
                heard_at="2026-12-03T10:05:00Z")


if __name__ == "__main__":
    unittest.main()
