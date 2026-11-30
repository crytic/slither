// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

type Amount is uint256;

enum Flag {
    A,
    B
}

interface IThing {}

// crytic/slither#3064: fields of the same type are each unrolled
struct Pair {
    Amount a;
    Amount b;
}

struct PairE {
    Flag a;
    Flag b;
}

struct PairC {
    IThing a;
    IThing b;
}

struct Inner {
    uint8 x;
    uint8 y;
}

struct Twice {
    Inner first;
    Inner[] rest;
    Inner[2] pair;
}

struct Node {
    uint256 v;
    Node[] kids;
}

contract Signatures {
    error EAlias(Pair p);
    error EEnum(Flag f, PairE p);
    error EContract(IThing t, Twice tw);
    error EAmount(Amount a);

    function fAlias(Pair calldata p) external pure {}

    function fEnum(PairE calldata p) external pure {}

    function fContract(PairC calldata p) external pure {}

    function fNested(Twice calldata t, Inner calldata i) external pure {}

    function fSiblings(Pair calldata p, Pair[] calldata ps) external pure {}

    function fNode(Node memory n) internal pure {}
}
