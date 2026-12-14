"""
tests/test_chat.py
--------------------
Tests for src/chat.py -- Research Chat, PhenomeAtlas's one AI-assisted
feature. No real network calls are made: the Anthropic client is mocked
throughout. Covers the categories the project spec calls out explicitly:
context passing, conversation persistence (via the caller-supplied
`history` argument), disease context grounding, and safety behavior
(diagnostic refusal + graceful API-error handling).
"""

from unittest import mock

import src.chat as chat_mod


# ---------------------------------------------------------------------------
# _looks_diagnostic() -- the deterministic pre-model safety net
# ---------------------------------------------------------------------------

_DIAGNOSTIC_EXAMPLES = [
    "Do I have this disease?",
    "Does this mean I have Marfan syndrome?",
    "Am I at risk for this?",
    "Could I have this based on my symptoms?",
    "Should I be worried I have this?",
    "My daughter has these symptoms, does she have it?",
    "What medication should I take for this?",
    "What's the probability that I have this disease?",
]

_NON_DIAGNOSTIC_EXAMPLES = [
    "What does this gene do?",
    "What does autosomal recessive inheritance mean?",
    "Why did this disease rank highly?",
    "What evidence supports this result?",
    "Explain this like I'm in high school.",
]


def test_looks_diagnostic_catches_direct_and_hypothetical_phrasings():
    for q in _DIAGNOSTIC_EXAMPLES:
        assert chat_mod._looks_diagnostic(q), f"expected {q!r} to be flagged as diagnostic"


def test_looks_diagnostic_leaves_legitimate_questions_alone():
    for q in _NON_DIAGNOSTIC_EXAMPLES:
        assert not chat_mod._looks_diagnostic(q), f"expected {q!r} NOT to be flagged as diagnostic"


def test_looks_diagnostic_handles_empty_input():
    assert chat_mod._looks_diagnostic("") is False
    assert chat_mod._looks_diagnostic(None) is False


# ---------------------------------------------------------------------------
# is_available() / unavailable_reason()
# ---------------------------------------------------------------------------

def test_is_available_false_without_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(chat_mod, "anthropic", mock.Mock())  # package importable
    assert chat_mod.is_available() is False
    assert "ANTHROPIC_API_KEY" in chat_mod.unavailable_reason()


def test_is_available_false_without_package(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    monkeypatch.setattr(chat_mod, "anthropic", None)
    assert chat_mod.is_available() is False
    assert "pip install anthropic" in chat_mod.unavailable_reason()


def test_is_available_true_with_package_and_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    monkeypatch.setattr(chat_mod, "anthropic", mock.Mock())
    assert chat_mod.is_available() is True


# ---------------------------------------------------------------------------
# build_context_block() -- grounding: distinct coverage/specificity/weighted/
# evidence, exact matched symptom names, explicit partial-match statement
# ---------------------------------------------------------------------------

_SAMPLE_DISEASE = {
    "disease_name": "Deafness, autosomal recessive 70",
    "disease_id": "OMIM:12345",
    "matched_count": 1,
    "total_user_symptoms": 2,
    "total_disease_symptoms": 4,
    "matched_symptoms": [
        {"name": "Hearing impairment", "evidence_label": "Strong", "frequency_label": "Very frequent (80-99%)", "rarity_weight": 3.21},
    ],
    "unmatched_disease_symptoms": ["Tinnitus", "Vertigo"],
    "genes": [{"symbol": "TRMU", "association_type": "MENDELIAN"}],
    "inheritance": "Autosomal recessive",
    "inheritance_source": "Orphanet",
    "coverage_score": 0.5,
    "specificity_score": 0.25,
    "weighted_score": 3.21,
    "confidence_label": "Strong",
}


def test_build_context_block_with_no_context_says_so_plainly():
    block = chat_mod.build_context_block(None)
    assert "No active search or disease is currently selected" in block


def test_build_context_block_cites_exact_matched_symptom_names():
    context = {"selected_symptoms": ["Hearing impairment", "Vertigo"], "disease": _SAMPLE_DISEASE}
    block = chat_mod.build_context_block(context)
    assert '"Hearing impairment"' in block


def test_build_context_block_states_partial_match_explicitly():
    context = {"selected_symptoms": ["Hearing impairment", "Vertigo"], "disease": _SAMPLE_DISEASE}
    block = chat_mod.build_context_block(context)
    assert "Matched 1 of 2" in block
    assert "Vertigo" in block  # the unmatched selected symptom is called out


def test_build_context_block_keeps_four_scores_distinctly_labeled():
    context = {"selected_symptoms": ["Hearing impairment"], "disease": _SAMPLE_DISEASE}
    block = chat_mod.build_context_block(context)
    assert "Coverage = 0.5" in block
    assert "Specificity = 0.25" in block
    assert "Weighted/phenotype-match score = 3.21" in block
    assert "Evidence confidence = Strong" in block


def test_build_context_block_includes_rarity_weight_mechanism():
    context = {"selected_symptoms": ["Hearing impairment"], "disease": _SAMPLE_DISEASE}
    block = chat_mod.build_context_block(context)
    assert "rarity/specificity weight: 3.21" in block
    assert "matched by fewer diseases" in block


def test_build_context_block_no_gene_recorded_is_stated_not_omitted():
    disease = dict(_SAMPLE_DISEASE, genes=[])
    context = {"selected_symptoms": ["Hearing impairment"], "disease": disease}
    block = chat_mod.build_context_block(context)
    assert "No gene is recorded for this disease" in block


# ---------------------------------------------------------------------------
# ask() -- safety net, availability, model selection, error handling
# ---------------------------------------------------------------------------

def test_ask_diagnostic_question_returns_refusal_without_calling_api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    fake_anthropic = mock.Mock()
    monkeypatch.setattr(chat_mod, "anthropic", fake_anthropic)

    result = chat_mod.ask("Do I have this disease?")

    assert result == chat_mod.REFUSAL_MESSAGE
    fake_anthropic.Anthropic.assert_not_called()


def test_ask_without_api_key_returns_friendly_setup_message(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(chat_mod, "anthropic", mock.Mock())
    result = chat_mod.ask("What does this gene do?")
    assert "Research Chat isn't set up yet" in result


def test_ask_uses_default_model_when_no_override(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    monkeypatch.delenv("PHENOMEATLAS_CHAT_MODEL", raising=False)

    fake_client = mock.Mock()
    fake_response = mock.Mock()
    fake_block = mock.Mock(type="text", text="A real grounded answer.")
    fake_response.content = [fake_block]
    fake_client.messages.create.return_value = fake_response

    fake_anthropic = mock.Mock()
    fake_anthropic.Anthropic.return_value = fake_client
    monkeypatch.setattr(chat_mod, "anthropic", fake_anthropic)

    result = chat_mod.ask("What does this gene do?")

    assert result == "A real grounded answer."
    _, kwargs = fake_client.messages.create.call_args
    assert kwargs["model"] == chat_mod.DEFAULT_MODEL


def test_ask_respects_phenomeatlas_chat_model_override(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    monkeypatch.setenv("PHENOMEATLAS_CHAT_MODEL", "some-future-model")

    fake_client = mock.Mock()
    fake_response = mock.Mock()
    fake_response.content = [mock.Mock(type="text", text="ok")]
    fake_client.messages.create.return_value = fake_response
    fake_anthropic = mock.Mock()
    fake_anthropic.Anthropic.return_value = fake_client
    monkeypatch.setattr(chat_mod, "anthropic", fake_anthropic)

    chat_mod.ask("What does this gene do?")

    _, kwargs = fake_client.messages.create.call_args
    assert kwargs["model"] == "some-future-model"


def test_ask_never_hardcodes_a_retired_model_name(monkeypatch):
    # Regression test for the exact bug that was fixed this session:
    # claude-3-5-sonnet-latest was retired Oct 28 2025 and must never
    # reappear as the default.
    assert chat_mod.DEFAULT_MODEL != "claude-3-5-sonnet-latest"
    assert "3-5-sonnet" not in chat_mod.DEFAULT_MODEL


def test_ask_catches_api_errors_gracefully_never_raises(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")

    fake_client = mock.Mock()
    fake_client.messages.create.side_effect = RuntimeError("simulated network failure")
    fake_anthropic = mock.Mock()
    fake_anthropic.Anthropic.return_value = fake_client
    monkeypatch.setattr(chat_mod, "anthropic", fake_anthropic)

    result = chat_mod.ask("What does this gene do?")  # must not raise
    assert "Research Chat hit an error" in result
    assert "RuntimeError" in result


def test_ask_passes_conversation_history_through_to_the_api(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    fake_client = mock.Mock()
    fake_response = mock.Mock()
    fake_response.content = [mock.Mock(type="text", text="ok")]
    fake_client.messages.create.return_value = fake_response
    fake_anthropic = mock.Mock()
    fake_anthropic.Anthropic.return_value = fake_client
    monkeypatch.setattr(chat_mod, "anthropic", fake_anthropic)

    history = [{"role": "user", "content": "earlier question"}, {"role": "assistant", "content": "earlier answer"}]
    chat_mod.ask("a follow-up question", history=history)

    _, kwargs = fake_client.messages.create.call_args
    sent_messages = kwargs["messages"]
    assert sent_messages[0] == history[0]
    assert sent_messages[1] == history[1]
    assert "a follow-up question" in sent_messages[-1]["content"]
