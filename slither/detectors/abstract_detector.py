import re
from logging import Logger
from typing import TYPE_CHECKING, Any
from collections.abc import Callable, Sequence

from slither.analyses.manager import Analysis
from slither.core.compilation_unit import SlitherCompilationUnit, Language
from slither.core.declarations import Contract, Function
from slither.detectors.scope import Scope, visit_scope
from slither.formatters.exceptions import FormatImpossible
from slither.formatters.utils.patches import apply_patch, create_diff
from slither.utils.colors import green, yellow, red
from slither.utils.comparable_enum import ComparableEnum
from slither.utils.output import Output, SupportedOutput

if TYPE_CHECKING:
    from slither import Slither


class IncorrectDetectorInitialization(Exception):
    pass


class DetectorClassification(ComparableEnum):
    HIGH = 0
    MEDIUM = 1
    LOW = 2
    INFORMATIONAL = 3
    OPTIMIZATION = 4

    UNIMPLEMENTED = 999


classification_colors: dict[DetectorClassification, Callable[[str], str]] = {
    DetectorClassification.INFORMATIONAL: green,
    DetectorClassification.OPTIMIZATION: green,
    DetectorClassification.LOW: green,
    DetectorClassification.MEDIUM: yellow,
    DetectorClassification.HIGH: red,
}

classification_txt = {
    DetectorClassification.INFORMATIONAL: "Informational",
    DetectorClassification.OPTIMIZATION: "Optimization",
    DetectorClassification.LOW: "Low",
    DetectorClassification.MEDIUM: "Medium",
    DetectorClassification.HIGH: "High",
}


def make_solc_versions(minor: int, patch_min: int, patch_max: int) -> list[str]:
    """
    Create a list of solc version: [0.minor.patch_min .... 0.minor.patch_max]
    """
    return [f"0.{minor}.{x}" for x in range(patch_min, patch_max + 1)]


ALL_SOLC_VERSIONS_04 = make_solc_versions(4, 0, 26)
ALL_SOLC_VERSIONS_05 = make_solc_versions(5, 0, 17)
ALL_SOLC_VERSIONS_06 = make_solc_versions(6, 0, 12)
ALL_SOLC_VERSIONS_07 = make_solc_versions(7, 0, 6)
# No VERSIONS_08 as it is still in dev

DETECTOR_INFO = list[str | SupportedOutput]


class AbstractDetector:
    ARGUMENT = ""  # run the detector with slither.py --ARGUMENT
    HELP = ""  # help information
    IMPACT: DetectorClassification = DetectorClassification.UNIMPLEMENTED
    CONFIDENCE: DetectorClassification = DetectorClassification.UNIMPLEMENTED

    WIKI = ""

    WIKI_TITLE = ""
    WIKI_DESCRIPTION = ""
    WIKI_EXPLOIT_SCENARIO = ""
    WIKI_RECOMMENDATION = ""

    STANDARD_JSON = True

    # list of vulnerable solc versions as strings (e.g. ["0.4.25", "0.5.0"])
    # If the detector is meant to run on all versions, use None
    VULNERABLE_SOLC_VERSIONS: list[str] | None = None
    # If the detector is meant to run on all languages, use None
    # Otherwise, use `solidity` or `vyper`
    LANGUAGE: str | None = None

    # The analyses the detector uses (slither.analyses.manager): they run before it, timed
    # apart. One left out still runs, on first use.
    ANALYSES: tuple[Analysis[Any], ...] = ()

    # What the detector visits (slither.detectors.scope), shared with the other detectors
    # of that scope; None: the detector iterates in _detect
    SCOPE: Scope | None = None

    def __init__(
        self,
        compilation_unit: SlitherCompilationUnit,
        slither: "Slither",
        logger: Logger,
    ) -> None:
        self.compilation_unit: SlitherCompilationUnit = compilation_unit
        self.contracts: list[Contract] = compilation_unit.contracts
        self.slither: Slither = slither
        self.logger = logger
        # The results of the visits of SCOPE, when the traversal shared with other detectors
        # already ran them (Slither.run_detectors)
        self._visited: list[Output] | None = None

        if self.SCOPE is None and type(self)._detect.__qualname__ == "AbstractDetector._detect":
            raise IncorrectDetectorInitialization(
                f"{self.__class__.__name__} needs a SCOPE and its visit method, or _detect"
            )

        if not self.HELP:
            raise IncorrectDetectorInitialization(
                f"HELP is not initialized {self.__class__.__name__}"
            )

        if not self.ARGUMENT:
            raise IncorrectDetectorInitialization(
                f"ARGUMENT is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI:
            raise IncorrectDetectorInitialization(
                f"WIKI is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI_TITLE:
            raise IncorrectDetectorInitialization(
                f"WIKI_TITLE is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI_DESCRIPTION:
            raise IncorrectDetectorInitialization(
                f"WIKI_DESCRIPTION is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI_EXPLOIT_SCENARIO and self.IMPACT not in [
            DetectorClassification.INFORMATIONAL,
            DetectorClassification.OPTIMIZATION,
        ]:
            raise IncorrectDetectorInitialization(
                f"WIKI_EXPLOIT_SCENARIO is not initialized {self.__class__.__name__}"
            )

        if not self.WIKI_RECOMMENDATION:
            raise IncorrectDetectorInitialization(
                f"WIKI_RECOMMENDATION is not initialized {self.__class__.__name__}"
            )

        if self.VULNERABLE_SOLC_VERSIONS is not None and not self.VULNERABLE_SOLC_VERSIONS:
            raise IncorrectDetectorInitialization(
                f"VULNERABLE_SOLC_VERSIONS should not be an empty list {self.__class__.__name__}"
            )

        if self.LANGUAGE is not None and self.LANGUAGE not in [
            Language.SOLIDITY.value,
            Language.VYPER.value,
        ]:
            raise IncorrectDetectorInitialization(
                f"LANGUAGE should not be either 'solidity' or 'vyper' {self.__class__.__name__}"
            )

        if re.match("^[a-zA-Z0-9_-]*$", self.ARGUMENT) is None:
            raise IncorrectDetectorInitialization(
                f"ARGUMENT has illegal character {self.__class__.__name__}"
            )

        if self.IMPACT not in [
            DetectorClassification.LOW,
            DetectorClassification.MEDIUM,
            DetectorClassification.HIGH,
            DetectorClassification.INFORMATIONAL,
            DetectorClassification.OPTIMIZATION,
        ]:
            raise IncorrectDetectorInitialization(
                f"IMPACT is not initialized {self.__class__.__name__}"
            )

        if self.CONFIDENCE not in [
            DetectorClassification.LOW,
            DetectorClassification.MEDIUM,
            DetectorClassification.HIGH,
            DetectorClassification.INFORMATIONAL,
            DetectorClassification.OPTIMIZATION,
        ]:
            raise IncorrectDetectorInitialization(
                f"CONFIDENCE is not initialized {self.__class__.__name__}"
            )

    def _log(self, info: str) -> None:
        if self.logger:
            self.logger.info(self.color(info))

    def _is_applicable_detector(self) -> bool:
        if self.VULNERABLE_SOLC_VERSIONS is not None and len(self.VULNERABLE_SOLC_VERSIONS) > 0:
            return (
                self.compilation_unit.is_solidity
                and self.compilation_unit.solc_version in self.VULNERABLE_SOLC_VERSIONS
            )
        if self.LANGUAGE is not None and self.LANGUAGE != "":
            return self.compilation_unit.language.value == self.LANGUAGE
        return True

    def _detect(self) -> list[Output]:
        """The results of the detector: by default, of its visits of SCOPE"""
        assert self.SCOPE is not None
        visited, self._visited = self._visited, None
        if visited is not None:
            return visited
        return visit_scope(self, self.SCOPE)

    def visit_contract(self, contract: Contract) -> list[Output]:
        """The results on one contract (SCOPE: CONTRACTS or DERIVED_CONTRACTS)"""
        raise NotImplementedError(f"{self.__class__.__name__} does not visit contracts")

    def visit_function(self, function: Function) -> list[Output]:
        """The results on one function or modifier declaration (SCOPE: FUNCTION_DECLARATIONS)"""
        raise NotImplementedError(f"{self.__class__.__name__} does not visit functions")

    def visit_reachable_function(self, contract: Contract, function: Function) -> list[Output]:
        """The results on one function or modifier of a most-derived contract, inherited ones
        included (SCOPE: REACHABLE_FUNCTIONS)"""
        raise NotImplementedError(f"{self.__class__.__name__} does not visit reachable functions")

    def require_analyses(self) -> None:
        """Compute the analyses the detector declares (ANALYSES)"""
        for analysis in self.ANALYSES:
            self.compilation_unit.analyses.get(analysis)

    def detect(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        # check solc version
        if not self._is_applicable_detector():
            return results

        # only keep valid result, and remove duplicate
        # Keep only dictionaries
        for r in [output.data for output in self._detect()]:
            if self.compilation_unit.core.valid_result(r) and r not in results:
                results.append(r)
        if results and self.logger:
            self._log_result(results)
        if self.compilation_unit.core.generate_patches:
            for result in results:
                try:
                    self._format(self.compilation_unit, result)
                    if "patches" not in result:
                        continue
                    result["patches_diff"] = {}
                    for file in result["patches"]:
                        original_txt = self.compilation_unit.core.source_code[file].encode("utf8")
                        patched_txt = original_txt
                        offset = 0
                        patches = result["patches"][file]
                        patches.sort(key=lambda x: x["start"])
                        if not all(
                            patches[i]["end"] <= patches[i + 1]["end"]
                            for i in range(len(patches) - 1)
                        ):
                            self._log(
                                f"Impossible to generate patch; patches collisions: {patches}"
                            )
                            continue
                        for patch in patches:
                            patched_txt, offset = apply_patch(patched_txt, patch, offset)
                        diff = create_diff(self.compilation_unit, original_txt, patched_txt, file)
                        if not diff:
                            self._log(f"Impossible to generate patch; empty {result}")
                        else:
                            result["patches_diff"][file] = diff

                except FormatImpossible as exception:
                    self._log(f"\nImpossible to patch:\n\t{result['description']}\t{exception}")

        if results and self.slither.triage_mode:
            while True:
                indexes = input(
                    f'Results to hide during next runs: "0,1,...,{len(results)}" or "All" (enter to not hide results):\n'
                )
                if indexes == "All":
                    self.slither.save_results_to_hide(results)
                    return []
                if indexes == "":
                    return results
                if indexes.startswith("["):
                    indexes = indexes[1:]
                if indexes.endswith("]"):
                    indexes = indexes[:-1]
                try:
                    indexes_converted = [int(i) for i in indexes.split(",")]
                    self.slither.save_results_to_hide(
                        [r for (idx, r) in enumerate(results) if idx in indexes_converted]
                    )
                    return [r for (idx, r) in enumerate(results) if idx not in indexes_converted]
                except ValueError:
                    self.logger.error(yellow("Malformed input. Example of valid input: 0,1,2,3"))
        results = sorted(results, key=lambda x: x["id"])

        return results

    @property
    def color(self) -> Callable[[str], str]:
        return classification_colors[self.IMPACT]

    def generate_result(
        self,
        info: str | Sequence[str | SupportedOutput],
        additional_fields: dict[str, Any] | None = None,
    ) -> Output:
        output = Output(
            info if isinstance(info, str) else list(info),
            additional_fields,
            standard_format=self.STANDARD_JSON,
            markdown_root=self.slither.markdown_root,
        )

        output.data["check"] = self.ARGUMENT
        output.data["impact"] = classification_txt[self.IMPACT]
        output.data["confidence"] = classification_txt[self.CONFIDENCE]
        output.data["reference"] = self.WIKI

        return output

    @staticmethod
    def _format(_compilation_unit: SlitherCompilationUnit, _result: dict[str, Any], /) -> None:
        """Implement format"""
        return

    def _log_result(self, results: list[dict[str, Any]]) -> None:
        info = "\n"
        info += f"Detector: {self.ARGUMENT}\n"
        for idx, result in enumerate(results):
            if self.slither.triage_mode:
                info += f"{idx}: "
            info += result["description"]
        info += f"Reference: {self.WIKI}"
        self._log(info)
