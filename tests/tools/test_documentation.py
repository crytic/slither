import json
import sys
from functools import partial

import pytest

from slither.tools.documentation.__main__ import main


def test_generate_natspec(tmp_path, monkeypatch, solc_binary_path):
    openai = pytest.importorskip("openai")
    import httpx2

    function = "function read() external pure returns (uint256) { return 42; }"
    source = tmp_path / "Example.sol"
    source.write_text(f"pragma solidity ^0.8.0;\ncontract Example {{\n    {function}\n}}\n")
    requests = []

    def respond(request):
        assert request.url.path == "/v1/responses"
        assert request.headers["OpenAI-Organization"] == "org-test"
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            status, text = "incomplete", "/** @notice Truncated"
        else:
            status, text = "completed", "/**\n * @notice Returns the answer.\n */"
        return httpx2.Response(
            200,
            json={
                "id": "resp_test",
                "object": "response",
                "status": status,
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": text, "annotations": []}],
                    }
                ],
            },
        )

    http_client = httpx2.Client(transport=httpx2.MockTransport(respond))
    monkeypatch.setattr(openai, "OpenAI", partial(openai.OpenAI, http_client=http_client))
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "slither-documentation",
            str(source),
            "--solc",
            solc_binary_path("0.8.10"),
            "--include-tests",
            "--retry",
            "2",
            "--force-answer-parsing",
            "--codex-temperature",
            "0.2",
            "--codex-max-tokens",
            "120",
            "--codex-organization",
            "org-test",
        ],
    )
    main()

    assert [payload["temperature"] for payload in requests] == pytest.approx([0.2, 0.3])
    for payload in requests:
        assert payload["model"] == "gpt-5.4-mini"
        assert payload["input"] == function
        assert payload["max_output_tokens"] == 120
        assert payload["store"] is False
    patch = source.with_suffix(".sol.patch").read_text()
    assert "+    /**\n+     * @notice Returns the answer.\n+     */" in patch
    assert "Truncated" not in patch
    assert "@notice" not in source.read_text()
