"""Character photos condition only the Flux shots that feature that person."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch


_HERE = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.path.abspath(os.path.join(_HERE, "..", "app"))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from services import director_pipeline as pipeline  # noqa: E402
from services.director.orchestrator import (  # noqa: E402
    DirectorFlags,
    DirectorOrchestrator,
)
from services.director.schema import (  # noqa: E402
    AudioPlan,
    CameraPlan,
    ProductionPlan,
    ShotPlan,
    SubjectRef,
)


def _touch(directory: str, name: str) -> str:
    path = os.path.join(directory, name)
    with open(path, "wb") as handle:
        handle.write(b"image")
    return path


class FluxShotReferenceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.originals = {
            "pipelines": pipeline._pipelines,
            "wgp": pipeline._wgp,
        }
        pipeline._pipelines = {}
        pipeline._wgp = SimpleNamespace(save_path=self.temp_dir.name)

    def tearDown(self):
        pipeline._pipelines = self.originals["pipelines"]
        pipeline._wgp = self.originals["wgp"]
        self.temp_dir.cleanup()

    def _pipeline(self, pid: str) -> dict:
        record = {
            "id": pid,
            "status": "running",
            "phase": "generating_images",
            "progress": {},
            "clip_plans": [],
            "clip_images": [],
            "output_files": [],
            "created_at": time.time(),
            "params": {"pipeline_type": "music_video"},
            "pause_reason": None,
            "out_dir": self.temp_dir.name,
        }
        pipeline._pipelines[pid] = record
        return record

    def test_cast_id_label_and_prompt_tag_select_one_character(self):
        mara = _touch(self.temp_dir.name, "mara.jpg")
        jon = _touch(self.temp_dir.name, "jon.jpg")
        params = {
            "character_ref_paths": [mara, jon],
            "character_ref_labels": ["Mara", "Jon"],
            "characters": [
                {"name": "Mara", "description": "silver braids"},
                {"name": "Jon", "description": "short black hair"},
            ],
        }
        by_id = pipeline._director_shot_character_refs(
            {"_director_subjects_on_screen": [{"character_id": "char_0"}]},
            params,
        )
        by_label = pipeline._director_shot_character_refs(
            {"image_prompt": "Close portrait of Jon at the piano"},
            params,
        )
        by_tag = pipeline._director_shot_character_refs(
            {"image_prompt": "Use character ref 1 for the singer"},
            params,
        )
        neither = pipeline._director_shot_character_refs(
            {
                "image_prompt": "A stranger crosses the alley",
                "_director_subjects_on_screen": [{
                    "character_id": "char_9",
                    "visual_description": "a stranger",
                }],
            },
            params,
        )
        self.assertEqual(by_id, [mara])
        self.assertEqual(by_label, [jon])
        self.assertEqual(by_tag, [mara])
        self.assertEqual(neither, [])

    def test_single_unlabeled_character_ref_follows_prompt_not_every_shot(self):
        face = _touch(self.temp_dir.name, "face.jpg")
        params = {"character_ref_paths": [face], "character_ref_labels": [""]}
        featured = pipeline._director_shot_character_refs(
            {"image_prompt": "the woman from the reference image sings"},
            params,
        )
        extra = pipeline._director_shot_character_refs(
            {"image_prompt": "a crowd of strangers dances in the street"},
            params,
        )
        style_suffix = pipeline._director_shot_character_refs(
            {
                "image_prompt": (
                    "a stranger waits on the platform. Preserve character "
                    "identity, attire, body attributes, and the art style "
                    "of the reference image."
                ),
            },
            params,
        )
        self.assertEqual(featured, [face])
        self.assertEqual(extra, [])
        self.assertEqual(style_suffix, [])

    def test_labeled_location_is_limited_and_unlabeled_location_stays_global(self):
        kitchen = _touch(self.temp_dir.name, "kitchen.jpg")
        roof = _touch(self.temp_dir.name, "roof.jpg")
        plain = _touch(self.temp_dir.name, "plain.jpg")
        labeled = {
            "location_ref_paths": [kitchen, roof],
            "location_ref_labels": ["kitchen", "rooftop"],
        }
        self.assertEqual(
            pipeline._director_shot_location_refs(
                {"image_prompt": "wide shot in the kitchen"},
                labeled,
            ),
            [kitchen],
        )
        self.assertEqual(
            pipeline._director_shot_location_refs(
                {"_director_environment": "the rooftop at night"},
                labeled,
            ),
            [roof],
        )
        self.assertEqual(
            pipeline._director_shot_location_refs(
                {"image_prompt": "close portrait"},
                labeled,
            ),
            [kitchen, roof],
        )
        self.assertEqual(
            pipeline._director_shot_location_refs(
                {"_director_location_id": "alley", "image_prompt": "a doorway"},
                labeled,
            ),
            [],
        )
        self.assertEqual(
            pipeline._director_shot_location_refs(
                {"image_prompt": "anywhere"},
                {"location_ref_paths": [plain], "location_ref_labels": [""]},
            ),
            [plain],
        )

    def test_generate_path_keeps_one_character_ref_off_other_shots(self):
        pid = "pipe-one-face"
        self._pipeline(pid)
        face = _touch(self.temp_dir.name, "face.jpg")
        stage = _touch(self.temp_dir.name, "stage.jpg")
        params = {
            "scene_description": "A singer and a crowd",
            "image_model": "flux2_klein_9b",
            "character_ref_paths": [face],
            "character_ref_labels": ["the singer"],
            "location_ref_paths": [stage],
            "location_ref_labels": ["concert stage"],
        }
        plans = [
            {
                "image_prompt": "the singer from the reference image on the concert stage",
                "_director_subjects_on_screen": [{
                    "character_id": "char_0",
                    "visual_description": "the singer from the reference image",
                }],
                "keyframe_prompts": ["the singer from the reference image raises a hand"],
            },
            {
                "image_prompt": "a stranger in a coat crosses the concert stage",
                "image_source": "previous",
                "_director_subjects_on_screen": [{
                    "character_id": "char_1",
                    "visual_description": "a stranger in a coat",
                }],
            },
            {
                "image_prompt": "wide view of the empty concert stage",
            },
        ]
        submitted: list[dict] = []
        names = iter(["anchor.jpg", "lead.jpg", "lead-kf.jpg", "extra.jpg", "empty.jpg"])

        def fake_submit(gen_params, **_kwargs):
            submitted.append({
                "image_refs": list(gen_params.get("image_refs") or []),
            })
            filename = next(names)
            _touch(self.temp_dir.name, filename)
            return [filename]

        with patch.object(pipeline, "_submit_and_wait", side_effect=fake_submit):
            images, keyframes = pipeline._run_image_generation(
                pid, params, plans, out_dir=self.temp_dir.name,
            )

        anchor = os.path.realpath(os.path.join(self.temp_dir.name, "anchor.jpg"))
        lead = os.path.join(self.temp_dir.name, "lead.jpg")
        self.assertEqual(images, ["lead.jpg", "extra.jpg", "empty.jpg"])
        self.assertEqual(keyframes, [["lead-kf.jpg"], [], []])
        self.assertEqual(submitted[0]["image_refs"], [face])
        self.assertEqual(submitted[1]["image_refs"], [anchor, face, stage])
        self.assertEqual(submitted[2]["image_refs"], [lead, face, stage])
        self.assertEqual(submitted[3]["image_refs"], [lead, stage])
        self.assertNotIn(face, submitted[3]["image_refs"])
        self.assertNotIn(anchor, submitted[3]["image_refs"])
        self.assertEqual(submitted[4]["image_refs"], [stage])
        self.assertNotIn(face, submitted[4]["image_refs"])

    def test_user_style_ref_stays_on_every_shot(self):
        pid = "pipe-style-ref"
        self._pipeline(pid)
        style = _touch(self.temp_dir.name, "style.jpg")
        face = _touch(self.temp_dir.name, "face.jpg")
        params = {
            "reference_image_path": style,
            "image_model": "flux2_klein_9b",
            "character_ref_paths": [face],
        }
        plans = [
            {
                "image_prompt": "the woman from the reference image",
                "_director_subjects_on_screen": [{"character_id": "char_0"}],
            },
            {"image_prompt": "three extras at a table"},
        ]
        submitted: list[dict] = []

        def fake_submit(gen_params, **_kwargs):
            submitted.append({
                "image_refs": list(gen_params.get("image_refs") or []),
            })
            filename = f"shot-{len(submitted)}.jpg"
            _touch(self.temp_dir.name, filename)
            return [filename]

        with patch.object(pipeline, "_submit_and_wait", side_effect=fake_submit):
            pipeline._run_image_generation(
                pid, params, plans, out_dir=self.temp_dir.name,
            )

        self.assertEqual(len(submitted), 2)
        self.assertEqual(submitted[0]["image_refs"], [style, face])
        self.assertEqual(submitted[1]["image_refs"], [style])

    def test_rerun_does_not_attach_character_ref_to_an_extra(self):
        pid = "pipe-rerun-face"
        record = self._pipeline(pid)
        record["status"] = "completed"
        face = _touch(self.temp_dir.name, "face.jpg")
        record["params"] = {
            "pipeline_type": "music_video",
            "image_model": "flux2_klein_9b",
            "character_ref_paths": [face],
            "character_ref_labels": ["Mara"],
        }
        record["clip_plans"] = [
            {
                "image_prompt": "portrait of Mara",
                "video_prompt": "Mara sings",
                "_director_subjects_on_screen": [{"character_id": "char_0"}],
            },
            {
                "image_prompt": "a stranger walks away",
                "video_prompt": "the stranger leaves",
                "_director_subjects_on_screen": [{
                    "character_id": "char_1",
                    "visual_description": "a stranger",
                }],
            },
        ]
        self.assertTrue(pipeline._save_pipeline_state(pid))
        submitted: list[dict] = []

        def fake_submit(gen_params, **_kwargs):
            submitted.append({
                "image_refs": list(gen_params.get("image_refs") or []),
            })
            filename = f"rerun-{len(submitted)}.jpg"
            _touch(self.temp_dir.name, filename)
            return [filename]

        with patch.object(pipeline, "_submit_and_wait", side_effect=fake_submit):
            pipeline.rerun_clip_image(self.temp_dir.name, pid, 1)
            pipeline.rerun_clip_image(self.temp_dir.name, pid, 0)

        self.assertEqual(submitted[0]["image_refs"], [])
        self.assertEqual(submitted[1]["image_refs"], [face])

    def test_rendered_clip_plan_keeps_cast_and_location(self):
        flags = DirectorFlags()
        flags.use_prompt_compression = False
        flags.use_prompt_validation = False
        director = DirectorOrchestrator(flags=flags)
        shot = ShotPlan(
            shot_id="shot_0",
            index=0,
            duration_sec=4,
            skill_type="short_film",
            scene_goal="Introduce Mara",
            subjects_on_screen=[SubjectRef(
                visual_description="the woman from the reference image",
                character_id="char_0",
                speaker_name="Mara",
            )],
            spatial_setup="center",
            environment="train platform",
            visual_style="cinematic",
            lighting="night",
            mood="quiet",
            action_beats=["she looks up"],
            camera_plan=CameraPlan(framing="medium shot"),
            audio_plan=AudioPlan(mode="ambient_only"),
            ending_beat="she turns",
            image_prompt="the woman from the reference image",
            video_prompt="she turns toward the tracks",
            metadata={"location_id": "platform"},
        )
        rendered = director.render_plan(
            ProductionPlan(skill_type="short_film", shots=[shot]),
            prompt_type="both",
        )
        clips = DirectorOrchestrator.plan_to_clip_plans(rendered)
        self.assertEqual(
            clips[0]["_director_subjects_on_screen"][0]["character_id"],
            "char_0",
        )
        self.assertEqual(clips[0]["_director_environment"], "train platform")
        self.assertEqual(clips[0]["_director_location_id"], "platform")


if __name__ == "__main__":
    unittest.main()
