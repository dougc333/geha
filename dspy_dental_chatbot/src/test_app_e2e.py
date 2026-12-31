import os

import pytest
from streamlit.testing.v1 import AppTest


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setitem(os.environ, "DSPY_MODEL", "openai/not-used")
    monkeypatch.setitem(os.environ, "DSPY_API_KEY", "not-used")
    monkeypatch.setitem(os.environ, "DENTAL_WARM_RETRIEVER", "0")
    monkeypatch.setattr("dspy_router.DspyExtractor", lambda: None)   # no model: the same answer every run
    app = AppTest.from_file("app.py", default_timeout=120).run()
    assert not app.exception and not app.error
    return app


def say(app, *answers):
    for answer in answers:
        app.chat_input(key="enrollment_input").set_value(answer).run()
        assert not app.exception
    return app.session_state.messages[-1]["content"]


def test_dallas_family_sees_the_guide_price(app):
    assert "rate code 2, $36.24 biweekly" in say(app, "1", "1", "3", "TX", "75201", "1", "2")


def test_start_over_forgets_the_new_job(app):
    assert "Which qualifying life event applies?" in say(app, "1", "I was just hired", "start over", "1", "2", "2")
