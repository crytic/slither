// adapted from https://github.com/crytic/slither/issues/2659
// A state variable bound to a storage reference cannot be declared constant

library StorageSlot {
    struct StringSlot {
        string value;
    }

    function getStringSlot(string storage store) internal pure returns (StringSlot storage r) {
        assembly {
            r.slot := store.slot
        }
    }
}

library ShortStrings {
    // OpenZeppelin ShortStrings.toShortStringWithFallback pattern
    function toShortStringWithFallback(string memory value, string storage store) internal returns (bytes32) {
        if (bytes(value).length < 32) {
            return bytes32(bytes(value).length);
        } else {
            StorageSlot.getStringSlot(store).value = value;
            return bytes32(type(uint256).max);
        }
    }
}

library L {
    struct S {
        string value;
    }

    event Log(string s);

    function setThroughSlot(string storage store, string memory v) internal {
        S storage s;
        assembly {
            s.slot := store.slot
        }
        s.value = v;
    }

    function append(bytes storage b) internal {
        b.push(0x01);
    }

    function length(string storage s) internal view returns (uint256) {
        return bytes(s).length;
    }

    function log(string storage s) internal {
        emit Log(s);
    }

    function named(string memory m, string storage s) internal view returns (uint256) {
        return bytes(m).length + bytes(s).length;
    }
}

contract StorageAlias {
    using ShortStrings for string;
    using L for bytes;

    bytes32 private immutable _name;

    // Bound to a storage reference: should not be reported
    string private _nameFallback;
    string private _slotAlias;
    bytes private _appended;
    bytes private _appendedThroughPointer;
    string private _forwarded;
    string private _readView;
    string private _readNonView;
    string private _pointerOnly;
    string private _returned;
    string private _modifierArg;

    // Not bound to a storage reference: should be reported
    string private _plainRead;
    string private _namedMemoryArg;

    // Known false positive: library calls with named arguments are skipped
    string private _namedStorageArg;

    modifier onlyNonEmpty(string storage s) {
        require(bytes(s).length > 0);
        _;
    }

    constructor(string memory name) {
        _name = name.toShortStringWithFallback(_nameFallback);
        L.setThroughSlot(_slotAlias, name);
    }

    function append() external {
        _appended.append();
    }

    function appendThroughPointer() external {
        bytes storage p = _appendedThroughPointer;
        L.append(p);
    }

    function forward(string memory v) external {
        _set(_forwarded, v);
    }

    function _set(string storage store, string memory v) internal {
        L.setThroughSlot(store, v);
    }

    function read() external returns (uint256) {
        L.log(_readNonView);
        return L.length(_readView);
    }

    function readPointer() external view returns (uint256) {
        string storage p = _pointerOnly;
        return bytes(p).length;
    }

    function _ref() internal view returns (string storage) {
        return _returned;
    }

    function readReturned() external view returns (uint256) {
        return bytes(_ref()).length;
    }

    function guarded() external view onlyNonEmpty(_modifierArg) {}

    function readPlain() external view returns (uint256) {
        return bytes(_plainRead).length;
    }

    function readNamed() external view returns (uint256) {
        return L.named({s: _namedStorageArg, m: _namedMemoryArg});
    }
}
