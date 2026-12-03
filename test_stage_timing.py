from api.utils import stage_timing


def test_enter_closes_previous_stage():
    t = stage_timing.enter(None, "download")
    assert t["download"]["seconds"] is None
    t = stage_timing.enter(t, "separation")
    assert t["download"]["seconds"] is not None
    assert t["separation"]["seconds"] is None


def test_close_finishes_running_stage():
    t = stage_timing.close(stage_timing.enter(None, "chords"))
    assert t["chords"]["seconds"] >= 0
