contract Created {}

contract Creator {
    function create() public {
        new Created();
    }

    function noop() public {}
}
