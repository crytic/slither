# Usage

- [How to run Slither](#how-to-run-slither)
  - [Foundry/hardhat](#foundryhardhat)
  - [solc](#solc)
  - [Etherscan](#etherscan)
  - [Vyper](#vyper)
  - [SlithIR text](#slithir-text)
- [Detector selection](#detector-selection)
- [Printer selection](#printer-selection)
- [Data dependency analysis](#data-dependency-analysis)
- [Path filtering](#path-filtering)
- [Suppressing findings](#suppressing-findings)
- [Triage mode](#triage-mode)
- [Configuration File](#configuration-file)

## How to run Slither

All the [`crytic-compile`](https://github.com/crytic/crytic-compile/wiki/Configuration) options are available through Slither.

### Foundry/hardhat

To run Slither on a Foundry/hardhat directory:

```sh
slither .
```

### solc

To run Slither from a Solidity file:

```sh
slither file.sol
```

### solc JSON

A `.json` target that solc reads or writes is analyzed directly:

- standard JSON input (`solc --standard-json` input, with `language` and `sources`) is compiled
  with it, in the current directory; its output selection must include `evm.bytecode` and
  `evm.deployedBytecode`;
- solc's output is loaded without compiling: standard JSON output (only the `ast` selection is
  needed), `solc --combined-json ast,...` output, or a Hardhat/Foundry build-info. The sources
  must be readable at the paths the ASTs name, relative to the JSON file's directory
  (`--solc-working-dir` otherwise). The solc version is the build-info's, the combined JSON's or
  a contract's metadata's, else `--solc`'s.

```sh
slither out.json
slither-read-storage out.json --contract-name A
```

### Etherscan

To run Slither from a contract hosted on Etherscan, run

```sh
slither 0x7F37f78cBD74481E593F9C737776F7113d76B315
```

We recommend installing [solc-select](https://github.com/crytic/solc-select/) so Slither can switch to the expected solc version automatically.

### Vyper

To run Slither on a Vyper contract (`.vy`), install the Vyper compiler (`pip install vyper`) and run

```sh
slither contract.vy
```

Slither requires Vyper >= 0.4.0: the frontend reads the typed AST and the module system of Vyper
0.4. The `vyper` executable must be on the `PATH`. Slither 0.11.6 is the last release that
analyzes Vyper 0.3.x contracts.

### SlithIR text

Slither can analyze a [SlithIR text file](./api/SlithIR-text.md) (`.slithir`) without a
compiler. All detectors and printers run on it:

```sh
slither contract.slithir
```

### Detector selection

Slither runs all its detectors by default.

To run only selected detectors, use `--detect detector1,detector2`. For example:

```sh
slither file.sol --detect arbitrary-send,pragma
```

To exclude detectors, use `--exclude detector1,detector2`. For example:

```sh
slither file.sol --exclude naming-convention,unused-state,suicidal
```

To exclude detectors with an informational or low severity, use `--exclude-informational` or `--exclude-low`.

`--list-detectors` lists [available detectors](https://github.com/crytic/slither/wiki/Detector-Documentation).

### Printer selection

By default, no printers are run.

To run selected printers, use `--print printer1,printer2`. For example:

```sh
slither file.sol --print inheritance-graph
```

`--list-printers` lists [available printers](https://github.com/crytic/slither/wiki/Printer-Documentation).

### Data dependency analysis

The data dependency analysis that detectors and printers use is context- and field-sensitive: the
callers of an internal function don't share dependencies, and struct fields, array elements and
mapping entries are tracked apart. `--context-insensitive-data-dependency` selects the previous
analysis, which is faster and less precise. See [Data dependency](./api/Data-dependency.md).

### Path filtering

`--filter-paths regex1,regex2` drops every result that has an element (a contract, function,
variable or statement it reports) in a file whose absolute path matches one of the
[Python regular expressions](https://docs.python.org/3/library/re.html). Leading `./`, `../`
and `/` are stripped from each expression; a trailing `/` is kept, so `test/` matches a
directory named `test` and not `test_utils/`.

`--include-paths regex1,regex2` does the opposite: it keeps only the results with an element in
a matching file. When both are given, `--include-paths` wins and `--filter-paths` is ignored.

`--exclude-dependencies` drops the results all of whose elements are in dependencies (as
crytic-compile classifies files, e.g. `lib/` with Foundry or `node_modules/`).

`--diff REF` keeps only the results with an element on a line changed since the git revision
`REF` (`git diff REF` in the current directory, uncommitted changes included; untracked files are
not part of it), e.g. `slither . --diff origin/main` in a pull request. In Python, `diff="REF"`, or
`slither.result_filter.diff_lines`, a set of line numbers per absolute path.

Examples:

```sh
slither . --filter-paths "openzeppelin"
```

Drop the results related to openzeppelin.

```bash
slither . --filter-paths "SafeMath.sol|ConvertLib.sol"
```

Drop the results related to the file `SafeMath.sol` or `ConvertLib.sol`.

A result reported in a contract that inherits the code (for example an unused state variable of
`src/Vault.sol`, reported "in `VaultTest`" of `test/VaultTest.sol`) has an element in both
files, so `--filter-paths test/` drops it.

In Python, `Slither(target, filter_paths=[...], include_paths=[...], exclude_dependencies=True)`
sets the same filters, and `slither.result_filter.drop_reason(result)` says why a result is
dropped (`slither.core.filtering`).

### Suppressing findings

Slither offers several ways to suppress results:

- By adding `//slither-disable-next-line DETECTOR_NAME` before the issue
- By adding `// slither-disable-start [detector] ... // slither-disable-end [detector]` around the code to disable the detector on a large section
- Both also work as block comments: `/* slither-disable-next-line DETECTOR_NAME */`

`--warn-unused-ignores` lists the comments that suppressed nothing, in the files whose results can
be kept: a comment in a file `--filter-paths` drops is not listed, and a comment that suppressed a
result a path filter dropped counts as used.

- By adding `@custom:security non-reentrant` before the variable declaration will indicate to Slither that the external calls from this variable are non-reentrant
- By running the triage mode (see below)

### Triage mode

`--triage-mode` runs Slither in its triage mode. For every finding, Slither will ask if the result should be shown for the next run. Results are saved in `slither.db.json`.

Examples:

```sh
slither . --triage-mode
[...]
0: C.destination (test.sol#3) is never initialized. It is used in:
 - f (test.sol#5-7)
Reference: https://github.com/trailofbits/slither/wiki/Vulnerabilities-Description#uninitialized-state-variables
Results to hide during next runs: "0,1,..." or "All" (enter to not hide results):  0
[...]
```

The second run of Slither will hide the above result.

`slither.db.json` holds no absolute paths, and identifies a result by its detector and the type,
name, parent and relative file of its elements (`triage_key`), so a hidden result stays hidden
when edits move its lines or the project moves. Databases written by earlier versions still work.

To show the hidden results again, delete `slither.db.json`.

### Configuration File

Some options can be set through a json configuration file. By default, `slither.config.json` is used if present, with `slither.conf.json` accepted as an alternative (it can be changed through `--config-file file.config.json`).

Options passed via the CLI have priority over options set in the configuration file.

The following flags are supported:

```sh
{
    "detectors_to_run": "all",
    "printers_to_run": None,
    "detectors_to_exclude": None,
    "detectors_to_include": None,
    "exclude_dependencies": False,
    "exclude_informational": False,
    "exclude_optimization": False,
    "exclude_low": False,
    "exclude_medium": False,
    "exclude_high": False,
    "fail_on": FailOnLevel.PEDANTIC,
    "json": None,
    "sarif": None,
    "disable_color": False,
    "filter_paths": None,
    "include_paths": None,
    "generate_patches": False,
    "skip_assembly": False,
    "legacy_ast": False,
    "context_insensitive_data_dependency": False,
    "zip": None,
    "zip_type": "lzma",
    "show_ignored_findings": False,
    "sarif_input": "export.sarif",
    "sarif_triage": "export.sarif.sarifexplorer",
    "triage_database": "slither.db.json",
}
```

For flags related to the compilation, see the [`crytic-compile` configuration](https://github.com/crytic/crytic-compile/blob/master/crytic_compile/cryticparser/defaults.py)
