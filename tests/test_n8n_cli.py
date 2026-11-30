from __future__ import annotations

import pytest

from jarvis import n8n_cli
from jarvis.config import JarvisConfig
from tests.fakes import FakePlatform


def test_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert n8n_cli.list_workflows(JarvisConfig()) == 0
    assert "No n8n workflows set up" in capsys.readouterr().out
    config = JarvisConfig.model_validate(
        {
            "n8n": {
                "workflows": [{"name": "Post to Slack", "webhook": "slack", "description": "posts"}]
            }
        }
    )
    n8n_cli.list_workflows(config)
    out = capsys.readouterr().out
    assert (
        "n8n at http://127.0.0.1:5678" in out and "Post to Slack" in out and "/webhook/slack" in out
    )


def test_token_is_asked_for_and_kept_in_the_keychain(capsys: pytest.CaptureFixture[str]) -> None:
    platform = FakePlatform()
    prompts: list[str] = []

    def read_secret(prompt: str) -> str:
        prompts.append(prompt)
        return "tok_123\n"

    assert n8n_cli.token(platform, delete=False, read_secret=read_secret) == 0
    assert prompts == ["n8n token (not shown): "]
    assert platform.keychain.values == {"n8n-token": "tok_123"}
    assert "tok_123" not in capsys.readouterr().out  # never echoed
    assert n8n_cli.token(platform, delete=True) == 0
    assert platform.keychain.values == {}
    assert n8n_cli.token(platform, delete=False, read_secret=lambda _p: "") == 1
