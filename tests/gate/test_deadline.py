import contextvars
import threading
import time
import unittest

from gate._load import gate

D = gate('deadline')
SESSION = contextvars.ContextVar('session', default='')


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.addCleanup(lambda: [t.join(1) for t in list(D._abandoned)])

    def test_stalled_work_does_not_hold_the_hook(self):
        started = time.monotonic()
        result = D.run(lambda: self.release.wait(30), 0.3)
        self.assertIs(result, D.LATE)
        self.assertLess(time.monotonic() - started, 0.3 + 0.25)

    def test_abandoned_worker_cap_skips_recognition(self):
        for _ in range(D.MAX_ABANDONED):
            D.run(lambda: self.release.wait(30), 0.05)
        started = time.monotonic()
        self.assertIs(D.run(lambda: 'never', 1.0), D.SKIPPED)
        self.assertLess(time.monotonic() - started, 0.1)
        self.release.set()
        time.sleep(0.1)
        self.assertEqual(D.run(lambda: 'back', 1.0), 'back')

    def test_worker_sees_the_callers_context(self):
        token = SESSION.set('session-42')
        try:
            self.assertEqual(D.run(SESSION.get, 1.0), 'session-42')
        finally:
            SESSION.reset(token)

    def test_errors_propagate(self):
        def broken():
            raise ValueError('boom')
        with self.assertRaises(ValueError):
            D.run(broken, 1.0)


if __name__ == '__main__':
    unittest.main()
