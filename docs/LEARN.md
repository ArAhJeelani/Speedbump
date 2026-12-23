# Learning SpeedBump, one order at a time

This guide assumes you know basic Python but nothing about exchanges. Read it with
`src/speedbump/book.py` open beside it.

## 1. Vocabulary in two minutes

- **Order book**: the list of everyone currently willing to trade. *Bids* are buyers,
  *asks* are sellers.
- **Limit order**: "buy 100 at $101 or better". If it cannot trade immediately, it
  waits in the book. Waiting orders are called **resting** orders, or *makers*.
- **Market order**: "buy 100 at whatever price". It never waits; anything unfilled is
  dropped.
- **Taker**: the incoming order that trades against resting orders.
- **Best bid / best ask**: the highest buy price and the lowest sell price.
- **Spread**: best ask minus best bid. If the bid were ≥ the ask, two orders that could
  trade would be sitting there untouched. That is called a **crossed** book, and a
  correct engine never leaves one.
- **Price-time priority**: better price first; at the same price, whoever came first.

## 2. The data structures

```
OrderBook
├── _bids : _BookSide(BUY)
│     ├── levels : dict[price -> deque[RestingOrder]]   e.g. {9990: deque([o7, o12])}
│     └── _heap  : list[int]   (negated prices, so the max is on top)
├── _asks : _BookSide(SELL)
│     ├── levels : dict[price -> deque[RestingOrder]]
│     └── _heap  : list[int]   (prices as-is, so the min is on top)
├── _resting  : dict[order_id -> RestingOrder]
└── _seen_ids : set[int]
```

**`dict[price, deque]`: one FIFO queue per price.** A `deque` (double-ended queue) gives
O(1) `append` on the right and O(1) `popleft` on the left. New orders join the back and
fills come from the front, so time priority falls out of the data structure. No
timestamps are needed.

**The heap: finding the best price fast.** Python's `heapq` keeps a list arranged so
that `heap[0]` is always the smallest item. Push and pop cost O(log n). For asks we want
the smallest price, which is exactly that. For bids we want the largest, so we store
`-price`. The smallest negative number is the largest price.

**Lazy deletion.** When a price level empties, we delete it from `levels` but *not* from
the heap. Removing an arbitrary item from a heap means finding it first (O(n)).
Instead, `best_price()` looks at the top of the heap. If that price is no longer in
`levels`, it is stale, so we pop it and look again. Each stale entry is popped exactly
once, so over a whole run this costs no more than the pushes did.

A subtle case: a price level empties, then a new order arrives at the same price. We
push the price again, so the heap now holds two entries for it. That is harmless: the
check "is this price in `levels`?" is still correct for both.
`test_cancelled_level_no_longer_best_price` covers exactly this case.

**`_resting: dict[order_id, RestingOrder]`.** Without it, cancel would have to search
every level. With it, finding the order is O(1).

**`RestingOrder(order, remaining)`.** The `Order` is frozen (immutable), but a resting
order's remaining quantity shrinks as it fills. So the book wraps it in a small mutable
object. It uses `eq=False`, so `deque.remove(x)` removes *that exact object*, compared by
identity rather than by field values.

**`_seen_ids: set`.** Every accepted ID, forever, so a duplicate is rejected in O(1).

## 3. Following Dave's order

Setup (from `test_spec_example_price_then_time_priority`):

```
Alice  SELL 60 @ 10000   (id 1)
Bob    SELL 50 @ 10100   (id 2)
Carol  SELL 30 @ 10000   (id 3)
```

After these three calls to `submit`, the asks side looks like this:

```
levels = {10000: deque([Alice 60, Carol 30]), 10100: deque([Bob 50])}
_heap  = [10000, 10100]
```

Each of these orders went through `submit`, found no bids to trade with (the `while`
loop broke immediately), and reached the "rest it" branch. That branch is
`_BookSide.add`, which pushed the price onto the heap only the first time that price
appeared. That is why Carol's order did not push 10000 again.

Now `book.submit(Order(4, "Dave", BUY, 100, 10100))`:

1. **`_validate`**: the ID is an int and unseen, the side is valid, the quantity is a
   positive int, and the price is a positive int. Otherwise it raises `OrderRejected`
   *before* touching anything, so a rejected order changes nothing.
2. **Record the ID** in `_seen_ids`.
3. **Pick the opposite side**: Dave buys, so he trades against `_asks`.
4. **Matching loop** (`while remaining > 0`):
   - `best_price()` → 10000. `_crosses`: is 10000 ≤ 10100? Yes.
   - The maker is the front of the 10000 queue: **Alice (60)**. qty = min(100, 60) = 60.
     The trade is at **10000**, the maker's price, not Dave's 10100. Dave has 40 left.
     Alice's remaining is now 0, so `pop_front` removes her and she leaves `_resting`.
   - `best_price()` → still 10000. The front is now **Carol (30)**. She fills 30, and
     Dave has 10 left. Carol is popped. The 10000 deque is empty, so `pop_front`
     deletes the level from `levels`. The heap still says 10000; that entry is now stale.
   - `best_price()` sees 10000 at the top of the heap, finds it missing from `levels`,
     pops it, and returns 10100. 10100 ≤ 10100, so the order still crosses.
   - The maker is **Bob (50)**. He fills 10 at 10100. Dave has 0 left. Bob has 40, so he
     stays at the front of his queue.
5. **After the loop**: `remaining == 0`, so nothing rests and nothing is cancelled. The
   method returns `SubmitResult(trades=[3 trades], filled=100, rested=0, cancelled=0)`.

Had Dave asked for 200 instead, the loop would stop once Bob was exhausted, because the
asks side would be empty. Dave's remaining 60 would then rest as a bid at 10100. Had he
sent a *market* order for 200, those 60 would be reported as `cancelled` instead.

## 4. Cancel

`cancel(order_id)`:

1. `_resting.pop(order_id, None)` finds the order and removes it from the map in O(1).
   If it is not there, return 0. This covers unknown IDs, filled orders, and orders
   already cancelled.
2. `_BookSide.remove` calls `deque.remove(resting)`, which is O(k) in the size of that
   one price level. If the level becomes empty, it is deleted from `levels`; the heap
   cleans itself up lazily later.

**The faster alternative** (worth mentioning in interviews): make cancel O(1) by just
setting `remaining = 0` and removing the map entry. The matching loop would then skip
zero-quantity orders when they reach the front of a queue. The price you pay: per-level
totals and "is this level empty?" become harder to keep correct, because dead orders sit
in the deques. We chose the simpler version because the queues are short.

## 5. Complexity summary

| Operation | Cost | Why |
|---|---|---|
| `best_bid` / `best_ask` | O(1), amortized O(log P) | top of heap; stale entries popped once each |
| `submit`, existing level | O(1) + O(m) | `deque.append`; m = number of makers it trades with |
| `submit`, new level | O(log P) + O(m) | plus one `heappush` |
| `cancel` | O(k) | dict lookup O(1) + `deque.remove` O(k) |
| `depth(side, n)` | O(P log n) | `heapq.nsmallest` / `nlargest` over the level keys |
| duplicate-ID check | O(1) | set membership |

P = price levels on one side, k = orders at one price, m = orders matched.

## 6. How the tests prove it works

- **Unit tests** (`tests/test_book.py`) pin down each rule with tiny hand-written
  examples. If a rule breaks, the test name tells you which one.
- **Property tests** (`tests/test_properties.py`) let Hypothesis invent hundreds of
  random order sequences. A separate, very simple model (`remaining: dict`) tracks what
  *should* be resting, updated only from the trades the engine reports. After every
  operation the test checks that the book matches the model, the book is not crossed,
  and every trade respects both limits. At the end it checks that each order's
  quantity = filled + resting + cancelled. When a check fails, Hypothesis *shrinks* the
  input to the smallest sequence that still fails, which makes the bug easy to read.
- **Determinism tests** run the generator and the full demo twice with the same seed
  and compare the output byte for byte. One test even runs `python -m speedbump`
  twice as separate processes.

## 7. Why the generator uses `random.Random(seed)`

The module-level `random.random()` shares one hidden global state with every other
piece of code. If anything else draws a random number, your sequence changes. A private
`random.Random(seed)` object belongs to the generator alone, so the same seed always
produces the same orders.

## 8. The desktop interface

`python -m speedbump gui` opens a tkinter window. Two design ideas are worth knowing:

- **Logic and display are separate.** `session.py` holds a `Session`: the book, the
  stats, the recent trades, the queue of generated events, and the next order ID. It has
  no GUI code, so `tests/test_session.py` tests it without a screen. `gui.py` only reads
  user input, calls a `Session` method, and then redraws everything from the session's
  state in `refresh()`. Redrawing everything after every change is simpler than updating
  individual rows, and with tens of rows it is cheap enough.
- **No blocking loops.** "Play" does not use `while` and `sleep`; that would freeze the
  window. Instead, `root.after(ms, self._tick)` asks Tk to call `_tick` later, and each
  tick schedules the next one. Pause cancels the pending tick with `after_cancel`. Without
  that, a quick Pause followed by Play would leave two loops running at once.

Prices are typed in dollars but parsed from the text (`parse_dollars`), never through
`float`: `float("100.05") * 100` is `10004.999999999998`.

## 9. Ten interview questions

**1. Why store prices as integer cents instead of floats?**
Floats are binary and cannot represent most decimals exactly (`0.1 + 0.2 != 0.3`).
Matching compares prices for equality and order, and accounting adds them up. Tiny
errors could make two equal prices compare as unequal, or make cash fail to balance.
Integers are exact.

**2. Why does the trade happen at the resting order's price?**
The resting order published its price first. The incoming order said "this price *or
better*", so it gets the better price it asked for. This rewards providing liquidity and
is how continuous exchanges work. Example: Dave bid up to $101 but paid $100 for the
shares Alice offered at $100.

**3. How do you find the best price quickly?**
A heap per side: O(1) to peek, O(log P) to push. Bids are stored negated because
`heapq` is a min-heap. Empty levels are removed lazily: skipped when they reach the top.

**4. What is lazy deletion and why use it here?**
Instead of removing an item from the middle of a heap, which needs an O(n) search, you
leave it there and ignore it when it surfaces. Correctness depends on a reliable "is
this still valid?" check; here that check is `price in levels`.

**5. How is time priority implemented without timestamps?**
Each price has a FIFO deque. New orders `append` to the back and matching takes from
the front, so arrival order *is* queue order. The engine has no clock at all, which also
makes it deterministic.

**6. What is the complexity of cancel, and how would you make it O(1)?**
Finding the order is O(1) through the `order_id` map. Removing it from its deque is O(k).
To make it O(1): mark the order dead and skip it during matching (lazy cancel), or use a
doubly linked list per level with each order holding its own node. Both are more
complex. The O(k) version is simpler to get right, and the queues here are short.

**7. What happens to an unfilled market order, and why?**
It is cancelled. A market order has no price, so there is nowhere to rest it in a
price-ordered book. Resting it would also be dangerous: it would fill at any price
later, against whatever arrives.

**8. How do you know the engine is correct?**
Three layers. Unit tests for each rule. Property tests that check invariants after
every step of random sequences: never crossed, matches an independent model, shares
conserved, trades within limits. And determinism tests. The next phase adds a separate,
deliberately simple reference engine to compare against.

**9. Why reject duplicate order IDs, even for orders that are already filled?**
Trades and cancels refer to orders by ID. If an ID could be reused, a late cancel meant
for the old order could kill the new one, and trade reports would be ambiguous. A
*rejected* order's ID is not recorded, because it was never accepted.

**10. Why should the engine never use the system clock or randomness?**
Reproducibility. If output depends only on the input sequence, any bug can be replayed
exactly, tests are stable, and later experiments can compare two market designs on
identical inputs. Time and randomness belong to the *simulation* around the engine, and
the simulation controls them through explicit seeds.
