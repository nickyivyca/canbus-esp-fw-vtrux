"""Runs independent pieces of a check side by side."""

import multiprocessing as mp

JOBS = 6
_fn = None


def _call(i):
    return _fn(i)


def pmap(fn, n, jobs=JOBS):
    """[fn(0), ..., fn(n - 1)], each in a forked child of its own, at most
    `jobs` at once. What a piece changes, such as a mutant's figure, stays in
    its child. Results must pickle. One after another in this process where
    there is no fork (Windows), and inside a piece of another pmap(), so a piece
    must undo its change itself."""
    global _fn
    if (jobs < 2 or n < 2 or "fork" not in mp.get_all_start_methods()
            or mp.current_process().daemon):
        return [fn(i) for i in range(n)]
    _fn = fn
    try:
        with mp.get_context("fork").Pool(min(jobs, n), maxtasksperchild=1) as pool:
            return pool.map(_call, range(n), chunksize=1)
    finally:
        _fn = None
