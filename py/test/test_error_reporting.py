"""How a worker's failure is reported.

An error path that can itself fail hides every error that ever reaches
it: the report replaces the thing being reported, and the caller sees a
confusing exception from the reporting machinery instead of their own.
This module pins the three properties that keep that from happening.
"""
# pylint: disable=R0801

import asyncio
import logging
import unittest

from asynctd.task_distributor import (
    MAX_INPUT_REPR,
    MappedException,
    run_distributively,
)

logger = logging.getLogger()


def async_test(f):
    """Decorator to run async test functions."""
    def wrapper(*args, **kwargs):
        return asyncio.run(f(*args, **kwargs))
    return wrapper


class Unserializable:
    """An argument json cannot encode -- the shape that broke this.

    apcore-gen passes a ``PipelineStep`` through here; anything without
    a JSON encoding does as well.
    """

    def __repr__(self):
        return 'Unserializable()'


class Unreprable:
    """Worse: even ``repr`` raises.  User code runs in ``__repr__``."""

    def __repr__(self):
        raise RuntimeError('repr is user code and may raise')


def chunk(items):
    """Split so at least one worker runs."""
    return [items[i:i + 1] for i in range(len(items))]


@run_distributively('items', chunk, None)
async def always_fails(items):
    """Fail, having been handed whatever the caller passed.

    The payload rides INSIDE ``items`` rather than as a second
    parameter: this distributor rebuilds a worker's arguments
    positionally, and a keyword beside the mapped argument trips that
    rebuild -- which is a different bug from the one under test.
    """
    raise ValueError(f'refused {len(items)} item(s)')


class TestErrorReporting(unittest.TestCase):
    """The report must survive whatever the worker was called with."""

    @async_test
    async def test_an_unserializable_argument_still_reports(self):
        """THE REGRESSION.

        ``json.dumps`` with no ``default`` met a worker argument it could
        not encode, and the resulting TypeError replaced the worker's
        real exception -- so every failure of every kind presented as
        'Object of type X is not JSON serializable'."""
        with self.assertRaises(MappedException) as caught:
            await always_fails([Unserializable(), Unserializable()])

        # The worker's OWN failure is what the message carries.
        self.assertIn('refused', str(caught.exception))
        self.assertIn('ValueError', str(caught.exception))

    @async_test
    async def test_an_argument_whose_repr_raises_still_reports(self):
        """A descriptor that cannot be built is worse than one that
        says it could not describe something."""
        with self.assertRaises(MappedException) as caught:
            await always_fails([Unreprable()])

        self.assertIn('refused', str(caught.exception))
        self.assertIn('unreprable', str(caught.exception))

    @async_test
    async def test_the_cause_is_chained(self):
        """So Python prints the FAILING TASK's traceback rather than
        this distributor's.  Without it the real frames survive only as
        preformatted strings inside a JSON blob."""
        with self.assertRaises(MappedException) as caught:
            await always_fails([1])

        cause = caught.exception.__cause__
        self.assertIsInstance(cause, ValueError)
        assert cause is not None
        self.assertIn('refused', str(cause))

    @async_test
    async def test_descriptors_are_inspectable_not_only_printable(self):
        """Otherwise the only way to examine a failure programmatically
        is to parse JSON back out of ``str(exc)``."""
        with self.assertRaises(MappedException) as caught:
            await always_fails([1, 2])

        descriptors = caught.exception.descriptors
        self.assertTrue(descriptors)
        first = descriptors[0]
        self.assertEqual(first['function'], 'always_fails')
        self.assertIn('ValueError', first['type'])

    @async_test
    async def test_a_large_argument_is_truncated(self):
        """A descriptor is a diagnostic, not a copy of the input. An
        unbounded one embeds whatever the worker was called with into an
        error message -- a whole config file, in the case that prompted
        this."""
        with self.assertRaises(MappedException) as caught:
            await always_fails(['x' * (MAX_INPUT_REPR * 4)])

        rendered = caught.exception.descriptors[0]['function_inputs']
        shown = rendered['args'][0]
        self.assertIn('chars)', shown)
        self.assertLess(len(shown), MAX_INPUT_REPR + 100)


if __name__ == '__main__':
    unittest.main()
