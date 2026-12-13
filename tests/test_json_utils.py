"""Tests for LLM JSON extraction/parsing helpers."""
import json
import time

import pytest

from ai_researcher.agentic_layer.utils import json_utils as ju


def test_top_level_array_of_objects_is_not_collapsed():
    raw = 'Here you go:\n[{"a": 1}, {"a": 2}]'
    assert json.loads(ju.extract_json_from_thinking_model_response(raw)) == [{"a": 1}, {"a": 2}]


def test_object_after_reasoning_text_with_trivial_brackets():
    raw = 'Considering option [1] and {}, the answer is {"result": "ok"}'
    assert json.loads(ju.extract_json_from_thinking_model_response(raw)) == {"result": "ok"}


def test_plain_json_and_scalar_lists_still_extracted():
    assert json.loads(ju.extract_json_from_thinking_model_response('["a", "b"]')) == ["a", "b"]
    assert json.loads(ju.extract_json_from_thinking_model_response('thinking... {"k": [1, 2]} done')) == {"k": [1, 2]}


def test_large_unparseable_output_is_fast():
    raw = "{" * 5 + "x" * 200_000  # the old implementation re-parsed every slice (quadratic)
    start = time.time()
    out = ju.extract_json_from_thinking_model_response(raw)
    assert out == raw.strip()
    assert time.time() - start < 2


def test_apostrophes_survive_python_style_literals():
    data = ju.parse_llm_json_response("{'text': \"it's fine\", 'n': 1}")
    assert data == {"text": "it's fine", "n": 1}


def test_single_quote_replacement_is_last_resort():
    # Not valid JSON nor a Python literal (true), but fixable with quote replacement
    assert ju.parse_llm_json_response("{'ok': true}") == {"ok": True}


def test_garbage_raises():
    with pytest.raises(json.JSONDecodeError):
        ju.parse_llm_json_response("not json at all {")
