"""Shot-prompt review pause. Default off; edits survive the checkpoint.

The checkbox asks the pipeline to stop after planning and prompt polish,
before any image or video job. Approve writes the edited text into the
saved run and marks only the shots whose video text changed, so a later
H3 compile does not put the old wording back.
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


_HERE = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.abspath(os.path.join(_HERE, "..", "app"))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from services import director_pipeline as pipeline  # noqa: E402


def _plan(**extra):
    plan = {
        "image_prompt": "a red coat on a dock",
        "video_prompt": "she turns toward the water",
        "window_prompts": ["she turns toward the water"],
        "keyframe_prompts": ["close on the coat"],
        "negative_prompt": "",
        "_director_h3_source_prompt": "planner source",
        "_director_h3_compiled_prompt": "she turns toward the water",
        "_director_dialogue_beats": [{"spoken_text": "la la"}],
        "_director_visual_style": "grainy 16mm",
        "_director_music_narrative": {"contract": {"events": []}},
    }
    plan.update(extra)
    return plan


class ShotReviewTests(unittest.TestCase):
    def setUp(self):
        self.originals = {
            "pipelines": pipeline._pipelines,
            "wgp": pipeline._wgp,
        }
        self.temp_dir = tempfile.TemporaryDirectory()
        pipeline._pipelines = {}
        pipeline._wgp = SimpleNamespace(save_path=self.temp_dir.name)

    def tearDown(self):
        pipeline._pipelines = self.originals["pipelines"]
        pipeline._wgp = self.originals["wgp"]
        self.temp_dir.cleanup()

    def test_review_is_off_unless_the_run_asked_for_it(self):
        self.assertFalse(pipeline._lah_review_requested({}))
        self.assertFalse(pipeline._lah_review_requested({"review_shot_prompts": False}))
        self.assertTrue(pipeline._lah_review_requested({
            "review_shot_prompts": True,
            "auto_mode": True,
        }))
        self.assertFalse(pipeline._lah_review_requested({
            "review_shot_prompts": True,
            "_director_queue_entry_id": "held",
        }))
        self.assertFalse(pipeline._lah_review_requested({
            "review_shot_prompts": True,
            "_lah_shot_review_approved": True,
        }))

    def test_pause_comes_after_polish_and_before_image_generation(self):
        source = inspect.getsource(pipeline._run_pipeline)
        polish = source.index("polish_prompts_third_pass")
        pause = source.index("_lah_pause_for_shot_review")
        images = source.index("_run_image_generation(")
        video = source.index("_run_video_generation(")
        self.assertLess(polish, pause)
        self.assertLess(pause, images)
        self.assertLess(images, video)

    def test_unchanged_text_keeps_the_compiler_contract(self):
        plans = [_plan(), _plan(video_prompt="second shot", window_prompts=["second shot"])]
        edited = pipeline._lah_apply_reviewed_shot_prompts(plans, [
            {"image_prompt": "a red coat on a dock", "video_prompt": "she turns toward the water"},
            {"video_prompt": "second shot"},
        ])
        self.assertEqual(edited, 0)
        self.assertEqual(plans[0]["_director_dialogue_beats"], [{"spoken_text": "la la"}])
        self.assertFalse(plans[0].get("_director_prompt_user_edited"))
        self.assertEqual(plans[0]["_director_visual_style"], "grainy 16mm")
        self.assertEqual(plans[1]["_director_music_narrative"]["contract"], {"events": []})

    def test_video_edit_is_authoritative_and_image_edit_is_not_a_video_rewrite(self):
        plans = [_plan(), _plan(video_prompt="leave this", window_prompts=["leave this"])]
        edited = pipeline._lah_apply_reviewed_shot_prompts(plans, [
            {
                "image_prompt": "a blue coat on a dock",
                "video_prompt": "she looks back at the camera",
                "keyframe_prompts": ["close on the coat", "wide on the dock"],
                "negative_prompt": "blurry hands",
            },
            {"image_prompt": "only the picture changes"},
        ])
        self.assertEqual(edited, 2)
        self.assertEqual(plans[0]["video_prompt"], "she looks back at the camera")
        self.assertEqual(plans[0]["window_prompts"], ["she looks back at the camera"])
        self.assertEqual(plans[0]["image_prompt"], "a blue coat on a dock")
        self.assertEqual(plans[0]["keyframe_prompts"], ["close on the coat", "wide on the dock"])
        self.assertEqual(plans[0]["negative_prompt"], "blurry hands")
        self.assertTrue(plans[0]["_director_prompt_user_edited"])
        self.assertEqual(plans[0]["_director_h3_source_prompt"], "she looks back at the camera")
        self.assertEqual(plans[0]["_director_h3_compiled_prompt"], "")
        self.assertEqual(plans[0]["_director_dialogue_beats"], [])
        self.assertEqual(plans[0]["_director_visual_style"], "grainy 16mm")
        self.assertEqual(plans[1]["image_prompt"], "only the picture changes")
        self.assertEqual(plans[1]["video_prompt"], "leave this")
        self.assertFalse(plans[1].get("_director_prompt_user_edited"))
        self.assertEqual(plans[1]["_director_dialogue_beats"], [{"spoken_text": "la la"}])

    def test_several_windows_replace_the_video_text(self):
        plans = [_plan(window_prompts=["first part", "second part"], video_prompt="first part\nsecond part")]
        pipeline._lah_apply_reviewed_shot_prompts(plans, [{
            "window_prompts": ["first part, slower", "second part"],
        }])
        self.assertEqual(plans[0]["window_prompts"], ["first part, slower", "second part"])
        self.assertEqual(plans[0]["video_prompt"], "first part, slower\nsecond part")
        self.assertTrue(plans[0]["_director_prompt_user_edited"])

    def test_reviewed_lyric_replaces_a_quoted_line_and_the_saved_transcript(self):
        plans = [_plan(video_prompt="She sings follow the light while the camera pushes in.")]
        clips = [{"start": 0.0, "end": 2.0, "sung_lyrics": "follow the light"}]
        lyrics = [{"start": 0.0, "end": 2.0, "text": "follow the light", "speaker": "lead"}]
        changed = pipeline._lah_apply_reviewed_shot_prompts(
            plans,
            [{"sung_lyrics": "follow the light home", "video_prompt": plans[0]["video_prompt"]}],
            planned_clips=clips,
            lyrics=lyrics,
        )
        self.assertEqual(changed, 1)
        self.assertEqual(clips[0]["sung_lyrics"], "follow the light home")
        self.assertIn("follow the light home", plans[0]["video_prompt"])
        self.assertNotIn("sings follow the light while", plans[0]["video_prompt"])
        self.assertTrue(plans[0]["_director_prompt_user_edited"])
        self.assertEqual(plans[0]["_lah_sung_lyrics"], "follow the light home")
        self.assertEqual(lyrics[0]["text"], "follow the light home")

    def test_a_lyric_edit_does_not_invent_a_quote(self):
        plans = [_plan(video_prompt="The camera circles the singer.")]
        clips = [{"start": 0.0, "end": 2.0, "sung_lyrics": "follow the light"}]
        pipeline._lah_apply_reviewed_shot_prompts(
            plans,
            [{"sung_lyrics": "follow the light home"}],
            planned_clips=clips,
        )
        self.assertEqual(plans[0]["video_prompt"], "The camera circles the singer.")
        self.assertEqual(clips[0]["sung_lyrics"], "follow the light home")
        self.assertFalse(plans[0].get("_director_prompt_user_edited"))

    def test_sung_lyrics_follow_the_shot_window(self):
        clips = [{"start": 0, "end": 2}, {"start": 2, "end": 4}, {"start": 4, "end": 6}]
        lyrics = [
            {"start": 0.2, "end": 1.5, "text": "follow the light"},
            {"start": 1.6, "end": 2.4, "text": "home"},
            {"start": 5, "end": 5.5, "text": "again"},
        ]
        pipeline._lah_attach_sung_lyrics(clips, lyrics)
        self.assertEqual(clips[0]["sung_lyrics"], "follow the light home")
        # A line that crosses the cut is shown on both shots.
        self.assertEqual(clips[1]["sung_lyrics"], "home")
        self.assertEqual(clips[2]["sung_lyrics"], "again")
        clips[0]["sung_lyrics"] = "kept"
        pipeline._lah_attach_sung_lyrics(clips, lyrics)
        self.assertEqual(clips[0]["sung_lyrics"], "kept")

    def test_typed_lyrics_are_sliced_onto_each_shot(self):
        lines = [
            "Purple submarines carry cinnamon clocks",
            "Yellow taxis argue with the rain",
            "Silver foxes borrow borrowed socks",
            "Quiet thunder signs the windowpane",
            "Hold the lantern higher than the tide",
            "Count the sparks before they hide",
            "Leave a light along the river side",
            "Sing it back when morning arrives",
        ]
        sheet = "\n".join(lines)
        # Each transcript window repeats the whole paste. Matching that text
        # used to pin every typed line in the first window, and the review
        # then showed the entire sheet on a shot.
        whisper = [
            {"start": index * 10.0, "end": (index + 1) * 10.0, "text": sheet, "speaker": "lead"}
            for index in range(8)
        ]
        clips = [{"start": index * 10.0, "end": (index + 1) * 10.0} for index in range(8)]
        plans = [{} for _ in clips]
        params = {
            "pipeline_type": "music_video",
            "scene_description": "A stage performance.",
            "lyrics": whisper,
            "typed_lyrics": sheet,
        }
        pipeline._lah_apply_shot_sung_lyrics(clips, plans, params)
        full = " ".join(lines)
        self.assertIn(lines[0], clips[0]["sung_lyrics"])
        self.assertNotIn(lines[-1], clips[0]["sung_lyrics"])
        self.assertIn(lines[-1], clips[-1]["sung_lyrics"])
        self.assertNotIn(lines[0], clips[-1]["sung_lyrics"])
        for clip, plan in zip(clips, plans):
            self.assertNotEqual(clip.get("sung_lyrics"), full)
            self.assertNotIn(full, clip.get("sung_lyrics") or "")
            self.assertEqual(plan.get("_lah_sung_lyrics"), clip.get("sung_lyrics"))
            self.assertLess(len(clip["sung_lyrics"]), len(full))

    def test_one_block_paste_is_divided_across_shots(self):
        lines = [
            "Purple submarines carry cinnamon clocks",
            "Yellow taxis argue with the rain",
            "Silver foxes borrow borrowed socks",
            "Quiet thunder signs the windowpane",
        ]
        sheet = " ".join(lines)
        whisper = [{"start": 0.0, "end": 40.0, "text": "unrelated vocal noise here", "speaker": "lead"}]
        clips = [{"start": index * 10.0, "end": (index + 1) * 10.0} for index in range(4)]
        plans = [{} for _ in clips]
        params = {
            "pipeline_type": "music_video",
            "scene_description": "A stage performance.",
            "lyrics": whisper,
            "typed_lyrics": sheet,
        }
        pipeline._lah_apply_shot_sung_lyrics(clips, plans, params)
        self.assertTrue(clips[0]["sung_lyrics"])
        self.assertNotEqual(clips[0]["sung_lyrics"], sheet)
        self.assertNotEqual(clips[-1]["sung_lyrics"], sheet)
        self.assertNotEqual(clips[0]["sung_lyrics"], clips[-1]["sung_lyrics"])
        for clip in clips:
            self.assertNotIn(sheet, clip.get("sung_lyrics") or "")
            self.assertLess(len(clip["sung_lyrics"]), len(sheet))

    def test_negative_prompt_is_sent_only_when_a_shot_has_one(self):
        self.assertEqual(pipeline._lah_shot_negative_prompt({}), "")
        self.assertEqual(pipeline._lah_shot_negative_prompt({"negative_prompt": "  blur  "}), "blur")
        self.assertEqual(
            pipeline._lah_combined_negative_prompt([
                {"negative_prompt": ""},
                {"negative_prompt": "blur"},
                {"negative_prompt": "blur"},
                {"negative_prompt": "watermark"},
            ]),
            "blur, watermark",
        )
        self.assertEqual(pipeline._lah_combined_negative_prompt([_plan()]), "")

    def _record(self, pid="revw", **params):
        record = {
            "id": pid,
            "status": "running",
            "phase": "planning",
            "params": {
                "review_shot_prompts": True,
                "auto_mode": True,
                "lyrics": [{"start": 0, "end": 2, "text": "follow the light"}],
                **params,
            },
            "clip_plans": [_plan()],
            "_planned_clips": [{"start": 0, "end": 2, "section_label": "verse"}],
            "clip_images": [],
            "output_files": [],
            "pause_reason": None,
            "out_dir": self.temp_dir.name,
            "created_at": time.time(),
        }
        pipeline._pipelines[pid] = record
        return record

    def test_pause_waits_and_the_approved_edit_is_what_resume_will_read(self):
        record = self._record()
        holder = {}

        def run():
            plans, params = pipeline._lah_pause_for_shot_review(
                "revw",
                record["params"],
                record["clip_plans"],
                record["_planned_clips"],
                prepared_revision=False,
            )
            holder["plans"] = plans
            holder["params"] = params

        thread = threading.Thread(target=run)
        thread.start()
        for _ in range(50):
            if record["status"] == "paused":
                break
            time.sleep(0.05)
        self.assertEqual(record["status"], "paused")
        self.assertEqual(record["pause_reason"], "awaiting_review")
        self.assertEqual(record["phase"], "awaiting_review")
        saved = pipeline.load_pipeline_state(self.temp_dir.name, "revw")
        self.assertEqual(saved["status"], "paused")
        self.assertEqual(saved["clips"][0]["video_prompt"], "she turns toward the water")
        self.assertEqual(saved["clips"][0]["planned_clip"]["sung_lyrics"], "follow the light")

        self.assertTrue(pipeline.continue_pipeline("revw", {"clip_plans": [{
            "video_prompt": "she waves at the boat",
            "image_prompt": "a red coat on a dock",
        }]}))
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(holder["plans"][0]["video_prompt"], "she waves at the boat")
        self.assertTrue(holder["plans"][0]["_director_prompt_user_edited"])
        self.assertEqual(holder["plans"][0]["_director_visual_style"], "grainy 16mm")
        self.assertTrue(holder["params"]["_lah_shot_review_approved"])
        self.assertEqual(record["status"], "running")
        saved = pipeline.load_pipeline_state(self.temp_dir.name, "revw")
        self.assertEqual(saved["clips"][0]["video_prompt"], "she waves at the boat")
        self.assertTrue(saved["clips"][0]["_director_prompt_user_edited"])
        self.assertTrue(saved["_params_snapshot"]["_lah_shot_review_approved"])
        self.assertFalse(pipeline._lah_review_requested(holder["params"]))

        skipped = pipeline._lah_pause_for_shot_review(
            "revw", holder["params"], holder["plans"], record["_planned_clips"],
            prepared_revision=False,
        )
        self.assertEqual(skipped[0][0]["video_prompt"], "she waves at the boat")
        self.assertEqual(record["pause_reason"], None)

    def test_queue_auto_off_and_prepared_revisions_do_not_pause(self):
        record = self._record(_director_queue_entry_id="held")
        plans, _params = pipeline._lah_pause_for_shot_review(
            "revw", record["params"], record["clip_plans"], record["_planned_clips"],
            prepared_revision=False,
        )
        self.assertEqual(record["status"], "running")
        self.assertEqual(plans[0]["video_prompt"], "she turns toward the water")

        record["params"].pop("_director_queue_entry_id")
        record["params"]["auto_mode"] = False
        pipeline._lah_pause_for_shot_review(
            "revw", record["params"], record["clip_plans"], record["_planned_clips"],
            prepared_revision=False,
        )
        self.assertEqual(record["status"], "running")

        record["params"]["auto_mode"] = True
        record["params"]["prepared_clip_plans"] = [{"video_prompt": "already reviewed"}]
        pipeline._lah_pause_for_shot_review(
            "revw", record["params"], record["clip_plans"], record["_planned_clips"],
            prepared_revision=False,
        )
        self.assertEqual(record["status"], "running")

    def test_stopped_run_can_approve_the_saved_review(self):
        record = self._record()
        record["status"] = "cancelled"
        pipeline._save_pipeline_state("revw")
        self.assertTrue(pipeline._lah_approve_saved_shot_review(self.temp_dir.name, "revw"))
        saved = pipeline.load_pipeline_state(self.temp_dir.name, "revw")
        self.assertTrue(saved["_params_snapshot"]["_lah_shot_review_approved"])

    def test_fresh_start_drops_a_forged_approval_flag(self):
        params = {
            "pipeline_type": "music_video",
            "review_shot_prompts": True,
            "_lah_shot_review_approved": True,
        }
        with patch.object(pipeline, "_start_pipeline_worker"):
            pid = pipeline.start_pipeline(params)
        stored = pipeline._pipelines[pid]["params"]
        self.assertTrue(stored["review_shot_prompts"])
        self.assertNotIn("_lah_shot_review_approved", stored)


if __name__ == "__main__":
    unittest.main()
