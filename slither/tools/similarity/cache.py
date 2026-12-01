import sys
from typing import Any

try:
    import numpy as np
except ImportError:
    print("ERROR: in order to use slither-simil, you need to install numpy")
    print("$ pip3 install numpy --user\n")
    sys.exit(-1)


# A cache entry: (filename, contract name, function name) -> encoded vector
CacheKey = tuple[str, str, str]


def load_cache(infile: str, nsamples: int | None = None) -> dict[CacheKey, Any]:
    cache: dict[CacheKey, Any] = {}
    with np.load(infile, allow_pickle=True) as data:
        array = data["arr_0"][0]
        for i, (x, y) in enumerate(array):
            cache[x] = y
            if i == nsamples:
                break

    return cache


def save_cache(cache: list[tuple[CacheKey, Any]], outfile: str) -> None:
    np.savez(outfile, [np.array(cache)])
