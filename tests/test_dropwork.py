"""A drop's work waits until the drag delivering it is over (dropwork)."""

from PySide6.QtCore import QCoreApplication

from mosaicplayer import dropwork


def _app():
    return QCoreApplication.instance() or QCoreApplication([])


def test_work_from_inside_the_apps_own_drag_waits_for_it_to_end():
    app = _app()
    done = []
    with dropwork.dragging():
        dropwork.later(lambda: done.append("moved"))
        app.processEvents()  # Windows' drag loop keeps the app's events going
        assert done == []  # ...but the work must not run in there
    app.processEvents()
    assert done == ["moved"]


def test_a_drop_from_another_program_runs_right_after():
    app = _app()
    done = []
    dropwork.later(lambda: done.append(1))
    assert done == []  # not inside the drop itself
    app.processEvents()
    assert done == [1]
