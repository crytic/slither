from slither.core.declarations import Contract
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


class Backdoor(AbstractDetector):
    """
    Detect function named backdoor
    """

    SCOPE = Scope.DERIVED_CONTRACTS
    ARGUMENT = "backdoor"  # slither will launch the detector with slither.py --mydetector
    HELP = "Function named backdoor (detector example)"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/trailofbits/slither/wiki/Adding-a-new-detector"
    WIKI_TITLE = "Backdoor example"
    WIKI_DESCRIPTION = "Plugin example"
    WIKI_EXPLOIT_SCENARIO = ".."
    WIKI_RECOMMENDATION = ".."

    def visit_contract(self, contract: Contract) -> list[Output]:
        results: list[Output] = []
        # Check if a function has 'backdoor' in its name
        for f in contract.functions:
            if "backdoor" in f.name:
                # Info to be printed
                info: DETECTOR_INFO = ["Backdoor function found in ", f, "\n"]

                # Add the result in result
                res = self.generate_result(info)

                results.append(res)
        return results
