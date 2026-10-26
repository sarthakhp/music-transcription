from api.workers.stall_watchdog import StallTracker


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_unchanged_progress_stalls_only_after_the_limit():
    clock = FakeClock()
    tracker = StallTracker(900, clock)
    assert not tracker.is_stalled("j", ("processing", "separation", 20, 5))
    clock.now = 899
    assert not tracker.is_stalled("j", ("processing", "separation", 20, 5))
    clock.now = 900
    assert tracker.is_stalled("j", ("processing", "separation", 20, 5))


def test_any_change_resets_the_timer():
    clock = FakeClock()
    tracker = StallTracker(900, clock)
    tracker.is_stalled("j", ("processing", "separation", 20, 5))
    clock.now = 800
    assert not tracker.is_stalled("j", ("processing", "separation", 20, 6))
    clock.now = 1600
    assert not tracker.is_stalled("j", ("processing", "separation", 20, 6))
    clock.now = 1700
    assert tracker.is_stalled("j", ("processing", "separation", 20, 6))


def test_jobs_are_tracked_separately_and_can_be_forgotten():
    clock = FakeClock()
    tracker = StallTracker(10, clock)
    tracker.is_stalled("a", (1,))
    clock.now = 20
    assert not tracker.is_stalled("b", (1,))
    assert tracker.is_stalled("a", (1,))
    tracker.forget("a")
    assert not tracker.is_stalled("a", (1,))
