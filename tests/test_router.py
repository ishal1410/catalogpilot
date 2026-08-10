"""The step that decides what kind of question arrived.

Every test here runs offline: `classify` takes the model call as an argument,
so the fake below stands in for Gemini.
"""

from __future__ import annotations

import pytest

from catalogpilot.router import (
    ABOUT_APP,
    CATALOG,
    OFF_TOPIC,
    ROUTER_PROMPT,
    build_prompt,
    classify,
)


def replying(text):
    """A stand-in model that always answers `text`."""
    return lambda prompt: text


def raising(error):
    def generate(prompt):
        raise error

    return generate


class TestLabels:
    def test_each_label_round_trips(self):
        assert classify("who owns orders", generate=replying("catalog")) == CATALOG
        assert classify("who are you", generate=replying("about_app")) == ABOUT_APP
        assert classify("whats the date", generate=replying("off_topic")) == OFF_TOPIC

    def test_case_and_whitespace_do_not_matter(self):
        assert classify("who are you", generate=replying("  ABOUT_APP\n")) == ABOUT_APP

    def test_a_label_wrapped_in_prose_is_still_read(self):
        # Small models pad single-word answers. "The label is: off_topic." is
        # the right answer wearing a sentence, and rejecting it would send a
        # correctly-classified question to the catalog.
        answer = "The label is: off_topic."
        assert classify("whats the date", generate=replying(answer)) == OFF_TOPIC


class TestFailingOpen:
    """A broken router must degrade to today's behavior, never to a refusal.

    Failing to `off_topic` would turn every throttled minute into the app
    declining real catalog questions, which is far worse than a wasted search.
    """

    def test_an_unknown_word_is_treated_as_a_catalog_question(self):
        assert classify("who owns orders", generate=replying("banana")) == CATALOG

    def test_an_empty_reply_is_treated_as_a_catalog_question(self):
        assert classify("who owns orders", generate=replying("")) == CATALOG

    def test_two_labels_at_once_are_treated_as_a_catalog_question(self):
        answer = "about_app or off_topic"
        assert classify("who are you", generate=replying(answer)) == CATALOG

    def test_a_raising_model_is_treated_as_a_catalog_question(self):
        boom = raising(RuntimeError("429 RESOURCE_EXHAUSTED"))
        assert classify("who owns orders", generate=boom) == CATALOG


class TestPrompt:
    def test_the_prompt_names_every_label(self):
        # A prompt edit that dropped a label would make that label unreachable
        # while every test above still passed.
        for label in (CATALOG, ABOUT_APP, OFF_TOPIC):
            assert label in ROUTER_PROMPT

    def test_the_question_is_quoted_into_the_prompt(self):
        assert "which tables feed orders" in build_prompt("which tables feed orders")


class TestRealQuestions:
    """The questions that caused this router to exist.

    These assert the router's contract — that each label survives the round
    trip — against a fake model. Classification quality is checked by hand in
    the running app, where a real model does the labelling.
    """

    CATALOG_QUESTIONS = [
        "who owns customers",
        "which dbt models do we have",
        "who built the orders fact table",
        "which datasets changed today",
        "if the raw orders table breaks tomorrow, which dashboards go down?",
    ]

    ABOUT_APP_QUESTIONS = [
        "who are you",
        "which model are you using",
        "what can you do",
    ]

    OFF_TOPIC_QUESTIONS = [
        "whats date today",
        "whats the weather",
        "what is 2 + 2",
    ]

    @pytest.mark.parametrize("question", CATALOG_QUESTIONS)
    def test_catalog_questions_carry_their_label_through(self, question):
        assert classify(question, generate=replying("catalog")) == CATALOG

    @pytest.mark.parametrize("question", ABOUT_APP_QUESTIONS)
    def test_questions_about_the_app_carry_their_label_through(self, question):
        assert classify(question, generate=replying("about_app")) == ABOUT_APP

    @pytest.mark.parametrize("question", OFF_TOPIC_QUESTIONS)
    def test_off_topic_questions_carry_their_label_through(self, question):
        assert classify(question, generate=replying("off_topic")) == OFF_TOPIC
