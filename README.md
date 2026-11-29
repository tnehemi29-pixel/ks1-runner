# ks1-runner: KS-1 paper logger (Kalshi sports vs sportsbook consensus)

Public runner only. **No data lives here.** Every row is committed to the private repo
`tnehemi29-pixel/trading-bot`, branch `research-results`, folder `data/kalshi_sports/`.
No Kalshi account, no orders, read-only public market data. Actions logs show counts/status only.

## What one run does (every 10 min, 13:00-05:59 UTC; one run at a time)
1. Schedule from ESPN's public scoreboard (NBA, NFL). Each game is matched to exactly one Kalshi
   `KXNBAGAME`/`KXNFLGAME` event (ET date + both team codes, table in `ks1/teams.py`) and to one
   The Odds API event (both team names + start within 30 min). Anything else is written to `unmatched/`.
2. Targets per game: **T60, T10, T2** (with odds) and **R1-R3** (Kalshi-only control snapshots at
   seeded random times in [T-60, T-5]). The run starts up to 25 min early and sleeps until each target.
3. Snapshot: Kalshi top-3 bids on YES and NO for both team markets (asks = 1 - opposite bid) +
   consensus: Pinnacle de-vigged (multiplicative) if Pinnacle is returned, else the median of the
   de-vigged US books. One Odds API call (1 credit, `h2h`, <= 10 bookmakers) per sport per target time.
4. Games started >= 3 h ago: Kalshi result + Kalshi trade tape from T-70 to scheduled start.
5. One commit per run with new CSV files + `state.json`.

Credit guard: no odds call if it would leave < 100 credits (`reserve_credits`) or after 400 calls.
Expected use: ~290-320 calls for Nov 30-Dec 21 (NBA + NFL, T60/T10/T2).

## Secrets (repo Settings -> Secrets and variables -> Actions)
- `ODDS_API_KEY`: The Odds API key (free tier).
- `DATA_REPO_TOKEN`: fine-grained PAT, resource owner tnehemi29-pixel, **only** repository
  `trading-bot`, permission *Contents: Read and write* (nothing else). Expiry >= 30 days.

## Turning it on
`ks1/config.json`: `"enabled": false` until KS-1 is registered. Then `enabled: true, phase: "dryrun"`
for one day, then `phase: "live"` for 21 days (the analyzer uses `live` rows only).

## How to check it is running
- Actions tab -> **ks1-logger**: green runs every ~10 min. A run's log ends with
  `snapshots=... odds_calls_total=... credits_remaining=... missed_total=...` and `committed N files`.
- Manual: Actions -> ks1-logger -> **Run workflow** -> mode `selftest` (checks both secrets, Kalshi,
  ESPN, the free Odds `/sports` endpoint; commits `data/kalshi_sports/selftest/<time>.json`; spends 0 credits)
  or mode `status` (counts only). A status run also happens every Monday 15:17 UTC.
- In trading-bot: new commits `KS-1 <phase> run ...` on `research-results`; `data/kalshi_sports/state.json`
  (`last_run`, `odds_calls`, `credits_remaining`, `missed`).
- Note: GitHub disables scheduled workflows in a repo with no commits for 60 days (not an issue for 3 weeks).
