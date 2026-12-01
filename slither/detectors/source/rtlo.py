import re

from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
)
from slither.utils.output import Output


# The Unicode bidirectional formatting characters ("Trojan Source", CVE-2021-42574)
BIDI_CHARACTERS = {
    "\u202a": "left-to-right-embedding",
    "\u202b": "right-to-left-embedding",
    "\u202c": "pop-directional-formatting",
    "\u202d": "left-to-right-override",
    "\u202e": "right-to-left-override",
    "\u2066": "left-to-right-isolate",
    "\u2067": "right-to-left-isolate",
    "\u2068": "first-strong-isolate",
    "\u2069": "pop-directional-isolate",
}


class RightToLeftOverride(AbstractDetector):
    """
    Detect the usage of a Unicode bidirectional control character, such as the
    Right-To-Left-Override (U+202E)
    """

    ARGUMENT = "rtlo"
    HELP = "Unicode bidirectional control character is used"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#right-to-left-override-character"
    WIKI_TITLE = "Right-to-Left-Override character"
    WIKI_DESCRIPTION = (
        "An attacker can manipulate the logic of the contract by using a right-to-left-override "
        "character (`U+202E`) or another Unicode bidirectional control character (`U+202A`-`U+202D`, "
        "`U+2066`-`U+2069`): the source is displayed in a different order than the compiler reads it."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Token
{

    address payable o; // owner
    mapping(address => uint) tokens;

    function withdraw() external returns(uint)
    {
        uint amount = tokens[msg.sender];
        address payable d = msg.sender;
        tokens[msg.sender] = 0;
        _withdraw(/*owner‮/*noitanitsed*/ d, o/*‭
		        /*value */, amount);
    }

    function _withdraw(address payable fee_receiver, address payable destination, uint value) internal
    {
		fee_receiver.transfer(1);
		destination.transfer(value);
    }
}
```

`Token` uses the right-to-left-override character when calling `_withdraw`. As a result, the fee is incorrectly sent to `msg.sender`, and the token balance is sent to the owner.

"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Special control characters must not be allowed."

    STANDARD_JSON = False

    def _detect(self) -> list[Output]:
        results = []
        pattern = re.compile("|".join(BIDI_CHARACTERS).encode())

        for filename, source in self.slither.source_code.items():
            source_encoded = source.encode("utf8")
            start_index = 0

            while True:
                found = pattern.search(source_encoded, start_index)
                if found is None:
                    break
                idx = found.start()
                character = found.group()
                name = BIDI_CHARACTERS[character.decode("utf8")]

                relative = self.compilation_unit.crytic_compile.filename_lookup(filename).relative
                info = f"{relative} contains a unicode {name} character at byte offset {idx}:\n"

                # The rest of the line, from the previous character found in it
                line_start = max(source_encoded.rfind(b"\n", 0, idx) + 1, start_index)
                line_end = source_encoded.find(b"\n", idx)
                if line_end == -1:
                    line_end = len(source_encoded)
                info += f"\t- {source_encoded[line_start:line_end]}\n"
                res = self.generate_result(info)
                res.add_other(
                    "rtlo-character",
                    (filename, idx, len(character)),
                    self.compilation_unit,
                )
                results.append(res)

                start_index = idx + 1

        return results
