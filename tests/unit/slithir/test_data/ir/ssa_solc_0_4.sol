// solc 0.4.0
// test_initial_version_exists_for_locals: In solidity you can write statements such as
contract InitialVersionExistsForLocals {
    function func() internal {
        uint a = a + 1;
    }
}

// test_initial_version_exists_for_state_variables: In solidity you can write statements such as
contract InitialVersionExistsForStateVariables {
    uint a = a + 1;
}

// test_return_local_before_assign
// this require solidity < 0.5
// a variable can be returned before declared. Ensure it can be
// handled by Slither.
contract ReturnLocalBeforeAssign {
function local(bool my_bool) internal returns(uint){
    if(my_bool){
        return a_local;
    }

    uint a_local = 10;
}
}
