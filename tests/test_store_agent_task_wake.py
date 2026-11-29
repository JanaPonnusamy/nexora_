"""The sync loop's between-cycle wait wakes early when HO queues a task."""
import unittest

from store_agent.services import task_wake


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class _Session:
    def __init__(self, answers):
        self.answers = answers
        self.urls = []

    def get(self, url, timeout):
        self.urls.append(url)
        answer = self.answers.get(url.rsplit("/", 1)[-1])
        if isinstance(answer, Exception):
            raise answer
        return answer or _Resp(200, [])


class WaitForTaskTest(unittest.TestCase):
    def test_returns_early_with_store_that_has_a_pending_task(self):
        clock = _Clock()
        calls = []

        def checker(url, ids, session=None):
            calls.append((clock.now, url, ids))
            return ["S2"] if clock.now >= 12 else []

        found = task_wake.wait_for_task(
            lambda: "http://ho", lambda: ["S1", "S2"], 60,
            check_every=4, sleep=clock.sleep, clock=clock, checker=checker,
        )
        self.assertEqual(found, ["S2"])
        self.assertEqual(clock.now, 12)  # woke on the 3rd check, not after 60s
        self.assertEqual(calls[0][1:], ("http://ho", ["S1", "S2"]))

    def test_times_out_after_max_wait_when_nothing_is_pending(self):
        clock = _Clock()
        found = task_wake.wait_for_task(
            lambda: "http://ho", lambda: ["S1"], 10,
            check_every=4, sleep=clock.sleep, clock=clock,
            checker=lambda *a, **k: [],
        )
        self.assertEqual(found, [])
        self.assertEqual(clock.now, 10)

    def test_checker_errors_never_escape(self):
        clock = _Clock()

        def boom(*a, **k):
            raise RuntimeError("HO down")

        found = task_wake.wait_for_task(
            lambda: "http://ho", lambda: ["S1"], 8,
            check_every=4, sleep=clock.sleep, clock=clock, checker=boom,
        )
        self.assertEqual(found, [])


class PendingStoreIdsTest(unittest.TestCase):
    def test_reports_only_stores_with_pending_rows_and_survives_errors(self):
        session = _Session({
            "A": _Resp(200, [{"execution_id": "x"}]),
            "B": _Resp(200, []),
            "C": ConnectionError("unreachable"),
            "D": _Resp(500, [{"x": 1}]),
        })
        found = task_wake.pending_store_ids("http://ho/", ["A", "B", "C", "D"], session=session)
        self.assertEqual(found, ["A"])
        self.assertEqual(session.urls[0], "http://ho/api/sync/tasks/pending/A")


if __name__ == "__main__":
    unittest.main()
