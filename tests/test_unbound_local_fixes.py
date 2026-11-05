"""Unbound local fixes: remote token guard, clip fallbacks, lyric sync.

These checks lock the behavior ported from the owner's running install.
Each switch is an environment variable and defaults to the install's behavior.
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from services.director.lyrics_context import lyric_visual_policy
from services.director.music_narrative import (
    build_music_narrative_contract,
    music_narrative_row_issue,
)
from services.director.policies import build_character_rules_block
from services.director.schema import CharacterProfile
from services.director_pipeline import _director_stable_seed
from services.director.planners import music_video
from services.director.planners.music_video import (
    MusicVideoPlanner,
    _lah_align_typed_lyrics,
    _lah_extract_typed_lyrics,
    _lah_repair_music_arc_assignments,
)
from services import llm_service


_TYPED_SCENE = "\n".join([
    "A forest performance.",
    "",
    "[Verse]",
    "Alpha bravo charlie delta",
    "Echo foxtrot golf hotel",
    "India juliet kilo lima",
    "Mike november oscar papa",
])
_WHISPER = [
    {"start": 0, "end": 2, "text": "Alpha bravo charlie delta", "speaker": "lead"},
    {"start": 2, "end": 4, "text": "Echo foxtrot golf hotel", "speaker": "lead"},
    {"start": 4, "end": 6, "text": "India juliet kilo lima", "speaker": "lead"},
    {"start": 6, "end": 8, "text": "Mike november oscar papa", "speaker": "lead"},
]


class _Env:
    def __init__(self, **values):
        self.values = values
        self.previous = {}

    def __enter__(self):
        for key, value in self.values.items():
            self.previous[key] = os.environ.get(key)
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return self

    def __exit__(self, *_exc):
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class RemoteLlmRobustnessTests(unittest.TestCase):
    def _finalize(self, payload, provider="remote"):
        with patch.object(llm_service, "_provider", provider), \
                patch.object(llm_service, "_model_id", "test-model"), \
                patch.object(llm_service, "record_payload", side_effect=lambda prepared, **_k: prepared):
            return llm_service._finalize_payload(payload)

    def test_remote_thinking_off_sends_reasoning_effort_none_and_a_nonce(self):
        with _Env(MAESTRO_REMOTE_NONCE=None):
            prepared = self._finalize({
                "messages": [{"role": "user", "content": "Describe the shot."}],
                "enable_thinking": False,
            })
        self.assertEqual(prepared["reasoning_effort"], "none")
        content = prepared["messages"][0]["content"]
        nonce, _, rest = content.partition("\n")
        self.assertRegex(nonce, r"^\[request [0-9a-f]{12}\]$")
        self.assertEqual(rest, "Describe the shot.")

    def test_nonce_prefixes_list_content_and_can_be_disabled(self):
        with _Env(MAESTRO_REMOTE_NONCE="0"):
            prepared = self._finalize({
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": "keep me"},
                ]}],
                "enable_thinking": False,
            })
        self.assertEqual(prepared["messages"][0]["content"], [
            {"type": "text", "text": "keep me"},
        ])
        self.assertEqual(prepared["reasoning_effort"], "none")

    def test_existing_reasoning_effort_and_local_provider_are_left_alone(self):
        with _Env(MAESTRO_REMOTE_NONCE=None):
            prepared = self._finalize({
                "messages": [{"role": "user", "content": "hi"}],
                "enable_thinking": False,
                "reasoning_effort": "low",
            })
        self.assertEqual(prepared["reasoning_effort"], "low")
        self.assertTrue(prepared["messages"][0]["content"].startswith("[request "))

        local = self._finalize({
            "messages": [{"role": "user", "content": "hi"}],
            "enable_thinking": False,
        }, provider="local")
        self.assertNotIn("reasoning_effort", local)
        self.assertEqual(local["messages"][0]["content"], "hi")

    def test_token_guard_stops_at_max_tokens_plus_32(self):
        lines = []
        for _ in range(50):
            lines.append("data: " + json.dumps({
                "choices": [{"delta": {"content": "x"}, "finish_reason": None}],
            }))
        lines.append("data: [DONE]")

        class _Resp:
            encoding = None

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def raise_for_status(self):
                return None

            def iter_lines(self, decode_unicode=True):
                return iter(lines)

        captured = {}

        def _post(url, json=None, headers=None, timeout=None, stream=None):
            captured.update(url=url, json=json, headers=headers, timeout=timeout, stream=stream)
            return _Resp()

        with patch.object(llm_service, "_server_url", return_value="http://llm.example"), \
                patch.object(llm_service, "_api_headers", return_value={"Authorization": "Bearer t"}), \
                patch.object(llm_service.requests, "post", side_effect=_post):
            resp = llm_service._lah_capped_remote_completion({"messages": [], "max_tokens": 10}, 10)

        self.assertTrue(captured["stream"])
        self.assertTrue(captured["json"]["stream"])
        self.assertEqual(captured["json"]["stream_options"], {"include_usage": True})
        self.assertEqual(captured["timeout"], (10, 600))
        data = resp.json()
        self.assertEqual(data["choices"][0]["finish_reason"], "length")
        self.assertEqual(data["choices"][0]["message"]["content"], "x" * 42)
        self.assertEqual(data["usage"]["completion_tokens"], 42)

    def test_token_guard_keeps_a_finished_short_reply(self):
        line = "data: " + json.dumps({
            "choices": [{
                "delta": {"content": "done", "reasoning_content": ""},
                "finish_reason": "stop",
            }],
            "usage": {"completion_tokens": 1},
        })

        class _Resp:
            encoding = None

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def raise_for_status(self):
                return None

            def iter_lines(self, decode_unicode=True):
                return iter([line, "data: [DONE]"])

        with patch.object(llm_service, "_server_url", return_value="http://llm.example"), \
                patch.object(llm_service, "_api_headers", return_value={}), \
                patch.object(llm_service.requests, "post", return_value=_Resp()):
            data = llm_service._lah_capped_remote_completion({"messages": []}, 100).json()
        self.assertEqual(data["choices"][0]["finish_reason"], "stop")
        self.assertEqual(data["choices"][0]["message"]["content"], "done")
        self.assertEqual(data["usage"]["completion_tokens"], 1)


class PlannerFallbackTests(unittest.TestCase):
    def _issue(self, row, index=0, **env):
        planner = MusicVideoPlanner(llm_generate=lambda **_kw: "[]")
        with _Env(**env):
            issue = planner._music_video_row_issue(
                index, row, [],
                scene_description="A rain-soaked rooftop concert.",
                include_image_fields=True,
                ignore_physical_state_ledger=True,
            )
        return issue

    def test_incomplete_clip_row_is_filled_and_image_source_defaults(self):
        row = {"video_prompt": "The singer steps into a blue hallway and looks back over one shoulder."}
        issue = self._issue(row, index=0)
        self.assertTrue(row["scene_goal"])
        self.assertEqual(row["scene_type"], "performance")
        self.assertEqual(row["image_source"], "original")
        self.assertTrue(row["action_beats"])
        self.assertEqual(row["subjects_on_screen"], [])
        self.assertEqual(row["camera_plan"]["framing"], "medium shot")
        self.assertEqual(row["window_prompts"], [])
        self.assertEqual(row["visual_changes"], [])
        self.assertNotIn("missing a usable", issue or "")

        later = {"video_prompt": "The drummer turns toward the window as the lights dim to amber."}
        self._issue(later, index=1)
        self.assertEqual(later["image_source"], "previous")

    def test_strict_clip_fields_keeps_missing_text_but_still_defaults_image_source(self):
        row = {"video_prompt": "The singer steps into a blue hallway and looks back over one shoulder."}
        issue = self._issue(row, MAESTRO_STRICT_CLIP_FIELDS="1")
        self.assertIn("missing a usable scene_goal", issue)
        self.assertNotIn("scene_goal", row)
        self.assertEqual(row["image_source"], "original")

    def test_physical_ledger_is_skipped_unless_the_env_switch_is_set_at_import(self):
        self.assertTrue(music_video._LAH_SKIP_PHYSICAL_LEDGER)
        import importlib
        with _Env(MAESTRO_PHYSICAL_LEDGER="1"):
            importlib.reload(music_video)
            self.assertFalse(music_video._LAH_SKIP_PHYSICAL_LEDGER)
        with _Env(MAESTRO_PHYSICAL_LEDGER=None):
            importlib.reload(music_video)
        self.assertTrue(music_video._LAH_SKIP_PHYSICAL_LEDGER)

    def test_outline_token_budget_is_larger(self):
        clips = [{"start": i * 10, "end": (i + 1) * 10} for i in range(4)]
        outline = [dict(
            clip_index=i,
            visual_beat="The performer keeps moving through the hall.",
            purpose="Develop the performance",
            environment="the hall",
            camera="fixed view",
            source_event_ids=[],
            intentional_reprise=False,
            reprise_reason="",
        ) for i in range(4)]
        planner = MusicVideoPlanner(llm_generate=lambda **_kw: "[]")
        planner._configure_planning_runtime({}, kind="music_video", fingerprint_payload={"budget": True})
        planner._music_narrative_contract = {"events": [], "source": "A stage performance."}
        planner._use_lyrics_context = False
        with patch.object(planner, "_call_llm_json", return_value=outline) as call:
            planner._plan_music_arc(clips, "A stage performance.", lyrics=[])
        self.assertEqual(call.call_args.kwargs["max_tokens"], 4096)


_NORDIC_WALK = (
    "A woman walks barefoot through a misty, mystical, barren Nordic landscape. "
    "There is snow on the Tundra, but she walks barefoot. "
    "She keeps walking and singing."
)
_WALK_EVENTS = [
    {
        "event_id": "M1",
        "text": "walks barefoot through a misty, mystical, barren Nordic landscape",
        "kind": "action",
        "actor_aliases": ["woman"],
    },
    {
        "event_id": "M2",
        "text": "walks barefoot",
        "kind": "action",
        "actor_aliases": ["tundra"],
    },
    {"event_id": "M3", "text": "walking", "kind": "action"},
]


class NarrativeWalkOrderTests(unittest.TestCase):
    def test_repeated_barefoot_walk_collapses_to_one_milestone(self):
        with _Env(MAESTRO_STRICT_NARRATIVE=None):
            events = build_music_narrative_contract(_NORDIC_WALK)["events"]
        self.assertEqual([event["text"] for event in events], [
            "walks barefoot through a misty, mystical, barren Nordic landscape",
        ])
        self.assertEqual(events[0]["actor_aliases"], ["woman"])
        self.assertEqual(events[0]["event_id"], "M1")

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(_NORDIC_WALK)["events"]
        self.assertEqual([event["text"] for event in strict], [
            "walks barefoot through a misty, mystical, barren Nordic landscape",
            "walks barefoot",
            "walking",
        ])
        self.assertEqual(strict[1]["actor_aliases"], ["tundra"])
        self.assertNotIn("actor_aliases", strict[2])

    def test_scenery_actor_and_actorless_scrap_are_not_milestones(self):
        with _Env(MAESTRO_STRICT_NARRATIVE=None):
            self.assertEqual(
                build_music_narrative_contract("She keeps walking and singing.")["events"],
                [],
            )
            self.assertEqual(
                build_music_narrative_contract(
                    "There is snow on the Tundra, but she walks barefoot."
                )["events"],
                [],
            )
            kept = build_music_narrative_contract("The woman walks barefoot.")["events"]
        self.assertEqual(kept[0]["text"], "walks barefoot")
        self.assertEqual(kept[0]["actor_aliases"], ["woman"])

    def test_a_later_walk_to_a_different_place_stays(self):
        source = (
            "A woman walks barefoot through a misty, mystical, barren Nordic landscape. "
            "The woman walks across the frozen bridge."
        )
        with _Env(MAESTRO_STRICT_NARRATIVE=None):
            events = build_music_narrative_contract(source)["events"]
        self.assertEqual([event["text"] for event in events], [
            "walks barefoot through a misty, mystical, barren Nordic landscape",
            "walks across the frozen bridge",
        ])
        self.assertTrue(all(event["actor_aliases"] == ["woman"] for event in events))

    def test_walking_away_on_clip_1_does_not_fail_a_later_walk(self):
        allocation = [
            {"event_id": "M1", "clip_index": 2},
            {"event_id": "M2", "clip_index": 8},
            {"event_id": "M3", "clip_index": 14},
        ]
        row = {
            "source_event_ids": [],
            "video_prompt": "The woman stands in the snow and sings to camera.",
            "ending_beat": "She turns, walking away into the mist.",
        }
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_STORY_ORDER=None):
            issue = music_narrative_row_issue(
                row, contract={"events": _WALK_EVENTS}, allocation=allocation, index=0,
            )
        self.assertIsNone(issue)

        with _Env(MAESTRO_STRICT_NARRATIVE="1", MAESTRO_NARRATIVE_STORY_ORDER=None):
            strict = music_narrative_row_issue(
                row, contract={"events": _WALK_EVENTS}, allocation=allocation, index=0,
            )
        self.assertIn("future music narrative event M3", strict or "")
        self.assertIn("clip 15", strict or "")

        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_STORY_ORDER=None):
            built = build_music_narrative_contract(_NORDIC_WALK)
            early_walk = {
                "source_event_ids": [],
                "video_prompt": "The woman is walking away through the snow, singing to camera.",
                "ending_beat": "She keeps walking away.",
            }
            self.assertIsNone(music_narrative_row_issue(
                early_walk,
                contract=built,
                allocation=[{"event_id": "M1", "clip_index": 14}],
                index=0,
            ))

    def test_assigned_walk_is_still_required_on_its_own_clip(self):
        with _Env(MAESTRO_STRICT_NARRATIVE=None):
            contract = build_music_narrative_contract(
                "A singer walks along the shoreline."
            )
        issue = music_narrative_row_issue(
            {
                "source_event_ids": ["M1"],
                "video_prompt": "The singer stands still and sings to camera.",
                "ending_beat": "walking away",
            },
            contract=contract,
            allocation=[{"event_id": "M1", "clip_index": 0}],
            index=0,
        )
        self.assertIn("source verb family", issue or "")

    def test_story_order_switch_skips_the_future_hard_fail_only(self):
        contract = build_music_narrative_contract("The kitten climbs on the dragon.")
        early = {
            "source_event_ids": [],
            "video_prompt": "The kitten climbs on the dragon as an early independent cut.",
        }
        mounted = {
            "source_event_ids": [],
            "video_prompt": "Independent cut: the kitten is perched on the dragon, singing to camera.",
        }
        allocation = [{"event_id": "M1", "clip_index": 14}]
        with _Env(MAESTRO_NARRATIVE_STORY_ORDER=None, MAESTRO_STRICT_NARRATIVE=None):
            issue = music_narrative_row_issue(
                early, contract=contract, allocation=allocation, index=0,
            )
        self.assertIn("future music narrative event M1", issue or "")

        with _Env(MAESTRO_NARRATIVE_STORY_ORDER="0", MAESTRO_STRICT_NARRATIVE="1"):
            self.assertIsNone(music_narrative_row_issue(
                early, contract=contract, allocation=allocation, index=0,
            ))
            boarding = music_narrative_row_issue(
                mounted, contract=contract, allocation=allocation, index=0,
            )
        self.assertIn("pending boarding", boarding or "")


_ENHANCER_BRIEF = """
SHOT SEQUENCE — follow the song's temporal order.

The woman walks barefoot through the snow toward the dark pines.

Begin walking into the mist.

Keep opening quiet and spacious.

Energy drops as the chorus fades.

Descending into the moonlit pool.

An apparition walks across the water.

Wide shot of the barren shore.

SHOT LIST:
Close-up shot of her face.

Follow the singer with a slow tracking shot.

Use a low angle as she walks.

The warrior draws a sword and attacks the shadow.

The sailor climbs onto the boat, then the dragon flies over the ridge.
"""


def _outline_beats(count):
    rows = []
    for index in range(count):
        rows.append({
            "clip_index": index,
            "visual_beat": f"The cast continues a distinct visible action in chapter {index + 1}.",
            "purpose": "Advance this chapter of the song",
            "environment": f"a different stretch of shore {index + 1}",
            "camera": "slow lateral track",
            "intentional_reprise": False,
            "reprise_reason": "",
        })
    return rows


class EnhancerBriefTests(unittest.TestCase):
    def test_instruction_headings_do_not_become_milestones(self):
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            events = build_music_narrative_contract(_ENHANCER_BRIEF)["events"]
        texts = [event["text"] for event in events]
        self.assertIn("walks barefoot through the snow toward the dark pines", texts)
        self.assertIn("walks across the water", texts)
        self.assertIn("draws a sword", texts)
        self.assertIn("attacks the shadow", texts)
        self.assertIn("climbs onto the boat", texts)
        self.assertIn("flies over the ridge", texts)
        self.assertEqual(events[texts.index("attacks the shadow")]["kind"], "attack")
        self.assertIn("warrior", events[texts.index("attacks the shadow")]["actor_aliases"])
        self.assertEqual(events[texts.index("climbs onto the boat")]["kind"], "boarding")
        self.assertIn("sailor", events[texts.index("climbs onto the boat")]["actor_aliases"])
        self.assertEqual(events[texts.index("flies over the ridge")]["kind"], "flight")
        self.assertIn("dragon", events[texts.index("flies over the ridge")]["actor_aliases"])
        blob = " ".join(texts).casefold()
        self.assertNotIn("shot sequence", blob)
        self.assertNotIn("walking into the mist", blob)
        self.assertNotIn("opening quiet", blob)
        self.assertNotIn("drops", blob)
        self.assertNotIn("descending", blob)
        self.assertNotIn("close-up", blob)
        for event in events:
            aliases = " ".join(event.get("actor_aliases") or [])
            self.assertNotIn("begin", aliases)
            self.assertNotIn("keep", aliases)
            self.assertNotIn("use", aliases)
            self.assertNotIn("tundra", aliases)

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(_ENHANCER_BRIEF)["events"]
        strict_texts = [event["text"] for event in strict]
        self.assertTrue(any(event["kind"] == "attack" and "SHOT SEQUENCE" in event["text"] for event in strict))
        self.assertIn("walking into the mist", strict_texts)
        self.assertEqual(strict[strict_texts.index("walking into the mist")]["actor_aliases"], ["begin"])
        self.assertIn("opening quiet and spacious", strict_texts)
        self.assertEqual(strict[strict_texts.index("opening quiet and spacious")]["actor_aliases"], ["keep"])

    def test_scenic_close_details_are_not_a_required_close_action(self):
        """Martin's still-life beat must not become a performed milestone.

        Pre-v4 this sentence planned a shot. After v4 it was source event M2:
        ``close details:`` was the verb family ``close``, and the cracked
        glass, phones, barricades, and raven were treated as the action a
        clip had to perform. ``before the vocals enter`` was a second false
        milestone whose actor was the imperative ``Establish``.
        """

        scenic = (
            "Reveal the scale of the devastation gradually, then cut on the "
            "first strong musical accents to close details: cracked glass, "
            "abandoned phones, rusted barricades, and a black raven watching "
            "from a rusty steel beam. Establish a restrained, ominous pace "
            "before the vocals enter."
        )
        source = (
            "The woman walks through the ruined street singing.\n"
            + scenic + "\n"
            "The woman closes the steel gate.\n"
            "The sailor opens a door.\n"
            "The dancers enter a dance battle.\n"
            "Close shot of cracked glass and a raven.\n"
            "Tight shot of a black raven.\n"
            "Detail shot of abandoned phones.\n"
            "Macro shot of cracked glass.\n"
            "Open details: cracked glass and a raven on a beam.\n"
            "The woman walks past close details of cracked glass."
        )
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            events = build_music_narrative_contract(source)["events"]
        texts = [event["text"] for event in events]
        blob = " ".join(texts).casefold()
        self.assertFalse(any("close details:" in text.casefold() for text in texts))
        self.assertFalse(any(text.casefold().startswith("close ") for text in texts))
        self.assertNotIn("open details", blob)
        self.assertNotIn("black raven", blob)
        self.assertNotIn("abandoned phones", blob)
        self.assertNotIn("vocals enter", blob)
        self.assertFalse(any(event["kind"] == "attack" for event in events))
        self.assertFalse(any(
            "establish" in " ".join(event.get("actor_aliases") or [])
            for event in events
        ))
        self.assertIn("walks through the ruined street singing", texts)
        self.assertIn("walks past close details of cracked glass", texts)
        self.assertIn("closes the steel gate", texts)
        self.assertIn("opens a door", texts)
        self.assertIn("enter a dance battle", texts)
        self.assertEqual(
            events[texts.index("closes the steel gate")]["actor_aliases"],
            ["woman"],
        )
        self.assertEqual(
            events[texts.index("opens a door")]["actor_aliases"],
            ["sailor"],
        )

        singing = {
            "source_event_ids": [],
            "video_prompt": (
                "The woman sings over cracked glass, abandoned phones, rusted "
                "barricades, and a black raven watching from a rusty steel beam."
            ),
            "ending_beat": "She holds the note.",
        }
        allocation = [
            {"event_id": event["event_id"], "clip_index": index + 1}
            for index, event in enumerate(events)
        ]
        issue = music_narrative_row_issue(
            singing,
            contract={"events": events},
            allocation=allocation,
            index=0,
        )
        self.assertIsNone(issue)
        self.assertNotIn("source verb family", issue or "")

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(scenic)["events"]
        self.assertTrue(any(
            "close details" in event["text"].casefold() for event in strict
        ))
        strict_issue = music_narrative_row_issue(
            {
                "source_event_ids": ["M1"],
                "video_prompt": "The woman sings beside cracked glass and a raven.",
            },
            contract={"events": strict},
            allocation=[{"event_id": "M1", "clip_index": 1}],
            index=1,
        )
        self.assertIn("source verb family", strict_issue or "")
        self.assertIn("close details", (strict_issue or "").casefold())

    def test_llm_earth_move_shoots_is_not_a_required_actor(self):
        """Plant-shoot Engrish from a generated shot must not become M9's actor.

        The director wrote this into a clip prompt, not the user's brief:
        ``earth move shoots emerge in the cracks``. ``shoots`` is growth,
        and ``earth move`` is not a person who has to appear before a later
        milestone.
        """

        shot = (
            "[Shot 2] At 00:05.200, the camera shifts to a tight macro shot "
            "of cracked concrete ruins where earth move shoots emerge in the "
            "cracks, small vibrant green leaves pushing upward through the grit."
        )
        determined = (
            "where the earth move shoots emerge in the cracks, small vibrant "
            "green leaves pushing upward through the grit."
        )
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            for text in (shot, determined):
                events = build_music_narrative_contract(text)["events"]
                blob = " ".join(
                    f"{event.get('text', '')} {' '.join(event.get('actor_aliases') or [])}"
                    for event in events
                ).casefold()
                self.assertNotIn("earth move", blob)
                self.assertNotIn("shoots emerge", blob)
                self.assertFalse(any(event["kind"] == "attack" for event in events))

            mixed = build_music_narrative_contract(
                "The woman walks through the ruins.\n" + determined
            )["events"]
        self.assertEqual([event["text"] for event in mixed], [
            "walks through the ruins",
        ])
        self.assertEqual(mixed[0]["actor_aliases"], ["woman"])

        person_after = build_music_narrative_contract(
            "Can you feel the earth move under your feet before the woman runs."
        )["events"]
        self.assertEqual(person_after[0]["actor_aliases"], ["woman"])
        self.assertEqual(person_after[0]["text"], "runs")
        self.assertIsNone(music_narrative_row_issue(
            {
                "source_event_ids": ["M1"],
                "video_prompt": "The woman runs across the cracked concrete.",
            },
            contract={"events": person_after},
            allocation=[{"event_id": "M1", "clip_index": 19}],
            index=19,
        ))

        real_shot = build_music_narrative_contract(
            "The soldier shoots a gun at the target."
        )["events"]
        self.assertEqual(real_shot[0]["kind"], "attack")
        self.assertEqual(real_shot[0]["actor_aliases"], ["soldier"])
        boat = build_music_narrative_contract("The ship sails across the bay.")["events"]
        self.assertEqual(boat[0]["actor_aliases"], ["ship"])

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(determined)["events"]
        self.assertTrue(any(
            "earth move" in " ".join(event.get("actor_aliases") or [])
            for event in strict
        ))

    def test_visual_approach_combine_is_not_a_cast_member(self):
        """Sentence-initial Combine is a style instruction, not actor M1.

        Confirmed brief text under VISUAL APPROACH AND CONTINUITY. The
        capitalized instruction was the actor of a later verb, so clip 1
        had to show 'combine'.
        """

        brief = (
            "VISUAL APPROACH AND CONTINUITY\n"
            "Combine grounded industrial-war imagery with cosmic Norse "
            "mythology: the world burns and steel groans.\n"
            "The woman closes the steel gate.\n"
            "The soldier shoots a gun at the target."
        )
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            events = build_music_narrative_contract(brief)["events"]
        blob = " ".join(
            f"{' '.join(event.get('actor_aliases') or [])} {event.get('text', '')}"
            for event in events
        ).casefold()
        self.assertNotIn("combine", blob)
        self.assertNotIn("burns", blob)
        texts = [event["text"] for event in events]
        self.assertIn("closes the steel gate", texts)
        self.assertEqual(
            events[texts.index("closes the steel gate")]["actor_aliases"],
            ["woman"],
        )
        self.assertIn("shoots a gun at the target", texts)
        self.assertEqual(
            events[texts.index("shoots a gun at the target")]["actor_aliases"],
            ["soldier"],
        )
        self.assertEqual(
            events[texts.index("shoots a gun at the target")]["kind"],
            "attack",
        )

        directed = build_music_narrative_contract(
            "Show the sailor boarding the boat."
        )["events"]
        self.assertEqual(directed[0]["kind"], "boarding")
        self.assertIn("sailor", directed[0]["actor_aliases"])
        self.assertNotIn("show", " ".join(directed[0]["actor_aliases"]))

        # No resolved cast: do not hard-stop even if the verb is missing.
        self.assertIsNone(music_narrative_row_issue(
            {
                "source_event_ids": ["M1"],
                "video_prompt": "The woman sings over the ruins.",
            },
            contract={"events": [{
                "event_id": "M1",
                "text": "burns",
                "kind": "attack",
            }]},
            allocation=[{"event_id": "M1", "clip_index": 0}],
            index=0,
        ))
        gate = events[texts.index("closes the steel gate")]
        missing_person = music_narrative_row_issue(
            {
                "source_event_ids": [gate["event_id"]],
                "video_prompt": "The woman sings over the ruins.",
            },
            contract={"events": events},
            allocation=[{"event_id": gate["event_id"], "clip_index": 0}],
            index=0,
        )
        self.assertIn("closes the steel gate", missing_person or "")
        self.assertNotIn("combine", (missing_person or "").casefold())
        shown = music_narrative_row_issue(
            {
                "source_event_ids": [gate["event_id"]],
                "video_prompt": "A stranger closes the steel gate.",
            },
            contract={"events": events},
            allocation=[{"event_id": gate["event_id"], "clip_index": 0}],
            index=0,
        )
        self.assertIn("woman", shown or "")

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(
                "Combine grounded industrial-war imagery with cosmic Norse "
                "mythology: the world burns."
            )["events"]
        self.assertTrue(any(
            "combine" in " ".join(event.get("actor_aliases") or [])
            for event in strict
        ))

    def test_function_words_are_not_cast(self):
        """Prepositions and conjunctions must not be required actors.

        ``For the closing image the woman walks`` was M5 with actor ``for``.
        """

        cases = {
            "For the closing image the woman walks through the ash.": ("woman", "walks"),
            "Despite the roar, the soldier shoots a gun at the target.": ("soldier", "shoots"),
            "Until the woman closes the steel gate.": ("woman", "closes"),
        }
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            for source, (actor, verb) in cases.items():
                events = build_music_narrative_contract(source)["events"]
                self.assertTrue(events, source)
                blob = " ".join(
                    " ".join(event.get("actor_aliases") or []) for event in events
                )
                for scrap in ("for", "with", "and", "the", "a"):
                    self.assertNotIn(scrap, blob.split(), source)
                self.assertIn(actor, events[0]["actor_aliases"])
                self.assertIn(verb, events[0]["text"])

            self.assertEqual(
                build_music_narrative_contract("For a long beat, steel burns.")["events"],
                [],
            )

        with _Env(MAESTRO_STRICT_NARRATIVE="1"):
            strict = build_music_narrative_contract(
                "For a long beat, steel burns."
            )["events"]
        self.assertTrue(any(
            "for" in (event.get("actor_aliases") or []) for event in strict
        ))

    def test_event_cap_drops_weaker_extras_but_not_real_acted_milestones(self):
        walks = " ".join(
            f"Walking through the ancient stone circle number {index} at dawn."
            for index in range(12)
        )
        source = walks + " The sailor climbs onto the boat."
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS=None):
            capped = build_music_narrative_contract(source)["events"]
        self.assertEqual(len(capped), 10)
        self.assertEqual(capped[-1]["text"], "climbs onto the boat")
        self.assertIn("sailor", capped[-1]["actor_aliases"])
        self.assertNotIn("number 11", " ".join(event["text"] for event in capped))

        parcels = " ".join(
            f"The courier opens numbered parcel {index}." for index in range(17)
        )
        with _Env(MAESTRO_STRICT_NARRATIVE=None, MAESTRO_NARRATIVE_MAX_EVENTS="10"):
            concrete = build_music_narrative_contract(parcels)["events"]
        self.assertEqual(len(concrete), 17)

        with _Env(MAESTRO_NARRATIVE_MAX_EVENTS="0", MAESTRO_STRICT_NARRATIVE=None):
            uncapped = build_music_narrative_contract(source)["events"]
        self.assertEqual(len(uncapped), 13)

    def test_arc_autorepair_makes_a_backwards_assignment_usable(self):
        repaired = _lah_repair_music_arc_assignments(
            [("M2", 0), ("M2", 3), ("M9", 1), ("M1", 0), ("M3", 1), ("M4", 0)],
            ["M1", "M2", "M3", "M4"],
            4,
        )
        self.assertEqual(repaired, {"M1": 0, "M2": 0, "M3": 1, "M4": 1})
        missing = _lah_repair_music_arc_assignments(
            {"M1": 0, "M3": 3, "M9": 2},
            ["M1", "M2", "M3", "M4"],
            4,
        )
        self.assertEqual(missing, {"M1": 0, "M2": 0, "M3": 3, "M4": 3})
        self.assertEqual(
            _lah_repair_music_arc_assignments({"M1": 99, "M2": -4}, ["M1", "M2"], 4),
            {"M1": 3, "M2": 3},
        )

        contract = {
            "source": "A woman, a warrior, and a sailor.",
            "events": [
                {"event_id": "M1", "text": "walks through the snow", "kind": "action", "actor_aliases": ["woman"]},
                {"event_id": "M2", "text": "draws a sword", "kind": "action", "actor_aliases": ["warrior"]},
                {"event_id": "M3", "text": "attacks the shadow", "kind": "attack", "actor_aliases": ["warrior"]},
                {"event_id": "M4", "text": "climbs onto the boat", "kind": "boarding", "actor_aliases": ["sailor"]},
            ],
        }
        clips = [{"start": index * 8, "end": (index + 1) * 8, "label": "verse"} for index in range(4)]
        beats = _outline_beats(4)
        backwards = {
            "beats": beats,
            "source_event_clips": {"M1": 0, "M2": 0, "M3": 1, "M4": 0, "M9": 3},
        }
        ordered_keys = {
            "beats": beats,
            "source_event_clips": {"M1": 0, "M2": 0, "M3": 1, "M4": 0},
        }

        def planner_for(tag):
            planner = MusicVideoPlanner(llm_generate=lambda **_kw: "[]")
            planner._configure_planning_runtime(
                {}, kind="music_video", fingerprint_payload={"arc": tag},
            )
            planner._music_narrative_contract = contract
            planner._use_lyrics_context = False
            return planner

        planner = planner_for("repair")
        with _Env(MAESTRO_MUSIC_ARC_AUTOREPAIR=None, MAESTRO_STRICT_NARRATIVE=None), \
                patch.object(planner, "_call_llm_json", return_value=backwards):
            result = planner._plan_music_arc(clips, contract["source"])
        self.assertEqual(
            [row["source_event_ids"] for row in result],
            [["M1", "M2"], ["M3", "M4"], [], []],
        )

        planner = planner_for("strict-off")
        with _Env(MAESTRO_MUSIC_ARC_AUTOREPAIR="0"), \
                patch.object(planner, "_call_llm_json", return_value=ordered_keys):
            with self.assertRaisesRegex(RuntimeError, "exactly once and in source order"):
                planner._plan_music_arc(clips, contract["source"])

        planner = planner_for("strict")
        with _Env(MAESTRO_STRICT_NARRATIVE="1", MAESTRO_MUSIC_ARC_AUTOREPAIR=None), \
                patch.object(planner, "_call_llm_json", return_value=ordered_keys):
            with self.assertRaisesRegex(RuntimeError, "exactly once and in source order"):
                planner._plan_music_arc(clips, contract["source"])


class LyricSyncTests(unittest.TestCase):
    def test_policy_is_sync_oriented_until_disabled(self):
        with _Env(MAESTRO_LYRIC_SYNC=None):
            sync = lyric_visual_policy(True)
        self.assertIn("each clip's own time window", sync)
        self.assertNotIn("optional thematic inspiration", sync)
        with _Env(MAESTRO_LYRIC_SYNC="0"):
            classic = lyric_visual_policy(True)
        self.assertIn("optional thematic inspiration", classic)
        self.assertIn("DISABLED", lyric_visual_policy(False))

    def test_typed_lyrics_replace_whisper_wording_and_keep_timing(self):
        with _Env(MAESTRO_TYPED_LYRICS=None):
            aligned = _lah_align_typed_lyrics(_TYPED_SCENE, _WHISPER)
        self.assertEqual([row["text"] for row in aligned], [
            "Alpha bravo charlie delta",
            "Echo foxtrot golf hotel",
            "India juliet kilo lima",
            "Mike november oscar papa",
        ])
        self.assertEqual(aligned[0]["start"], 0.0)
        self.assertEqual(aligned[0]["end"], 2.0)
        self.assertEqual(aligned[-1]["start"], 6.0)
        self.assertEqual(aligned[-1]["speaker"], "lead")

        with _Env(MAESTRO_TYPED_LYRICS="0"):
            self.assertIs(_lah_align_typed_lyrics(_TYPED_SCENE, _WHISPER), _WHISPER)

    def test_typed_lyrics_accept_a_heading_or_a_later_section_tag(self):
        lines = [
            "Alpha bravo charlie delta",
            "Echo foxtrot golf hotel",
            "India juliet kilo lima",
            "Mike november oscar papa",
        ]
        self.assertEqual(
            _lah_extract_typed_lyrics("A harsh metal song.\n\nLyrics\n" + "\n".join(lines)),
            lines,
        )
        self.assertEqual(
            _lah_extract_typed_lyrics("# Song lyrics\n" + "\n".join(lines)),
            lines,
        )
        self.assertEqual(
            _lah_extract_typed_lyrics(
                "Open on the stage.\n\n[Chorus]\n" + "\n".join(lines)
            ),
            lines,
        )

    def test_lyrics_box_wins_over_the_brief_and_a_bad_transcript(self):
        sheet = "\n".join([
            "Real line one stays",
            "Real line two stays",
            "Real line three stays",
            "Real line four stays",
        ])
        with _Env(MAESTRO_TYPED_LYRICS=None):
            aligned = _lah_align_typed_lyrics(_TYPED_SCENE, _WHISPER, sheet)
        self.assertEqual([row["text"] for row in aligned], sheet.splitlines())
        self.assertEqual(aligned[0]["start"], 0.0)
        self.assertGreater(aligned[-1]["end"], aligned[0]["start"])
        one = _lah_align_typed_lyrics(
            "A stage, with no lyric sheet in the description.",
            _WHISPER,
            "Only this real line",
        )
        self.assertEqual([row["text"] for row in one], ["Only this real line"])

        with _Env(MAESTRO_TYPED_LYRICS="0"):
            self.assertIs(_lah_align_typed_lyrics(_TYPED_SCENE, _WHISPER, sheet), _WHISPER)

        with _Env(MAESTRO_TYPED_LYRICS=None):
            from_brief = _lah_align_typed_lyrics(_TYPED_SCENE, _WHISPER, "  \n")
        self.assertEqual(from_brief[0]["text"], "Alpha bravo charlie delta")

    def test_short_or_unmatched_typed_lyrics_leave_whisper_alone(self):
        self.assertEqual(_lah_extract_typed_lyrics("[Verse]\nonly three\nshort\nlines"), [])
        scene = "[Verse]\n" + "\n".join(f"completely different line {i}" for i in range(6))
        with _Env(MAESTRO_TYPED_LYRICS=None):
            self.assertIs(_lah_align_typed_lyrics(scene, _WHISPER), _WHISPER)

    def _outline_prompt(self, *, lyric_sync, use_lyrics):
        clips = [{"start": i * 10, "end": (i + 1) * 10} for i in range(4)]
        lyrics = [{"start": 0, "end": 8, "text": "Purple submarines carry cinnamon clocks", "speaker": "singer"}]
        outline = [dict(
            clip_index=i,
            visual_beat=f"Beat {i} stays specific to this window.",
            purpose="Develop the performance",
            environment="the hall",
            camera="fixed view",
            source_event_ids=[],
            intentional_reprise=False,
            reprise_reason="",
        ) for i in range(4)]
        planner = MusicVideoPlanner(llm_generate=lambda **_kw: "[]")
        planner._configure_planning_runtime({}, kind="music_video", fingerprint_payload={"sync": lyric_sync, "lyrics": use_lyrics})
        planner._music_narrative_contract = {"events": [], "source": "A stage performance."}
        planner._use_lyrics_context = use_lyrics
        with _Env(MAESTRO_LYRIC_SYNC=lyric_sync), \
                patch.object(planner, "_call_llm_json", return_value=outline) as call:
            planner._plan_music_arc(clips, "A stage performance.", lyrics=lyrics)
        return call.call_args.kwargs["user_prompt"]

    def test_outline_timeline_carries_sung_lyrics_for_each_window(self):
        prompt = self._outline_prompt(lyric_sync=None, use_lyrics=True)
        self.assertIn("LYRIC SYNC:", prompt)
        self.assertIn("each clip's own time window", prompt)
        self.assertIn('"sung_lyrics": "Purple submarines carry cinnamon clocks"', prompt)
        self.assertEqual(prompt.count("(instrumental / no vocals)"), 3)

        off = self._outline_prompt(lyric_sync="0", use_lyrics=True)
        self.assertNotIn("LYRIC SYNC:", off)
        self.assertNotIn("sung_lyrics", off)
        self.assertIn("optional thematic inspiration", off)
        self.assertIn("Purple submarines carry cinnamon clocks", off)

        disabled = self._outline_prompt(lyric_sync=None, use_lyrics=False)
        self.assertNotIn("sung_lyrics", disabled)
        self.assertNotIn("Purple submarines", disabled)


class OpenCodeInstallTests(unittest.TestCase):
    def test_no_reference_rules_require_a_verbatim_wardrobe(self):
        rules = build_character_rules_block(False)
        self.assertIn("CHARACTER RULES (NO REFERENCE IMAGE)", rules)
        self.assertIn("ONE canonical head-to-toe wardrobe", rules)
        self.assertNotIn("REFERENCE-PHOTO descriptions", rules)

        named = build_character_rules_block(False, preserve_names=True)
        self.assertIn("H3 CHARACTER RULES", named)
        self.assertNotIn("NO REFERENCE IMAGE", named)

        referenced = build_character_rules_block(True)
        self.assertNotIn("NO REFERENCE IMAGE", referenced)

    def test_character_notes_are_canonical_without_a_reference(self):
        character = CharacterProfile(
            id="lead",
            physical_description="tall singer",
            wardrobe="black wool coat and scuffed boots",
        )
        plain = build_character_rules_block(False, [character])
        self.assertIn("CANONICAL identity and wardrobe", plain)
        self.assertIn("black wool coat and scuffed boots", plain)
        self.assertNotIn("REFERENCE-PHOTO descriptions", plain)

        with _Env(MAESTRO_CANONICAL_WARDROBE="0"):
            referenced = build_character_rules_block(True, [character])
        self.assertIn("REFERENCE-PHOTO descriptions", referenced)
        self.assertNotIn("CANONICAL identity and wardrobe", referenced)

    def test_reference_path_repeats_a_canonical_look_until_disabled(self):
        with _Env(MAESTRO_CANONICAL_WARDROBE=None):
            rules = build_character_rules_block(True)
        self.assertIn("CHARACTER RULES (REFERENCE IMAGE)", rules)
        self.assertIn("distinctive features such as implants", rules)
        self.assertIn("from the reference image", rules)
        self.assertIn("video_prompt must repeat the canonical wording", rules)
        self.assertNotIn("NEVER NAME GARMENTS", rules)
        self.assertNotIn("man in black t-shirt", rules)

        character = CharacterProfile(
            id="lead",
            physical_description="silver hair and a visible cranial implant",
            wardrobe="black wool coat and scuffed boots",
        )
        with _Env(MAESTRO_CANONICAL_WARDROBE=None):
            described = build_character_rules_block(True, [character])
        self.assertIn("CANONICAL identity and wardrobe", described)
        self.assertIn("visible cranial implant", described)
        self.assertNotIn("REFERENCE-PHOTO descriptions", described)

        named = build_character_rules_block(True, preserve_names=True)
        self.assertIn("H3 CHARACTER RULES", named)
        self.assertNotIn("REFERENCE IMAGE)", named)

        with _Env(MAESTRO_CANONICAL_WARDROBE="0"):
            upstream = build_character_rules_block(True)
        self.assertIn("NEVER NAME GARMENTS", upstream)
        self.assertIn("man in black t-shirt", upstream)
        self.assertNotIn("CHARACTER RULES (REFERENCE IMAGE)", upstream)
        self.assertNotIn("canonical head-to-toe", upstream)

    def test_stable_seed_is_deterministic_until_disabled(self):
        import hashlib

        def expected(pid):
            digest = hashlib.sha1(str(pid).encode("utf-8")).digest()
            return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF

        with _Env(MAESTRO_STABLE_SEED=None):
            self.assertEqual(_director_stable_seed("pipe-a"), expected("pipe-a"))
            self.assertEqual(_director_stable_seed("pipe-a"), _director_stable_seed("pipe-a"))
            self.assertNotEqual(_director_stable_seed("pipe-a"), _director_stable_seed("pipe-b"))
            self.assertEqual(_director_stable_seed("pipe-a", {"seed": -1}), expected("pipe-a"))
            self.assertEqual(_director_stable_seed("pipe-a", {"seed": "nope"}), expected("pipe-a"))
            self.assertEqual(_director_stable_seed("pipe-a", {"seed": 42}), 42)
            self.assertEqual(_director_stable_seed("pipe-a", {"seed": 0}), 0)
        with _Env(MAESTRO_STABLE_SEED="0"):
            self.assertEqual(_director_stable_seed("pipe-a", {"seed": 42}), -1)
            self.assertEqual(_director_stable_seed("pipe-a"), -1)


if __name__ == "__main__":
    unittest.main()
