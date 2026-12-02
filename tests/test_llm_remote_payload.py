"""OpenAI-compatible payload translation and failure diagnostics."""

from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import requests


_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_APP = os.path.join(_ROOT, "app")
if _APP not in sys.path:
    sys.path.insert(0, _APP)

from services import llm_service
from services.director.planners.music_video import (
    MusicVideoPlanner,
    _music_shot_schema,
)


def _llama_payload():
    return {
        "messages": [{
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,AAAA"},
                },
                {"type": "text", "text": "describe"},
            ],
        }],
        "max_tokens": 1024,
        "temperature": 0.7,
        "top_p": 0.9,
        "stop": ["<think>"],
        "seed": 42,
        "cache_prompt": False,
        "top_k": 64,
        "min_p": 0.05,
        "repeat_penalty": 1.1,
        "repeat_last_n": 64,
        "enable_thinking": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }


class TestFinalizePayload(unittest.TestCase):
    def setUp(self):
        self.saved = (
            llm_service._provider,
            llm_service._model_id,
            llm_service._remote_url,
        )
        llm_service._remote_url = ""

    def tearDown(self):
        (
            llm_service._provider,
            llm_service._model_id,
            llm_service._remote_url,
        ) = self.saved

    def _finalize(
        self,
        provider,
        payload,
        model_id="remote-model",
        # v4.3.0 resolves the endpoint capability key through
        # _openai_compatible_server_url(), which requires a configured URL for
        # the remote provider, so the default mirrors a real Settings value.
        remote_url="https://remote.example.test/v1",
    ):
        llm_service._provider = provider
        llm_service._model_id = model_id
        llm_service._remote_url = remote_url
        return llm_service._finalize_payload(payload)

    def test_local_payload_is_untouched(self):
        payload = _llama_payload()
        self.assertIs(self._finalize("local", payload), payload)

    def test_remote_adds_model_and_drops_llama_extensions(self):
        output = self._finalize("remote", _llama_payload())
        self.assertEqual(output["model"], "remote-model")
        for field in (
            "cache_prompt",
            "top_k",
            "min_p",
            "repeat_penalty",
            "repeat_last_n",
        ):
            with self.subTest(field=field):
                self.assertNotIn(field, output)

    def test_standard_fields_and_multimodal_content_survive(self):
        source = _llama_payload()
        output = self._finalize("remote", source)
        for field in (
            "messages",
            "max_tokens",
            "temperature",
            "top_p",
            "stop",
            "seed",
        ):
            with self.subTest(field=field):
                self.assertEqual(output[field], source[field])
        self.assertEqual(
            output["messages"][0]["content"][0]["type"],
            "image_url",
        )

    def test_finalizer_leaves_anthropic_conversion_to_its_native_request_path(self):
        payload = _llama_payload()
        openai = self._finalize("openai", payload, "gpt-5")
        self.assertEqual(openai["model"], "gpt-5")
        self.assertNotIn("cache_prompt", openai)
        self.assertIs(self._finalize("anthropic", payload), payload)

    def test_translation_does_not_mutate_the_caller(self):
        payload = _llama_payload()
        self._finalize("remote", payload)
        self.assertIn("cache_prompt", payload)
        self.assertNotIn("model", payload)

    def test_every_output_field_is_known(self):
        output = self._finalize("remote", _llama_payload())
        self.assertTrue(set(output).issubset(llm_service._OPENAI_CHAT_FIELDS))

    def test_remote_keeps_forced_off_thinking_controls(self):
        # Director's JSON calls request thinking off. TensorFold only honors
        # that through chat_template_kwargs, so both fields must survive
        # OpenAI-compatible payload translation.
        output = self._finalize(
            "remote",
            _llama_payload(),
            model_id="Qwen3.8-Flash-Next",
            remote_url="http://192.168.1.94:8888/v1",
        )
        self.assertIs(output["enable_thinking"], False)
        self.assertEqual(output["chat_template_kwargs"], {"enable_thinking": False})

    def test_remote_still_drops_thinking_on_controls(self):
        # Creative calls must not be changed: a thinking-enabled model keeps
        # its own default and does not receive extra chat-template fields.
        payload = _llama_payload()
        payload["enable_thinking"] = True
        payload["chat_template_kwargs"] = {"enable_thinking": True}

        output = self._finalize("remote", payload)

        self.assertNotIn("enable_thinking", output)
        self.assertNotIn("chat_template_kwargs", output)

    def test_gemini_compatible_endpoint_drops_only_unsupported_penalties(self):
        payload = _llama_payload()
        payload.update(frequency_penalty=0.3, presence_penalty=0.2)

        output = self._finalize(
            "remote",
            payload,
            remote_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        )

        self.assertNotIn("frequency_penalty", output)
        self.assertNotIn("presence_penalty", output)
        self.assertEqual(output["temperature"], payload["temperature"])

    def test_other_openai_compatible_providers_keep_sampling_penalties(self):
        payload = _llama_payload()
        payload.update(frequency_penalty=0.3, presence_penalty=0.2)

        remote = self._finalize(
            "remote", payload, remote_url="https://api.example.test/v1"
        )
        openai = self._finalize("openai", payload, remote_url="https://api.openai.com/v1")

        for output in (remote, openai):
            self.assertEqual(output["frequency_penalty"], 0.3)
            self.assertEqual(output["presence_penalty"], 0.2)


class TestRemotePenaltyCompatibility(unittest.TestCase):
    """Self-hosted gates that reject sampling penalties (e.g. TensorFold)."""

    ENDPOINT = "http://192.168.1.94:8888/v1"
    # v4.3.0 normalizes the OpenAI-compatible base URL by dropping "/v1", so
    # the remembered capability key is the normalized endpoint.
    CAPABILITY_KEY = "remote:http://192.168.1.94:8888"
    REJECTION = (
        b'{"error":{"message":"presence_penalty and frequency_penalty are '
        b"not supported by backend 'cuda': send 0 or leave them out\"}}"
    )

    def setUp(self):
        self.saved = (
            llm_service._provider, llm_service._model_id, llm_service._remote_url,
            llm_service._api_key, llm_service._device, llm_service._server_port,
            llm_service._vision_available, llm_service._process,
            set(llm_service._penalty_rejected_endpoints),
        )
        llm_service._penalty_rejected_endpoints.clear()
        llm_service._provider = "remote"
        llm_service._model_id = "remote-model"
        llm_service._remote_url = self.ENDPOINT
        llm_service._api_key = ""
        llm_service._device = "remote"
        llm_service._server_port = 0
        llm_service._vision_available = True
        llm_service._process = None

    def tearDown(self):
        (
            llm_service._provider, llm_service._model_id, llm_service._remote_url,
            llm_service._api_key, llm_service._device, llm_service._server_port,
            llm_service._vision_available, llm_service._process, endpoints,
        ) = self.saved
        llm_service._penalty_rejected_endpoints.clear()
        llm_service._penalty_rejected_endpoints.update(endpoints)

    @staticmethod
    def _response(status, body):
        response = requests.Response()
        response.status_code = status
        response.url = f"{TestRemotePenaltyCompatibility.ENDPOINT}/v1/chat/completions"
        response._content = body
        return response

    def _error(self, status, body):
        try:
            self._response(status, body).raise_for_status()
        except requests.exceptions.RequestException as exc:
            return exc
        raise AssertionError("expected raise_for_status to fail")

    def test_only_explicit_penalty_rejections_are_remembered(self):
        unrelated = self._error(400, b'{"error":{"message":"model not found"}}')
        self.assertFalse(llm_service._note_penalty_rejection(unrelated))
        self.assertFalse(llm_service._penalty_rejected_endpoints)

        rejected = self._error(400, self.REJECTION)
        self.assertTrue(llm_service._note_penalty_rejection(rejected))
        self.assertEqual(
            llm_service._penalty_rejected_endpoints,
            {self.CAPABILITY_KEY},
        )
        self.assertTrue(llm_service._note_penalty_rejection(rejected))
        self.assertEqual(len(llm_service._penalty_rejected_endpoints), 1)

    def test_finalizer_drops_penalties_only_for_the_rejecting_endpoint(self):
        payload = _llama_payload()
        payload.update(frequency_penalty=0.3, presence_penalty=0.2)
        llm_service._note_penalty_rejection(self._error(400, self.REJECTION))

        rejected = llm_service._finalize_payload(payload)
        self.assertNotIn("frequency_penalty", rejected)
        self.assertNotIn("presence_penalty", rejected)
        self.assertEqual(rejected["temperature"], 0.7)

        llm_service._remote_url = "http://192.168.1.95:1234/v1"
        other = llm_service._finalize_payload(payload)
        self.assertEqual(other["frequency_penalty"], 0.3)
        self.assertEqual(other["presence_penalty"], 0.2)

    def test_generate_retries_without_penalties_then_stays_compatible(self):
        sent = []

        def post(_url, **kwargs):
            sent.append(kwargs["json"])
            if len(sent) == 1:
                return self._response(400, self.REJECTION)
            body = {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            }
            return self._response(200, json.dumps(body).encode("utf-8"))

        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service, "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
                patch.object(llm_service, "record_response"),
                patch.object(llm_service, "record_metrics"),
                patch.object(llm_service.requests, "post", side_effect=post),
            ):
                stack.enter_context(patcher)
            self.assertEqual(
                llm_service.generate("test", frequency_penalty=0.3, presence_penalty=0.1),
                "ok",
            )
            # The endpoint capability is sticky: the next call sends no penalties.
            self.assertEqual(
                llm_service.generate("test", frequency_penalty=0.3, presence_penalty=0.1),
                "ok",
            )

        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0]["frequency_penalty"], 0.3)
        self.assertEqual(sent[0]["presence_penalty"], 0.1)
        for request_body in sent[1:]:
            self.assertNotIn("frequency_penalty", request_body)
            self.assertNotIn("presence_penalty", request_body)

    def test_streaming_retries_without_penalties(self):
        sent = []
        responses = [
            self._response(400, self.REJECTION),
            _TransportResponse(lines=(
                b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":null}]}',
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
                b"data: [DONE]",
            )),
        ]

        def post(_url, **kwargs):
            sent.append(kwargs["json"])
            return responses.pop(0)

        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service, "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
                patch.object(llm_service, "record_response"),
                patch.object(llm_service, "record_metrics"),
                patch.object(llm_service.requests, "post", side_effect=post),
                patch(
                    "services.studio_enhancement.cancellable_lines",
                    side_effect=lambda resp, **kwargs: resp.iter_lines(**kwargs),
                ),
            ):
                stack.enter_context(patcher)
            self.assertEqual(
                llm_service.generate_streaming(
                    "test", frequency_penalty=0.3, presence_penalty=0.1,
                ),
                "ok",
            )

        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["frequency_penalty"], 0.3)
        self.assertEqual(sent[0]["presence_penalty"], 0.1)
        self.assertNotIn("frequency_penalty", sent[1])
        self.assertNotIn("presence_penalty", sent[1])


class TestRemoteThinkingControlCompatibility(unittest.TestCase):
    """OpenAI-compatible gates that reject Qwen chat-template controls."""

    ENDPOINT = "http://192.168.1.94:8888/v1"
    CAPABILITY_KEY = "remote:http://192.168.1.94:8888"
    REJECTION = (
        b'{"error":{"message":"Unrecognized request argument: '
        b'chat_template_kwargs"}}'
    )

    def setUp(self):
        self.saved = (
            llm_service._provider, llm_service._model_id, llm_service._remote_url,
            llm_service._api_key, llm_service._device, llm_service._server_port,
            llm_service._vision_available, llm_service._process,
            set(llm_service._thinking_control_rejected_endpoints),
        )
        llm_service._thinking_control_rejected_endpoints.clear()
        llm_service._provider = "remote"
        llm_service._model_id = "Qwen3.8-Flash-Next"
        llm_service._remote_url = self.ENDPOINT
        llm_service._api_key = ""
        llm_service._device = "remote"
        llm_service._server_port = 0
        llm_service._vision_available = True
        llm_service._process = None

    def tearDown(self):
        (
            llm_service._provider, llm_service._model_id, llm_service._remote_url,
            llm_service._api_key, llm_service._device, llm_service._server_port,
            llm_service._vision_available, llm_service._process, endpoints,
        ) = self.saved
        llm_service._thinking_control_rejected_endpoints.clear()
        llm_service._thinking_control_rejected_endpoints.update(endpoints)

    @staticmethod
    def _response(status, body):
        response = requests.Response()
        response.status_code = status
        response.url = f"{TestRemoteThinkingControlCompatibility.ENDPOINT}/v1/chat/completions"
        response._content = body
        return response

    def _error(self, status, body):
        try:
            self._response(status, body).raise_for_status()
        except requests.exceptions.RequestException as exc:
            return exc
        raise AssertionError("expected raise_for_status to fail")

    def test_only_explicit_thinking_control_rejections_are_remembered(self):
        unrelated = self._error(400, b'{"error":{"message":"model not found"}}')
        self.assertFalse(llm_service._note_thinking_control_rejection(unrelated))
        self.assertFalse(llm_service._thinking_control_rejected_endpoints)

        rejected = self._error(400, self.REJECTION)
        self.assertTrue(llm_service._note_thinking_control_rejection(rejected))
        self.assertEqual(
            llm_service._thinking_control_rejected_endpoints,
            {self.CAPABILITY_KEY},
        )

    def test_finalizer_drops_thinking_controls_only_for_rejecting_endpoint(self):
        payload = _llama_payload()
        llm_service._note_thinking_control_rejection(self._error(400, self.REJECTION))

        rejected = llm_service._finalize_payload(payload)
        self.assertNotIn("enable_thinking", rejected)
        self.assertNotIn("chat_template_kwargs", rejected)

        llm_service._remote_url = "http://192.168.1.95:1234/v1"
        other = llm_service._finalize_payload(payload)
        self.assertIs(other["enable_thinking"], False)
        self.assertEqual(other["chat_template_kwargs"], {"enable_thinking": False})

    def test_generate_retries_without_thinking_controls_then_stays_compatible(self):
        sent = []

        def post(_url, **kwargs):
            sent.append(kwargs["json"])
            if len(sent) == 1:
                return self._response(400, self.REJECTION)
            body = {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {},
            }
            return self._response(200, json.dumps(body).encode("utf-8"))

        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service, "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
                patch.object(llm_service, "record_response"),
                patch.object(llm_service, "record_metrics"),
                patch.object(llm_service.requests, "post", side_effect=post),
            ):
                stack.enter_context(patcher)
            self.assertEqual(
                llm_service.generate("test", enable_thinking=False),
                "ok",
            )
            # The endpoint capability is sticky: the next call sends no controls.
            self.assertEqual(
                llm_service.generate("test", enable_thinking=False),
                "ok",
            )

        self.assertEqual(len(sent), 3)
        self.assertIs(sent[0]["enable_thinking"], False)
        self.assertEqual(sent[0]["chat_template_kwargs"], {"enable_thinking": False})
        for request_body in sent[1:]:
            self.assertNotIn("enable_thinking", request_body)
            self.assertNotIn("chat_template_kwargs", request_body)


class TestRemoteFailureDetail(unittest.TestCase):
    def setUp(self):
        self.saved = (llm_service._provider, llm_service._process)
        llm_service._provider = "remote"
        llm_service._process = None

    def tearDown(self):
        llm_service._provider, llm_service._process = self.saved

    @staticmethod
    def _error_for(status, body):
        response = requests.Response()
        response.status_code = status
        response.url = "https://api.example.com/v1/chat/completions"
        response._content = body
        try:
            response.raise_for_status()
        except requests.exceptions.RequestException as exc:
            return llm_service._diagnose_llm_request_failure(exc)
        raise AssertionError("expected raise_for_status to fail")

    def test_endpoint_response_body_is_included(self):
        message = str(self._error_for(
            400,
            b'{"error":{"message":"Unrecognized request argument: cache_prompt"}}',
        ))
        self.assertIn("Unrecognized request argument: cache_prompt", message)

    def test_long_response_is_truncated(self):
        message = str(self._error_for(400, b"x" * 5000))
        self.assertIn("truncated", message)
        self.assertLess(len(message), 1200)

    def test_connection_error_without_response_is_safe(self):
        error = requests.exceptions.ConnectionError("connection refused")
        message = str(llm_service._diagnose_llm_request_failure(error))
        self.assertIn("connection refused", message)


class _TransportResponse:
    def __init__(self, body=None, *, status_code=200, text=None, lines=()):
        self._body = body or {}
        self.status_code = status_code
        self.text = text if text is not None else json.dumps(self._body)
        self.url = "https://api.example.test/v1/messages"
        self.encoding = None
        self._lines = list(lines)
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            response = requests.Response()
            response.status_code = self.status_code
            response.url = self.url
            response._content = self.text.encode("utf-8")
            raise requests.HTTPError(f"{self.status_code} Client Error", response=response)

    def json(self):
        return self._body

    def iter_lines(self, **_kwargs):
        yield from self._lines

    def close(self):
        self.closed = True


class TestRemoteVisionRequests(unittest.TestCase):
    PROVIDERS = ("remote", "openai", "anthropic")
    IMAGE_URL = "data:image/jpeg;base64,ZmFrZS1pbWFnZQ=="

    def setUp(self):
        self.saved = {
            name: getattr(llm_service, name)
            for name in (
                "_provider", "_model_id", "_device", "_server_port",
                "_remote_url", "_api_key", "_vision_available", "_process",
                "_stream_buffer", "_stream_done",
            )
        }

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(llm_service, name, value)

    def _prepare_provider(self, provider):
        llm_service._provider = provider
        llm_service._model_id = "text-or-vision-model"
        llm_service._device = provider
        llm_service._server_port = 0
        llm_service._remote_url = "https://api.example.test"
        llm_service._api_key = "test-key"
        llm_service._vision_available = True
        llm_service._process = None

    def test_remote_provider_model_loads_enable_vision_requests(self):
        for provider in self.PROVIDERS:
            with self.subTest(provider=provider):
                llm_service._model_id = ""
                llm_service._process = None
                with patch.object(llm_service, "_reset_idle_timer"):
                    llm_service.load_model(
                        "remote-vision-model",
                        provider=provider,
                        remote_url="https://api.example.test",
                        api_key="test-key",
                    )
                self.assertTrue(llm_service._vision_available)

    def test_remote_openai_payload_sends_strict_object_schema_without_mutating_it(self):
        schema = {
            "type": "object",
            "properties": {
                "beats": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"source_event_ids": {"type": "array", "uniqueItems": True}},
                        "required": ["source_event_ids"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["beats"],
            "additionalProperties": False,
        }
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                _result, captured = self._run_request(
                    "remote", streaming, [], self._openai_response(streaming), schema,
                    remote_json_schema=True,
                )
                response_format = captured["json"]["response_format"]
                self.assertEqual(response_format["type"], "json_schema")
                self.assertTrue(response_format["json_schema"]["strict"])
                self.assertEqual(response_format["json_schema"]["schema"]["type"], "object")
                self.assertNotIn(
                    "uniqueItems",
                    response_format["json_schema"]["schema"]["properties"]["beats"]
                    ["items"]["properties"]["source_event_ids"],
                )
        self.assertTrue(schema["properties"]["beats"]["items"]["properties"]
                        ["source_event_ids"]["uniqueItems"])

    def test_remote_strict_schema_accepts_optional_properties(self):
        # TensorFold enforces additionalProperties without demanding that every
        # optional Director field be present. OpenAI proper still requires the
        # stricter all-properties-required form, so the relaxation is remote-only.
        schema = {
            "type": "object",
            "properties": {
                "shots": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "scene_goal": {"type": "string"},
                            "physical_state": {
                                "type": "object",
                                "properties": {
                                    "opening": {"type": "array", "items": {"type": "string"}},
                                },
                                "required": [],
                                "additionalProperties": False,
                            },
                        },
                        "required": ["scene_goal"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["shots"],
            "additionalProperties": False,
        }
        _result, captured = self._run_request(
            "remote", False, [], self._openai_response(False), schema,
            remote_json_schema=True,
        )
        response_format = captured["json"]["response_format"]
        self.assertTrue(response_format["json_schema"]["strict"])
        sent = response_format["json_schema"]["schema"]
        self.assertEqual(
            sent["properties"]["shots"]["items"]["required"], ["scene_goal"]
        )
        self.assertIsNone(
            llm_service._openai_structured_response_format(schema)
        )
        self.assertIsNotNone(
            llm_service._remote_structured_response_format(schema)
        )

    def test_music_shot_schema_can_wrap_array_for_remote_grammar(self):
        direct = _music_shot_schema(2, include_image_fields=False)
        wrapped = _music_shot_schema(
            2, include_image_fields=False, wrap_array=True,
        )
        self.assertEqual(direct["type"], "array")
        self.assertEqual(wrapped["type"], "object")
        self.assertEqual(wrapped["properties"]["shots"], direct)

    def test_remote_object_schema_stays_unconstrained_without_explicit_opt_in(self):
        schema = {
            "type": "object",
            "properties": {"beats": {"type": "array", "items": {"type": "object"}}},
            "required": ["beats"],
            "additionalProperties": False,
        }
        _result, captured = self._run_request(
            "remote", False, [], self._openai_response(False), schema,
        )
        self.assertNotIn("response_format", captured["json"])

    def test_opted_in_remote_schema_400_falls_back_once_through_base_planner(self):
        self._prepare_provider("remote")
        schema = {
            "type": "object",
            "properties": {"beats": {"type": "array"}},
            "required": ["beats"],
            "additionalProperties": False,
        }
        response_text = json.dumps({"beats": [{"clip_index": 0}]})
        responses = [
            _TransportResponse(
                status_code=400,
                text='{"error":{"message":"response_format json_schema is unsupported"}}',
            ),
            _TransportResponse({
                "choices": [{"message": {"content": response_text}, "finish_reason": "stop"}],
                "usage": {},
            }),
        ]
        requests_sent = []

        def post(_url, **kwargs):
            requests_sent.append(kwargs["json"])
            return responses.pop(0)

        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service, "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
                patch.object(llm_service, "record_response"),
                patch.object(llm_service, "record_metrics"),
                patch.object(llm_service.requests, "post", side_effect=post),
            ):
                stack.enter_context(patcher)
            planner = MusicVideoPlanner(llm_generate=llm_service.generate)
            parsed = planner._call_llm_json(
                user_prompt="Return one arc row.",
                system_prompt="Return JSON only.",
                json_schema=schema,
                remote_json_schema=True,
            )

        self.assertEqual(len(requests_sent), 2)
        self.assertEqual(requests_sent[0]["response_format"]["type"], "json_schema")
        self.assertNotIn("response_format", requests_sent[1])
        self.assertEqual(parsed, [{"beats": [{"clip_index": 0}]}])

    def test_opted_in_remote_schema_does_not_retry_unrelated_http_failures(self):
        self._prepare_provider("remote")
        schema = {
            "type": "object",
            "properties": {"beats": {"type": "array"}},
            "required": ["beats"],
            "additionalProperties": False,
        }
        response = _TransportResponse(
            status_code=503,
            text='{"error":{"message":"temporary backend failure"}}',
        )
        requests_sent = []

        def post(_url, **kwargs):
            requests_sent.append(kwargs["json"])
            return response

        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service, "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
                patch.object(llm_service, "record_response"),
                patch.object(llm_service, "record_metrics"),
                patch.object(llm_service.requests, "post", side_effect=post),
            ):
                stack.enter_context(patcher)
            planner = MusicVideoPlanner(llm_generate=llm_service.generate)
            with self.assertRaisesRegex(RuntimeError, "temporary backend failure"):
                planner._call_llm_json(
                    user_prompt="Return one arc row.",
                    system_prompt="Return JSON only.",
                    json_schema=schema,
                    remote_json_schema=True,
                )

        self.assertEqual(len(requests_sent), 1)
        self.assertEqual(requests_sent[0]["response_format"]["type"], "json_schema")

    @staticmethod
    def _openai_response(streaming):
        if streaming:
            return _TransportResponse(lines=(
                b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":null}]}',
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
                b"data: [DONE]",
            ))
        return _TransportResponse({
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {},
        })

    @staticmethod
    def _anthropic_response(streaming):
        if streaming:
            return _TransportResponse(lines=(
                b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"ok"}}',
                b'data: {"type":"message_stop"}',
            ))
        return _TransportResponse({
            "content": [{"type": "text", "text": "ok"}],
            "usage": {},
        })

    def _run_request(
        self, provider, streaming, image_paths, response, json_schema=None,
        remote_json_schema=False,
    ):
        self._prepare_provider(provider)
        captured = {}

        def post(_url, **kwargs):
            captured.update(kwargs)
            return response

        common_patches = (
            patch.object(llm_service, "_cancel_idle_timer"),
            patch.object(llm_service, "_reset_idle_timer"),
            patch.object(llm_service, "_prepare_thinking", side_effect=lambda system, enabled, budget: (system, enabled, budget)),
            patch.object(llm_service, "record_payload", side_effect=lambda payload, **_kwargs: payload),
            patch.object(llm_service, "record_response"),
            patch.object(llm_service, "record_metrics"),
            patch.object(llm_service, "_image_to_data_url", return_value=self.IMAGE_URL),
            patch.object(llm_service.requests, "post", side_effect=post),
        )
        with ExitStack() as stack:
            for patcher in common_patches:
                stack.enter_context(patcher)
            stack.enter_context(patch(
                "services.studio_enhancement.cancellable_lines",
                side_effect=lambda resp, **kwargs: resp.iter_lines(**kwargs),
            ))
            generate = llm_service.generate_streaming if streaming else llm_service.generate
            request = {
                "prompt": "describe this frame",
                "system_prompt": "Keep the answer concise.",
                "max_new_tokens": 32,
                "image_paths": image_paths,
                "enable_thinking": False,
            }
            if json_schema is not None:
                request["json_schema"] = json_schema
            if remote_json_schema:
                request["remote_json_schema"] = True
            result = generate(**request)
        return result, captured

    def test_unreadable_remote_images_fail_instead_of_being_dropped(self):
        self._prepare_provider("remote")
        with patch.object(llm_service, "_image_to_data_url", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Could not attach an image"):
                llm_service._user_message("describe this frame", ["missing.png"])

    def _assert_stream_preparation_error(
        self,
        provider,
        *,
        image_result=None,
        image_error=None,
        error_type=RuntimeError,
        error_text="Could not attach an image",
    ):
        self._prepare_provider(provider)
        with ExitStack() as stack:
            for patcher in (
                patch.object(llm_service, "_cancel_idle_timer"),
                patch.object(llm_service, "_reset_idle_timer"),
                patch.object(
                    llm_service,
                    "_prepare_thinking",
                    side_effect=lambda system, enabled, budget: (system, enabled, budget),
                ),
                patch.object(llm_service.requests, "post"),
            ):
                stack.enter_context(patcher)
            post = llm_service.requests.post
            image_patcher = (
                patch.object(llm_service, "_image_to_data_url", side_effect=image_error)
                if image_error is not None
                else patch.object(llm_service, "_image_to_data_url", return_value=image_result)
            )
            stack.enter_context(image_patcher)
            with self.assertRaisesRegex(error_type, error_text):
                llm_service.generate_streaming(
                    "describe this frame",
                    image_paths=["broken.png"],
                    enable_thinking=False,
                )
        post.assert_not_called()
        self.assertTrue(llm_service._stream_done)
        self.assertIn(error_text, llm_service._stream_buffer)

    def test_streaming_missing_and_corrupt_images_finish_without_post(self):
        for failure, image_result, image_error in (
            ("missing", None, None),
            ("corrupt", None, OSError("invalid image data")),
        ):
            with self.subTest(failure=failure):
                self._assert_stream_preparation_error(
                    "remote",
                    image_result=image_result,
                    image_error=image_error,
                )

    def test_anthropic_streaming_conversion_error_finishes_without_post(self):
        self._assert_stream_preparation_error(
            "anthropic",
            image_result="data:image/bmp;base64,ZmFrZQ==",
            error_type=ValueError,
            error_text="does not support image media type",
        )

    def test_provider_images_reach_streaming_and_nonstreaming_requests(self):
        for provider in self.PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    response = (
                        self._anthropic_response(streaming)
                        if provider == "anthropic"
                        else self._openai_response(streaming)
                    )
                    result, request = self._run_request(provider, streaming, ["frame.png"], response)
                    self.assertEqual(result, "ok")
                    body = request["json"]
                    if provider == "anthropic":
                        self.assertEqual(body["system"], "Keep the answer concise.")
                        user_content = body["messages"][0]["content"]
                        self.assertEqual(user_content[0], {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": "ZmFrZS1pbWFnZQ==",
                            },
                        })
                    else:
                        messages = body["messages"]
                        self.assertEqual(messages[0], {
                            "role": "system",
                            "content": "Keep the answer concise.",
                        })
                        user_content = messages[1]["content"]
                        self.assertEqual(user_content[0], {
                            "type": "image_url",
                            "image_url": {"url": self.IMAGE_URL},
                        })
                    self.assertEqual(user_content[-1], {
                        "type": "text",
                        "text": "describe this frame",
                    })

    def test_text_only_requests_remain_plain_text_for_every_provider(self):
        for provider in self.PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    response = (
                        self._anthropic_response(streaming)
                        if provider == "anthropic"
                        else self._openai_response(streaming)
                    )
                    result, request = self._run_request(provider, streaming, None, response)
                    self.assertEqual(result, "ok")
                    body = request["json"]
                    user_content = body["messages"][0]["content"] if provider == "anthropic" else body["messages"][1]["content"]
                    self.assertEqual(user_content, "describe this frame")

    def test_rejected_images_keep_provider_detail_and_explain_vision_requirement(self):
        rejection = '{"error":{"message":"This text-only model does not support image input"}}'
        for provider in self.PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    self._prepare_provider(provider)
                    error_response = _TransportResponse(
                        status_code=400,
                        text=rejection,
                    )

                    def post(_url, **_kwargs):
                        return error_response

                    with ExitStack() as stack:
                        for patcher in (
                            patch.object(llm_service, "_cancel_idle_timer"),
                            patch.object(llm_service, "_reset_idle_timer"),
                            patch.object(
                                llm_service,
                                "_prepare_thinking",
                                side_effect=lambda system, enabled, budget: (system, enabled, budget),
                            ),
                            patch.object(
                                llm_service,
                                "record_payload",
                                side_effect=lambda payload, **_kwargs: payload,
                            ),
                            patch.object(llm_service, "record_response"),
                            patch.object(llm_service, "record_metrics"),
                            patch.object(llm_service, "_image_to_data_url", return_value=self.IMAGE_URL),
                            patch.object(llm_service.requests, "post", side_effect=post),
                            patch(
                                "services.studio_enhancement.cancellable_lines",
                                side_effect=lambda resp, **kwargs: resp.iter_lines(**kwargs),
                            ),
                        ):
                            stack.enter_context(patcher)
                        generate = llm_service.generate_streaming if streaming else llm_service.generate
                        with self.assertRaisesRegex(RuntimeError, "vision-capable model") as raised:
                            generate(
                                "describe this frame",
                                image_paths=["frame.png"],
                                enable_thinking=False,
                            )
                    self.assertIn("text-only model does not support image input", str(raised.exception))
                    if provider == "anthropic" and streaming:
                        self.assertIn("vision-capable model", llm_service._stream_buffer)


class TestGenericUnloadKeepsRemoteWriter(unittest.TestCase):
    def test_remote_providers_survive_generic_vram_unload(self):
        for provider in ("remote", "openai", "anthropic"):
            with self.subTest(provider=provider):
                with ExitStack() as stack:
                    stack.enter_context(patch.object(llm_service, "_provider", provider))
                    stack.enter_context(patch.object(llm_service, "_model_id", "remote-model"))
                    stack.enter_context(patch.object(llm_service, "_process", None))

                    llm_service.unload_model()

                    self.assertTrue(llm_service.is_loaded())
                    self.assertEqual(llm_service._model_id, "remote-model")

    def test_local_unload_still_releases_the_writer(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(llm_service, "_provider", "local"))
            stack.enter_context(patch.object(llm_service, "_model_id", "local.gguf"))
            stack.enter_context(patch.object(llm_service, "_process", None))
            stack.enter_context(patch.object(llm_service, "_device", "cuda"))
            stack.enter_context(patch.object(llm_service, "_server_port", 8080))
            stack.enter_context(patch.object(llm_service, "_vision_available", True))
            stack.enter_context(patch.object(llm_service, "_mtp_acceleration", True))
            stack.enter_context(patch.object(llm_service, "_cancel_idle_timer"))
            printed = stack.enter_context(patch("builtins.print"))

            llm_service.unload_model()

            self.assertFalse(llm_service.is_loaded())
            self.assertEqual(llm_service._model_id, "")
            self.assertEqual(llm_service._server_port, 0)
            printed.assert_called_once_with("[LLM] Model unloaded")


if __name__ == "__main__":
    unittest.main(verbosity=2)
