// solc 0.5.0
// test_shadow_local
contract ShadowLocal {
 // this require solidity 0.5
function shadowing_local() internal{
    uint local = 0;
    {
        uint local = 1;
        {
            uint local = 2;
        }
    }
}
}
