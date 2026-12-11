# slither-documentation

`slither-documentation` sends Solidity functions to the OpenAI Responses API to generate NatSpec comments. Install the optional SDK with `pip install openai` and set `OPENAI_API_KEY` before running the tool.

Run `slither-documentation Contract.sol` to write a patch beside the source file. The default model is `gpt-5.4-mini`. Use `--codex-model` to select another Responses API model that accepts a sampling temperature.

This tool is experimental. See [solmate documentation](https://github.com/montyly/solmate/pull/1) for an example of usage.
