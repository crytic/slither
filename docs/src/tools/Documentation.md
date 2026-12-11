# slither-documentation

`slither-documentation` sends undocumented Solidity functions to the OpenAI Responses API to generate `@notice` and `@dev` comments. Install the optional SDK with `pip install openai` and set `OPENAI_API_KEY`.

Run `slither-documentation Contract.sol` to generate `Contract.sol.patch`. Review the patch, then apply it with `git apply Contract.sol.patch`. To edit the source file directly, pass `--overwrite`.

The default model is `gpt-5.4-mini`. Use `--codex-model` to select another Responses API model that accepts a sampling temperature.

This tool is experimental. For an example of generated comments, see the [Solmate documentation pull request](https://github.com/montyly/solmate/pull/1).
