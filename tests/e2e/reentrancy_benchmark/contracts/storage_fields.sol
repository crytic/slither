// Struct fields are distinct slots: bumpA() reads and writes a, bumpB() reads a but writes b
// @benchmark-solc 0.8.28
// @benchmark-class storage-paths
// @benchmark-expect reentrancy-no-eth Config.bumpA settings
pragma solidity 0.8.28;

interface IHook {
    function hook() external;
}

contract Config {
    struct Settings {
        uint256 a;
        uint256 b;
    }

    Settings settings;
    IHook hook;

    function bumpA() external {
        uint256 a = settings.a;
        hook.hook();
        settings.a = a + 1;
    }

    function bumpB() external {
        uint256 a = settings.a;
        hook.hook();
        settings.b = a + 1;
    }
}
