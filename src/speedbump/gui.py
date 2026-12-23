"""Desktop interface built with tkinter (part of the standard library).

All trading logic lives in Session; this file only builds widgets, forwards clicks,
and redraws from Session state after every change. Run: python -m speedbump gui
"""

import sys
import tkinter as tk
from tkinter import ttk

from speedbump.book import OrderRejected
from speedbump.demo import spread_text
from speedbump.orders import Side, format_cents
from speedbump.session import Session, parse_dollars, parse_quantity

LADDER_LEVELS = 8
LOG_LINES = 200
BID_COLOUR, ASK_COLOUR, ERROR_COLOUR = "#1b7f3b", "#b3261e", "#b3261e"


class App:
    def __init__(self, root: tk.Tk | tk.Toplevel) -> None:
        self.root = root
        self.session = Session()
        self.playing = False
        self._after_id: str | None = None
        root.title("SpeedBump")
        root.minsize(1000, 620)

        self.trader = tk.StringVar(value="me")
        self.side = tk.StringVar(value=Side.BUY.value)
        self.kind = tk.StringVar(value="limit")
        self.quantity = tk.StringVar(value="100")
        self.price = tk.StringVar(value="100.00")
        self.seed = tk.StringVar(value="42")
        self.n_orders = tk.StringVar(value="200")
        self.delay_ms = tk.IntVar(value=200)
        self.status = tk.StringVar(value="Ready. Place an order or load random flow.")
        self.summary = tk.StringVar()

        controls = ttk.Frame(root, padding=8)
        controls.grid(row=0, column=0, rowspan=2, sticky="ns")
        self._build_order_entry(controls)
        self._build_simulation(controls)

        self.ladder = self._build_ladder(root)
        self.trades = self._build_table(
            root, "Trades (newest first)", ("qty", "price", "buyer", "seller", "taker"), 0, 2
        )
        self.resting = self._build_resting(root)
        self.log = self._build_log(root)

        self.status_label = ttk.Label(root, textvariable=self.status, padding=(8, 4))
        self.status_label.grid(row=3, column=0, columnspan=3, sticky="ew")
        ttk.Label(root, textvariable=self.summary, padding=(8, 0, 8, 6)).grid(
            row=4, column=0, columnspan=3, sticky="ew"
        )
        # Layout: controls | ladder (full height) | trades above resting orders,
        # with the activity log spanning the bottom because its lines are long.
        root.columnconfigure(1, weight=1)
        root.columnconfigure(2, weight=2)
        root.rowconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        self.refresh()

    # ---- layout ----------------------------------------------------------------------

    def _build_order_entry(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text="New order", padding=8)
        box.pack(fill="x")
        ttk.Label(box, text="Trader").grid(row=0, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.trader, width=12).grid(row=0, column=1, columnspan=2)
        ttk.Radiobutton(box, text="Buy", variable=self.side, value=Side.BUY.value).grid(
            row=1, column=1, sticky="w"
        )
        ttk.Radiobutton(box, text="Sell", variable=self.side, value=Side.SELL.value).grid(
            row=1, column=2, sticky="w"
        )
        ttk.Radiobutton(
            box, text="Limit", variable=self.kind, value="limit", command=self._kind_changed
        ).grid(row=2, column=1, sticky="w")
        ttk.Radiobutton(
            box, text="Market", variable=self.kind, value="market", command=self._kind_changed
        ).grid(row=2, column=2, sticky="w")
        ttk.Label(box, text="Quantity").grid(row=3, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.quantity, width=12).grid(row=3, column=1, columnspan=2)
        ttk.Label(box, text="Price $").grid(row=4, column=0, sticky="w")
        self.price_entry = ttk.Entry(box, textvariable=self.price, width=12)
        self.price_entry.grid(row=4, column=1, columnspan=2)
        ttk.Button(box, text="Submit order", command=self.submit).grid(
            row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0)
        )

    def _build_simulation(self, parent: ttk.Frame) -> None:
        box = ttk.LabelFrame(parent, text="Random order flow", padding=8)
        box.pack(fill="x", pady=(8, 0))
        ttk.Label(box, text="Seed").grid(row=0, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.seed, width=10).grid(row=0, column=1)
        ttk.Label(box, text="Orders").grid(row=1, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.n_orders, width=10).grid(row=1, column=1)
        ttk.Button(box, text="Load flow", command=self.load_flow).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0)
        )
        ttk.Button(box, text="Step", command=self.step).grid(row=3, column=0, sticky="ew")
        self.play_button = ttk.Button(box, text="Play", command=self.toggle_play)
        self.play_button.grid(row=3, column=1, sticky="ew")
        ttk.Label(box, text="Delay (ms)").grid(row=4, column=0, columnspan=2, sticky="w")
        ttk.Scale(box, from_=10, to=1000, variable=self.delay_ms, orient="horizontal").grid(
            row=5, column=0, columnspan=2, sticky="ew"
        )
        ttk.Button(box, text="Reset everything", command=self.reset).grid(
            row=6, column=0, columnspan=2, sticky="ew", pady=(10, 0)
        )

    def _build_ladder(self, root: tk.Misc) -> ttk.Treeview:
        frame = ttk.LabelFrame(root, text=f"Order book (top {LADDER_LEVELS} levels)", padding=4)
        frame.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=4, pady=4)
        tree = ttk.Treeview(
            frame, columns=("bid", "price", "ask"), show="headings", height=2 * LADDER_LEVELS + 1
        )
        for col, title in (("bid", "Bid qty"), ("price", "Price"), ("ask", "Ask qty")):
            tree.heading(col, text=title)
            tree.column(col, width=80, anchor="center")
        tree.tag_configure("bid", foreground=BID_COLOUR)
        tree.tag_configure("ask", foreground=ASK_COLOUR)
        tree.tag_configure("spread", foreground="grey")
        tree.pack(fill="both", expand=True)
        return tree

    def _build_table(
        self, root: tk.Misc, title: str, columns: tuple[str, ...], row: int, column: int
    ) -> ttk.Treeview:
        frame = ttk.LabelFrame(root, text=title, padding=4)
        frame.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=8)
        for col in columns:
            tree.heading(col, text=col.capitalize())
            tree.column(col, width=70, anchor="center")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        return tree

    def _build_resting(self, root: tk.Misc) -> ttk.Treeview:
        tree = self._build_table(
            root, "Resting orders", ("id", "trader", "side", "price", "left"), 1, 2
        )
        tree.tag_configure(Side.BUY.value, foreground=BID_COLOUR)
        tree.tag_configure(Side.SELL.value, foreground=ASK_COLOUR)
        ttk.Button(tree.master, text="Cancel selected", command=self.cancel_selected).grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )
        return tree

    def _build_log(self, root: tk.Misc) -> tk.Listbox:
        frame = ttk.LabelFrame(root, text="Activity (newest first)", padding=4)
        frame.grid(row=2, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
        log = tk.Listbox(frame, height=6)
        log.pack(fill="both", expand=True)
        return log

    # ---- actions ---------------------------------------------------------------------

    def submit(self) -> None:
        try:
            side = Side(self.side.get())
            quantity = parse_quantity(self.quantity.get())
            price = None if self.kind.get() == "market" else parse_dollars(self.price.get())
            message = self.session.place(self.trader.get().strip() or "me", side, quantity, price)
        except (ValueError, OrderRejected) as err:  # OrderRejected is a ValueError too
            self._error(str(err))
            return
        self._record(message)

    def cancel_selected(self) -> None:
        selected = self.resting.selection()
        if not selected:
            self._error("Select a resting order to cancel.")
            return
        for item in selected:
            self._record(self.session.cancel(int(self.resting.set(item, "id"))))

    def load_flow(self) -> None:
        try:
            seed, n = int(self.seed.get()), int(self.n_orders.get())
        except ValueError:
            self._error("Seed and orders must be whole numbers.")
            return
        if n < 0:
            self._error("Orders must be zero or more.")
            return
        queued = self.session.load_flow(seed, n)
        self._record(f"Loaded seed {seed}: {queued} events queued. Press Step or Play.")

    def step(self) -> bool:
        message = self.session.step()
        if message is None:
            self.status.set("No queued events. Load flow first.")
            return False
        self._record(message)
        return True

    def toggle_play(self) -> None:
        if self.playing:
            self._stop()
        else:
            self.playing = True
            self.play_button.configure(text="Pause")
            self._tick()

    def _tick(self) -> None:
        # after() schedules on Tk's event loop, so the window stays responsive while playing.
        self._after_id = None
        if self.step():
            self._after_id = self.root.after(int(self.delay_ms.get()), self._tick)
        else:
            self._stop()

    def _stop(self) -> None:
        # Cancel the pending tick; otherwise a quick Pause+Play would run two loops at once.
        if self._after_id is not None:
            self.root.after_cancel(self._after_id)
            self._after_id = None
        self.playing = False
        self.play_button.configure(text="Play")

    def reset(self) -> None:
        self._stop()
        self.session = Session()
        self.log.delete(0, "end")
        self._record("Reset: empty book.")

    def _kind_changed(self) -> None:
        self.price_entry.configure(state="disabled" if self.kind.get() == "market" else "normal")

    # ---- drawing ---------------------------------------------------------------------

    def _record(self, message: str) -> None:
        self.status.set(message)
        self.status_label.configure(foreground="")
        self.log.insert(0, message)
        self.log.delete(LOG_LINES, "end")
        self.refresh()

    def _error(self, message: str) -> None:
        self.status.set(f"Rejected: {message}")
        self.status_label.configure(foreground=ERROR_COLOUR)

    def refresh(self) -> None:
        book, stats = self.session.book, self.session.stats

        self.ladder.delete(*self.ladder.get_children())
        # Classic ladder: asks above (highest at top), bids below (highest at top),
        # so the best prices meet in the middle around the spread.
        for price, qty in reversed(book.depth(Side.SELL, LADDER_LEVELS)):
            self.ladder.insert("", "end", values=("", format_cents(price), qty), tags=("ask",))
        spread = book.spread()
        label = "spread " + ("n/a" if spread is None else format_cents(spread))
        self.ladder.insert("", "end", values=("", label, ""), tags=("spread",))
        for price, qty in book.depth(Side.BUY, LADDER_LEVELS):
            self.ladder.insert("", "end", values=(qty, format_cents(price), ""), tags=("bid",))

        self.trades.delete(*self.trades.get_children())
        for t in reversed(self.session.trades):
            values = (t.quantity, format_cents(t.price), t.buyer, t.seller, t.taker_side.value)
            self.trades.insert("", "end", values=values)

        self.resting.delete(*self.resting.get_children())
        for order, remaining in sorted(self.session.book.resting_orders(),
                                       key=lambda pair: pair[0].order_id):
            assert order.price is not None
            row = (order.order_id, order.trader, order.side.value, format_cents(order.price),
                   remaining)
            self.resting.insert("", "end", values=row, tags=(order.side.value,))

        self.summary.set(
            f"Orders {stats.limit_orders + stats.market_orders}   Trades {stats.trades}   "
            f"Volume {stats.volume}   Queued {len(self.session.pending)}   "
            f"Spread {spread_text(book)}"
        )


def run_gui() -> None:
    if sys.platform == "win32":
        # Without this, Windows display scaling stretches the window as a bitmap and the
        # text looks blurry. Must happen before the first window is created.
        import ctypes
        from contextlib import suppress

        # Older Windows lacks shcore; keep the default there (blurry but working).
        with suppress(AttributeError, OSError):
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root = tk.Tk()
    App(root)
    root.mainloop()
