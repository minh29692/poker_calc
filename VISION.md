# MPoker — Product Vision

A fast, offline-first iPhone web app (PWA) for tracking poker **buy-ins** and **cash-outs** at the table with minimal taps and automatic background JSON persistence.

---

## App Icon

<img src="./asset/app-icon.jpg" alt="MPoker 3 5 App Icon" width="180" />

Exported to `icons/icon-180.png` (iOS `apple-touch-icon`), `icons/icon-192.png`, and `icons/icon-512.png`.

---

## UI Mocks

| Player Focused (Recent Players) | Amount Focused (Quick Amounts) | Full History (6m) |
| :---: | :---: | :---: |
| ![Player Focused Mock](./asset/mock-player-focus.jpg) | ![Amount Focused Mock](./asset/mock-amount-focus.jpg) | ![Full History Mock](./asset/mock-full-history.jpg) |

---

## Core Layout (Top to Bottom)

Full-viewport fixed layout (`100dvh`) with no top title bar and no JSON export footer. The top entry controls (inputs, suggestion bar, Buy In / Cash Out buttons) and bottom tab bar stay fixed while the **non-zero player balances and transaction list scroll together inside one shared scrollable container**.

### 1. Dual Inputs (Compact Material-Style Single Row at Top)
Displayed side-by-side in **one tight horizontal row** directly below the iPhone safe-area inset, using **Material Design outlined floating labels** where the `Player` and `Amount` labels sit notched right on the top border of each input box to save vertical space:
- **Player** input (left, wider ~65% width): Text field (`16px` font size to prevent iOS Safari auto-zoom, word capitalization enabled).
- **Amount** input (right, narrower ~35% width): Numeric field (`inputmode="decimal"` / numeric keypad on iPhone), auto-populated with **`100`** by default on startup and after each transaction.

### 2. Contextual Suggestion Bar
Sits directly beneath the two inputs with clean, unboxed pill styling (no outer card container) across both states, adapting dynamically based on which input has focus:
- **When Player is focused:** Horizontally scrollable chips of the **most recent players** (ordered by most recent transaction, deduplicated). Tapping a chip fills the Player field.
- **When Amount is focused:** Quick-select amount chips: **`$50`**, **`$100`**, **`$150`**, **`$200`**. Tapping a chip fills the Amount field immediately.

### 3. Action Buttons
Two equal-width, thumb-friendly (`>= 48px` height) buttons directly below the suggestion bar:
- **Buy In** (iOS blue): Logs a `buy_in` transaction for the entered player and amount.
- **Cash Out** (coral red): Logs a `cash_out` transaction for the entered player and amount.

### 4. Scrollable Content Area (Balances + Transaction List)
Fills the remaining vertical space between the action buttons and the bottom tab bar, scrolling as **one shared `div`** so scrolling never moves the inputs, suggestion bar, or Buy In / Cash Out buttons above:

#### Non-Zero Player Balances (Top of Scroll Area)
- Computes each player's balance (`total buy_in − total cash_out`) for the active tab window so players who owe money appear as positive.
- Displays **only players with a non-zero balance** as compact wrapped pills (neutral pills without `+` when they owe money, e.g. `Sarah $200`; red/coral pills when negative/owed money, e.g. `Minh -$250`).
- **Tap-to-populate:** Tapping any player balance pill populates **Player** with that player's name and **Amount** with the absolute balance value (e.g. tapping `Sarah $200` fills `Sarah` and `200`) for one-tap settlement or re-entry.
- Automatically hidden when every player is settled (`$0`).

#### Transaction List (No Heading)
- Directly below the non-zero balances inside the same scroll container, sorted **latest first** (most recent at the top), with no `"History"` heading label.
- Each row displays:
  - **Player name**
  - **Type badge** (`Buy In` in blue, `Cash Out` in coral)
  - **Amount** (e.g., `$100`, `$250`)
  - **Timestamp** (time for today, short date for older entries)
- **Tap-to-populate:** Clicking/tapping any row auto-populates the **Player** and **Amount** inputs at the top with that row's data for instant re-entry or cash-out.
- Delete (`×`) button is hidden on **Current (10d)** to prevent accidental taps and shown on **Full History (6m)** only.

### 5. Bottom Tab Bar (2 Tabs)
Pinned cleanly above the iPhone home indicator safe area:
- **Current (10d):** Active entry view with inputs, suggestion bar, Buy In / Cash Out buttons, non-zero player balances, and transactions from the **last 10 days**.
- **Full History (6m):** Clean transaction-only log (inputs and player balances hidden) of the **last 6 months** (plus any single carried-forward balance entries collapsed from older than 6 months), sorted latest first, with per-row `×` delete controls.

---

## Data Persistence (JSON)

Every transaction silently updates and saves the ledger as JSON in `localStorage`—no manual save or export UI needed.

### JSON Schema

```json
{
  "version": 1,
  "updatedAt": "2026-12-07T20:42:00.000Z",
  "transactions": [
    {
      "id": "b7f1c3a0-9e24-4a1d-8c3e-1a2b3c4d5e6f",
      "player": "Sarah",
      "type": "buy_in",
      "amount": 100,
      "timestamp": "2026-12-07T20:42:00.000Z"
    },
    {
      "id": "e4d9a2b1-3f56-4c8a-9b12-9f8e7d6c5b4a",
      "player": "Minh",
      "type": "cash_out",
      "amount": 250,
      "timestamp": "2026-12-07T20:35:00.000Z"
    }
  ]
}
```

### Persistence & 6-Month Collapse Rules
1. **Load & compact on startup:** Read and parse the saved JSON from `localStorage` on app launch.
2. **Automatic 6-month history collapse:** On load, any entries older than **6 months** are automatically collapsed per player:
   - Sum each player's net balance (`total cash_out − total buy_in`) across all entries older than 6 months.
   - Replace those old entries with a **single carried-forward balance entry** (`collapsed: true`, `type: "cash_out"` if positive or `"buy_in"` if negative, `amount: |net|`, stamped at the cutoff / latest collapsed timestamp) if the player's net balance is **non-zero**.
   - Drop old entries completely for any player whose net balance at that point is **`$0`**.
   - Persist the compacted JSON back to `localStorage` immediately so history never grows unbounded while balances remain exact.
3. **Save on every transaction:** Immediately serialize and persist the updated JSON whenever a Buy In, Cash Out, or Delete occurs.
4. **Rolling views:** The **Current (10d)** tab filters to the last 10 days; the **Full History (6m)** tab shows the last 6 months plus any carried-forward collapsed balances.

---

## Technical Requirements
- **Offline-first PWA:** All assets precached via Service Worker (`sw.js`), zero external CDN dependencies.
- **iPhone-first ergonomics:** Safe-area insets (`viewport-fit=cover`), fixed `100dvh` layout with inner list scroll, automatic Light/Dark mode, `16px+` inputs, and `44px+` touch targets.
