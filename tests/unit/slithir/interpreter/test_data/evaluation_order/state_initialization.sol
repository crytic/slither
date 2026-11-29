// State variable initialization and base constructors (solc >= 0.4.24): the legacy code
// generator initializes the state variables of the whole hierarchy before running any
// constructor; via-IR initializes each contract's variables right before its constructor
// (docs: ir-breaking-changes, "The order of state variable initialization has changed").
contract A {
    uint x;
    uint public trace;

    constructor() public {
        x = 42;
        trace = trace * 10 + 1;
    }

    function f() public view returns (uint) {
        return x;
    }

    function mark(uint id) internal returns (uint) {
        trace = trace * 10 + id;
        return id;
    }
}

contract B is A {
    uint public y = f();
    uint public z = mark(2);

    constructor() public {
        trace = trace * 10 + 3;
    }
}

contract C is B {
    uint public w = mark(4) + y;
}

// Base constructor arguments are evaluated from the most derived contract first in both
contract D is A {
    uint public seen;

    constructor(uint a) public {
        seen = a;
    }
}

contract E is D {
    uint public u = mark(5);

    constructor() D(mark(6)) public {
        trace = trace * 10 + 7;
    }
}

// When are base constructor arguments evaluated, relative to state variable initializers and
// to the constructors? Each step appends a digit to `log`.
contract Logger {
    uint public log;

    function mark(uint id) internal returns (uint) {
        log = log * 10 + id;
        return id;
    }
}

contract H is Logger {
    uint public h = mark(1);

    constructor(uint a) public {
        mark(2);
    }
}

contract G is H {
    uint public g = mark(3);

    constructor(uint a) H(mark(4)) public {
        mark(5);
    }
}

contract F is G {
    uint public f = mark(6);

    modifier logged(uint id) {
        mark(id);
        _;
    }

    constructor() G(mark(7)) logged(mark(8)) public {
        mark(9);
    }
}

