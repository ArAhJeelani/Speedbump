"""Drive the real tkinter window without a human: set fields, press buttons, read tables.

Needs a display. CI provides one with xvfb; the tests are skipped only if Tk itself
cannot start (no display at all), never because an assertion failed.

One Tk root is shared by the whole module and each test gets a fresh Toplevel window,
because creating many Tk() roots in one process is unreliable on Windows.
"""

import tkinter as tk
from collections.abc import Iterator

import pytest

from speedbump.gui import App


@pytest.fixture(scope="module")
def root() -> Iterator[tk.Tk]:
    try:
        tk_root = tk.Tk()
    except tk.TclError as err:
        pytest.skip(f"no display available for Tk: {err}")
    tk_root.withdraw()
    yield tk_root
    tk_root.destroy()


@pytest.fixture
def app(root: tk.Tk) -> Iterator[App]:
    window = tk.Toplevel(root)
    window.withdraw()
    yield App(window)
    window.destroy()


def rows(tree: tk.Misc) -> list[tuple[str, ...]]:
    assert hasattr(tree, "get_children")
    return [tuple(str(v) for v in tree.item(i, "values")) for i in tree.get_children()]


def test_submit_limit_orders_shows_ladder_trades_and_resting(app: App) -> None:
    app.trader.set("Alice")
    app.side.set("sell")
    app.quantity.set("60")
    app.price.set("100.00")
    app.submit()
    app.trader.set("Dave")
    app.side.set("buy")
    app.quantity.set("100")
    app.submit()

    assert rows(app.trades) == [("60", "$100.00", "Dave", "Alice", "buy")]
    assert rows(app.resting) == [("2", "Dave", "buy", "$100.00", "40")]
    assert ("40", "$100.00", "") in rows(app.ladder)


def test_invalid_input_shows_rejection_and_changes_nothing(app: App) -> None:
    app.price.set("abc")
    app.submit()
    assert app.status.get().startswith("Rejected:")
    app.price.set("100")
    app.quantity.set("0")
    app.submit()
    assert "quantity" in app.status.get()
    assert rows(app.resting) == []


def test_market_order_disables_price_and_fills(app: App) -> None:
    app.side.set("sell")
    app.submit()  # rests 100 @ $100.00
    app.kind.set("market")
    app._kind_changed()
    assert str(app.price_entry.cget("state")) == "disabled"
    app.side.set("buy")
    app.quantity.set("30")
    app.submit()
    assert rows(app.trades)[0][:2] == ("30", "$100.00")


def test_cancel_selected(app: App) -> None:
    app.submit()
    (item,) = app.resting.get_children()
    app.resting.selection_set(item)
    app.cancel_selected()
    assert rows(app.resting) == []
    assert app.status.get().endswith("cancelled 100")


def test_load_and_step_flow_then_reset(app: App) -> None:
    app.seed.set("42")
    app.n_orders.set("20")
    app.load_flow()
    for _ in range(10):
        assert app.step()
    assert app.session.stats.limit_orders + app.session.stats.market_orders > 0
    app.reset()
    assert rows(app.resting) == [] and rows(app.trades) == []
    assert not app.step()  # nothing queued after reset


def test_play_runs_to_end_and_stops(app: App) -> None:
    app.n_orders.set("15")
    app.load_flow()
    app.delay_ms.set(10)
    app.toggle_play()
    for _ in range(500):  # pump Tk's event loop until playback finishes
        if not app.playing:
            break
        app.root.after(20)
        app.root.update()
    assert not app.playing
    assert not app.session.pending
