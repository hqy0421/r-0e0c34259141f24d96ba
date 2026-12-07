import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from stagevocab.library import Library, synthetic, with_occlusion, OCCLUSION_HIDDEN
from stagevocab.motion import parse_clip, phases, missing_wrists
from stagevocab.suggest import Suggestions
from stagevocab.web import make_server


class MotionTests(unittest.TestCase):
    def test_canonical_identity_tracks_frames_and_timestamps(self):
        clip = synthetic("wing")
        reordered = {"frames": [
            {"joints": dict(reversed(list(frame["joints"].items()))), "at": frame["at"]}
            for frame in clip.record()["frames"]
        ]}
        self.assertEqual(parse_clip(reordered).identity, clip.identity)
        reordered["frames"][-1]["at"] += 1
        self.assertNotEqual(parse_clip(reordered).identity, clip.identity)

    def test_parse_rejects_missing_joints_and_duplicate_timestamps(self):
        source = synthetic("wing").record()
        del source["frames"][8]["joints"]["right_wrist"]
        with self.assertRaisesRegex(ValueError, "七个关节"):
            parse_clip(source)
        source = synthetic("wing").record()
        source["frames"][8]["at"] = source["frames"][7]["at"]
        with self.assertRaisesRegex(ValueError, "严格递增"):
            parse_clip(source)

    def test_occluded_wrist_is_kept_missing_and_only_visible_frames_count(self):
        clip = with_occlusion("wing", OCCLUSION_HIDDEN)
        # Original coordinates are preserved as null, never interpolated.
        self.assertIsNone(clip.frames[7].joint("right_wrist"))
        self.assertIsNotNone(clip.frames[5].joint("right_wrist"))
        report = missing_wrists(clip)
        self.assertEqual(report["right_wrist"], [6, 7, 8, 9, 10, 11])
        self.assertEqual(report["left_wrist"], [])
        # Identity round trip keeps the null readings.
        self.assertEqual(parse_clip(clip.record()).identity, clip.identity)
        stroke = next(part for part in phases(clip) if part.name == "主动作")
        self.assertIsNone(stroke.values["right_height"])
        self.assertEqual(stroke.support["right_height"], ())
        # The visible left wrist is still measured, only from its visible frames.
        self.assertIsNotNone(stroke.values["left_height"])
        self.assertEqual(stroke.support["left_height"], tuple(range(6, 12)))
        # A non-wrist joint is never allowed to go missing.
        bad = synthetic("wing").record()
        bad["frames"][3]["joints"]["hip"] = None
        with self.assertRaisesRegex(ValueError, "仅手腕"):
            parse_clip(bad)

    def test_key_phase_fully_occluded_withholds_conclusion(self):
        with TemporaryDirectory() as directory:
            library = Library(Path(directory) / "lesson.sqlite3")
            suggestions = Suggestions(library)
            partial = suggestions.for_clip(with_occlusion("wing", OCCLUSION_HIDDEN))
            self.assertTrue(partial["conclusive"])
            hidden = {"left_wrist": (6, 7, 8, 9, 10, 11),
                      "right_wrist": (6, 7, 8, 9, 10, 11)}
            blind = suggestions.for_clip(with_occlusion("wing", hidden))
            self.assertFalse(blind["conclusive"])
            self.assertIn("主动作", blind["reason"])
            # Every candidate shares the blind spot; ranking rows still exist.
            self.assertEqual(len(blind["ranking"]), len(library.vocabulary()))

    def test_evidence_uses_only_co_observed_metrics_and_visible_windows(self):
        with TemporaryDirectory() as directory:
            library = Library(Path(directory) / "lesson.sqlite3")
            suggestions = Suggestions(library)
            clip = with_occlusion("wing", OCCLUSION_HIDDEN)
            result = suggestions.for_clip(clip)
            top = next(row for row in result["ranking"] if row["word"]["id"] == "wing")
            # No admissible detail references a metric missing on either side.
            self.assertNotIn(("主动作", "right_height"),
                             {(d["phase"], d["metric"]) for d in top["evidence"]})
            needed = {"spread": ("left_wrist", "right_wrist")}
            for detail in top["evidence"]:
                wrists = needed.get(detail["metric"],
                                    (("left_wrist",) if detail["metric"].startswith("left")
                                     else ("right_wrist",)))
                self.assertTrue(all(clip.frames[i].joint(wrist) is not None
                                    for wrist in wrists
                                    for i in range(detail["source"][0], detail["source"][1])))
            unobserved = {(row["phase"], row["metric"]) for row in top["unobserved"]}
            self.assertIn(("主动作", "right_height"), unobserved)
            # Each visible window lies inside the metric's supporting frames.
            for detail in top["evidence"]:
                support = set(detail["source_support"])
                self.assertTrue(set(range(detail["source"][0], detail["source"][1])).issubset(support))

    def test_phase_intervals_cover_source_once_and_measure_real_change(self):
        clip = synthetic("wing")
        parts = phases(clip)
        occupied = [index for part in parts for index in range(part.start, part.stop)]
        self.assertEqual(occupied, list(range(len(clip.frames))))
        self.assertGreater(parts[1].values["right_travel"], parts[0].values["right_travel"])
        self.assertGreater(parts[1].values["right_height"], phases(synthetic("seed"))[1].values["right_height"])

    def test_rank_uses_motion_and_returns_real_evidence(self):
        with TemporaryDirectory() as directory:
            library = Library(Path(directory) / "lesson.sqlite3")
            suggestions = Suggestions(library)
            for label in ("wing", "seed", "gather", "shelter", "marker"):
                clip = synthetic(label, 1.4, 9)
                result = suggestions.for_clip(clip)
                self.assertTrue(result["conclusive"])
                self.assertEqual(result["ranking"][0]["word"]["id"], label)
                self.assertLess(result["ranking"][0]["distance"], .001)
            motion = phases(synthetic("wing"))
            result = suggestions.contrast("wing", "seed")
            self.assertEqual(result["rival"]["id"], "seed")
            for detail in result["evidence"]:
                part = next(part for part in motion if part.name == detail["phase"])
                self.assertEqual(detail["source"], [part.start, part.stop])
                self.assertAlmostEqual(detail["actual"], part.values[detail["metric"]], places=3)


class HTTPStudioTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "lesson.sqlite3"
        self.server = make_server(self.path, "127.0.0.1", 0)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def api(self, path, payload=None):
        args = {} if payload is None else {
            "data": json.dumps(payload).encode(), "headers": {"Content-Type": "application/json"}
        }
        with urlopen(Request(self.url + "/api" + path, **args), timeout=3) as response:
            return json.load(response)

    def test_public_flow_from_demo_to_miss_and_attempt(self):
        with urlopen(self.url + "/", timeout=3) as page:
            self.assertIn(b"/studio.js", page.read())
        demo = self.api("/demos/overlap")
        clip_id = demo["id"]
        reviewed = self.api("/clips/" + clip_id)
        self.assertEqual(reviewed["ranking"][0]["word"]["id"], "wing")
        self.assertTrue(reviewed["conclusive"])
        review = self.api("/reviews", {"clip_id": clip_id, "word_id": "seed", "rationale": "教学语境"})
        self.assertEqual(review["outcome"], "错例")
        self.assertEqual(review["proposed"]["id"], "wing")
        self.assertEqual(self.api("/reviews?misses=1")[0]["id"], review["id"])
        request = {"review_id": review["id"]}
        exercise = self.api("/exercises", request)
        self.assertEqual(exercise, self.api("/exercises", request))
        self.assertEqual(exercise["clip_id"], clip_id)
        self.assertNotIn("answer", exercise)
        self.assertNotIn("contrast", exercise)
        frames = self.api("/media/" + clip_id)["frames"]
        self.assertEqual(exercise["segments"][-1]["stop"], len(frames))
        self.assertEqual(frames, reviewed["clip"]["frames"])
        exercise_path = f"/exercises/{exercise['id']}"
        wrong = self.api(exercise_path + "/answer", {"choice": "wing"})
        right = self.api(exercise_path + "/answer", {"choice": "seed"})
        self.assertFalse(wrong["correct"])
        self.assertTrue(right["correct"])
        self.assertEqual(wrong["contrast"]["rival"]["id"], "wing")
        self.assertGreater(right["attempt_id"], wrong["attempt_id"])
        with Library(self.path).write() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 2)

    def test_import_replay_and_bad_submission(self):
        payload = synthetic("seed", 1.25).record()
        imported = self.api("/clips", payload)
        self.assertEqual(imported, self.api("/clips", payload))
        self.assertEqual(self.api("/media/" + imported["id"]), json.loads(json.dumps(payload)))
        for path, invalid in (
            ("/reviews", {"clip_id": imported["id"], "word_id": "unknown"}),
            ("/clips", {"frames": []}),
            ("/exercises", {"review_id": True}),
        ):
            with self.subTest(path=path), self.assertRaises(HTTPError) as failure:
                self.api(path, invalid)
            self.assertEqual(failure.exception.code, 400)
        self.assertEqual(self.api("/reviews"), [])
        self.assertEqual(self.api("/exercises"), [])

    def test_occluded_demo_reports_missing_frames_and_withholds_or_confirms(self):
        demo = self.api("/demos/occlusion")
        inspected = self.api("/clips/" + demo["id"])
        # Replay metadata names the wrist and the exact frames not observed.
        self.assertEqual(inspected["missing"]["joints"][0]["joint"], "right_wrist")
        self.assertEqual(inspected["missing"]["joints"][0]["frames"], [6, 7, 8, 9, 10, 11])
        # Stored media keeps the null original coordinates.
        self.assertIsNone(self.api("/media/" + demo["id"])["frames"][7]["joints"]["right_wrist"])
        # The left wrist still carries the key action, so a ranking is allowed.
        self.assertTrue(inspected["conclusive"])
        top = inspected["ranking"][0]
        stroke_evidence = [row for row in top["evidence"] if row["phase"] == "主动作"]
        self.assertTrue(stroke_evidence)
        for row in stroke_evidence:
            # Every clickable interval contains only frames where the metric wrist is visible.
            raw = inspected["clip"]["frames"]
            wrists = ("left_wrist",) if row["metric"].startswith("left") else (
                ("right_wrist",) if row["metric"].startswith("right") else
                ("left_wrist", "right_wrist"))
            self.assertTrue(all(all(raw[i]["joints"][w] is not None for w in wrists)
                                for i in range(row["source"][0], row["source"][1])))
        # Teacher can still confirm; the snapshot stores the visible-evidence ranking.
        record = self.api("/reviews", {"clip_id": demo["id"], "word_id": "wing"})
        self.assertEqual(record["outcome"], "一致")

    def test_fully_blind_clip_withholds_first_choice_but_allows_confirmation(self):
        payload = with_occlusion("wing", {
            "left_wrist": (6, 7, 8, 9, 10, 11),
            "right_wrist": (6, 7, 8, 9, 10, 11),
        }).record()
        clip_id = self.api("/clips", payload)["id"]
        inspected = self.api("/clips/" + clip_id)
        self.assertFalse(inspected["conclusive"])
        self.assertIn("主动作", inspected["reason"])
        record = self.api("/reviews", {"clip_id": clip_id, "word_id": "seed"})
        self.assertEqual(record["outcome"], "无建议")
        self.assertIsNone(record["proposed"])


if __name__ == "__main__":
    unittest.main()
