"""KS-1 logger: Kalshi game-winner books vs sportsbook consensus, paper only (no Kalshi account, no orders).

Each run (GitHub Actions, every 10 minutes, one run at a time):
  1. reads the schedule (ESPN public scoreboard) and maps every game to its Kalshi event and The Odds API event;
  2. finds snapshot targets falling in [now - tolerance, now + lead]: T60, T10, T2 (with odds) and R1-R3
     (Kalshi-only control snapshots at seeded random times in [T-60, T-5]);
  3. sleeps until each target, then records Kalshi top-3 depth on both sides of both team markets and the consensus;
  4. for games that started >= 3 h ago: records the Kalshi result and the pre-start Kalshi trade tape;
  5. writes all new rows as new CSV files plus state.json to the PRIVATE data repo in ONE commit (Git Data API).
Logs print counts and status only, never odds, prices or keys. Standard library only."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from teams import SPORTS  # noqa: E402

CFG = json.load(open(Path(__file__).resolve().parent / "config.json"))
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ODDS = "https://api.the-odds-api.com/v4/sports"
GH = "https://api.github.com"
ET = ZoneInfo("America/New_York")
UTC = timezone.utc
OFFSETS = {"T60": 60, "T10": 10, "T2": 2}                 # minutes before scheduled start, with odds
TOL = {"T60": 5.0, "T10": 3.0, "T2": 1.5, "R": 3.0}       # how late (minutes) a target may still be taken
N_RANDOM = 3
UA = {"User-Agent": "ks1-research-logger/1.0 (non-commercial, read-only)"}


def log(msg):
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


class Fail(Exception):
    pass


def http(url, headers=None, data=None, method=None, tries=4):
    h = dict(UA, **(headers or {}))
    body = json.dumps(data).encode() if data is not None else None
    if body is not None:
        h["Content-Type"] = "application/json"
    for k in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=h, method=method)
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 409, 422) or k == tries - 1:
                return e.code, dict(e.headers or {}), b""
        except Exception:                                   # network error: retry, print nothing sensitive
            if k == tries - 1:
                raise Fail(f"network error on {urllib.parse.urlsplit(url).netloc}")
        time.sleep(2 ** k)
    raise Fail("unreachable")


def jget(url, headers=None):
    st, hd, b = http(url, headers)
    if st != 200:
        raise Fail(f"HTTP {st} from {urllib.parse.urlsplit(url).netloc}{urllib.parse.urlsplit(url).path.split('?')[0]}")
    return json.loads(b), hd


# ---------------------------------------------------------------- GitHub data repo (private)
class Repo:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {os.environ['DATA_REPO_TOKEN']}", "Accept": "application/vnd.github+json",
                  "X-GitHub-Api-Version": "2022-11-28"}
        self.r = CFG["data_repo"]; self.b = CFG["data_branch"]; self.d = CFG["data_dir"]

    def read(self, path):
        q = urllib.parse.quote(f"{self.d}/{path}")
        st, _, b = http(f"{GH}/repos/{self.r}/contents/{q}?ref={self.b}", dict(self.h, Accept="application/vnd.github.raw"))
        if st == 404:
            return None
        if st != 200:
            raise Fail(f"data repo read HTTP {st}")
        return b.decode()

    def commit(self, files: dict, message: str):
        """files: {relative path: text}. One commit; retried on a moving branch head."""
        for k in range(5):
            st, _, b = http(f"{GH}/repos/{self.r}/git/ref/heads/{self.b}", self.h)
            if st != 200:
                raise Fail(f"data repo ref HTTP {st}")
            head = json.loads(b)["object"]["sha"]
            st, _, b = http(f"{GH}/repos/{self.r}/git/commits/{head}", self.h)
            base = json.loads(b)["tree"]["sha"]
            tree = [{"path": f"{self.d}/{p}", "mode": "100644", "type": "blob", "content": t} for p, t in files.items()]
            st, _, b = http(f"{GH}/repos/{self.r}/git/trees", self.h, {"base_tree": base, "tree": tree}, "POST")
            if st != 201:
                raise Fail(f"tree HTTP {st}")
            st, _, b = http(f"{GH}/repos/{self.r}/git/commits", self.h,
                            {"message": message, "tree": json.loads(b)["sha"], "parents": [head]}, "POST")
            if st != 201:
                raise Fail(f"commit HTTP {st}")
            sha = json.loads(b)["sha"]
            st, _, _ = http(f"{GH}/repos/{self.r}/git/refs/heads/{self.b}", self.h, {"sha": sha, "force": False}, "PATCH")
            if st == 200:
                return sha
            time.sleep(3 + 3 * k)                            # head moved: rebuild on the new head
        raise Fail("could not update data branch")


def csv_text(rows, cols):
    f = io.StringIO(); w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    return f.getvalue()


# ---------------------------------------------------------------- schedule + matching
def schedule(now):
    games, unmatched = [], []
    days = {(now.astimezone(ET) + timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)}
    for sport, (path, series, _, table) in SPORTS.items():
        events = []
        for st in ("open", "unopened"):
            cur = ""
            for _ in range(10):
                j, _ = jget(f"{KALSHI}/events?series_ticker={series}&status={st}&with_nested_markets=true&limit=200"
                            + (f"&cursor={cur}" if cur else ""))
                events += j.get("events", [])
                cur = j.get("cursor") or ""
                if not cur:
                    break
        kidx = {}
        for e in events:
            codes = frozenset(m["ticker"].rsplit("-", 1)[1] for m in e.get("markets", []))
            datepart = e["event_ticker"].split("-")[1][:7]                          # e.g. 26DEC02
            kidx.setdefault((datepart, codes), []).append(e)
        for day in sorted(days):
            j, _ = jget(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day}")
            for ev in j.get("events", []):
                comp = ev["competitions"][0]
                side = {c["homeAway"]: c["team"]["abbreviation"] for c in comp["competitors"]}
                start = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                state = ev.get("status", {}).get("type", {}).get("state", "")
                if start < now - timedelta(minutes=5) or state not in ("pre", ""):
                    continue                                   # only games not yet started are matched / logged
                g = {"game_id": f"{sport}-{ev['id']}", "sport": sport, "start": start.isoformat(), "espn_state": state,
                     "home": side.get("home"), "away": side.get("away")}
                if g["home"] not in table or g["away"] not in table:
                    unmatched.append(dict(g, reason="team not in table")); continue
                g["home_k"], g["away_k"] = table[g["home"]][0], table[g["away"]][0]
                g["home_o"], g["away_o"] = table[g["home"]][1], table[g["away"]][1]
                dkey = start.astimezone(ET).strftime("%y%b%d").upper()
                hits = kidx.get((dkey, frozenset({g["home_k"], g["away_k"]})), [])
                if len(hits) != 1:
                    unmatched.append(dict(g, reason=f"kalshi events matched={len(hits)}")); continue
                e = hits[0]
                g["kalshi_event"] = e["event_ticker"]
                g["markets"] = {m["ticker"].rsplit("-", 1)[1]: m["ticker"] for m in e["markets"]}
                games.append(g)
    seen = {}
    for g in games:
        seen[g["game_id"]] = g
    return list(seen.values()), unmatched


def random_offsets(game_id):
    h = hashlib.sha256(f"ks1-control-{game_id}".encode()).digest()
    return [5 + 55 * int.from_bytes(h[4 * i:4 * i + 4], "big") / 2 ** 32 for i in range(N_RANDOM)]   # minutes before start


def targets(g):
    s = datetime.fromisoformat(g["start"])
    out = [(lab, s - timedelta(minutes=m)) for lab, m in OFFSETS.items()]
    out += [(f"R{i + 1}", s - timedelta(minutes=m)) for i, m in enumerate(random_offsets(g["game_id"]))]
    return out


# ---------------------------------------------------------------- data sources
def odds_call(sport, state, games_in_call):
    """One /odds call (1 credit: 1 market x <= 10 bookmakers). Returns {game_id: consensus dict}, rows of per-book probs."""
    if state.get("odds_calls", 0) >= CFG["max_odds_calls_total"]:
        state["odds_skipped_budget"] = state.get("odds_skipped_budget", 0) + 1; return {}, []
    rem = state.get("credits_remaining")
    if rem is not None and rem - 1 < CFG["reserve_credits"]:
        state["odds_skipped_reserve"] = state.get("odds_skipped_reserve", 0) + 1; return {}, []
    key = SPORTS[sport][2]
    starts = [datetime.fromisoformat(g["start"]) for g in games_in_call]
    q = {"markets": "h2h", "oddsFormat": "decimal", "dateFormat": "iso", "bookmakers": ",".join(CFG["bookmakers"]),
         "commenceTimeFrom": (min(starts) - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "commenceTimeTo": (max(starts) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    st, hd, b = http(f"{ODDS}/{key}/odds?{urllib.parse.urlencode(q)}", {"x-api-key": os.environ["ODDS_API_KEY"]})
    hd = {k.lower(): v for k, v in hd.items()}
    state["odds_calls"] = state.get("odds_calls", 0) + 1
    if "x-requests-remaining" in hd:
        state["credits_remaining"] = int(float(hd["x-requests-remaining"]))
        state["credits_used_reported"] = int(float(hd.get("x-requests-used", 0)))
    if st != 200:
        state["odds_errors"] = state.get("odds_errors", 0) + 1; log(f"odds HTTP {st}"); return {}, []
    data = json.loads(b)
    res, books_rows = {}, []
    for g in games_in_call:
        s = datetime.fromisoformat(g["start"])
        ev = [e for e in data if {e["home_team"], e["away_team"]} == {g["home_o"], g["away_o"]}
              and abs((datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) - s).total_seconds()) <= 1800]
        if len(ev) != 1:
            res[g["game_id"]] = {"odds_match": f"events={len(ev)}"}; continue
        e = ev[0]; ph = {}
        for bk in e.get("bookmakers", []):
            for m in bk.get("markets", []):
                if m["key"] != "h2h":
                    continue
                pr = {o["name"]: float(o["price"]) for o in m["outcomes"]}
                if set(pr) != {g["home_o"], g["away_o"]} or min(pr.values()) <= 1:
                    continue
                qh, qa = 1 / pr[g["home_o"]], 1 / pr[g["away_o"]]
                ph[bk["key"]] = qh / (qh + qa)                       # multiplicative de-vig
                books_rows.append({"game_id": g["game_id"], "book": bk["key"], "p_home": round(ph[bk["key"]], 6),
                                   "dec_home": pr[g["home_o"]], "dec_away": pr[g["away_o"]], "book_update": m.get("last_update", "")})
        us = [v for k, v in ph.items() if k != "pinnacle"]
        c = {"odds_match": "ok", "odds_event": e["id"], "odds_commence": e["commence_time"], "n_books": len(ph),
             "books": "|".join(sorted(ph)), "p_home_pinnacle": ph.get("pinnacle"),
             "p_home_us_median": statistics.median(us) if us else None, "n_us_books": len(us)}
        c["fair_source"] = "pinnacle" if c["p_home_pinnacle"] is not None else ("us_median" if us else "none")
        c["p_home_fair"] = c["p_home_pinnacle"] if c["p_home_pinnacle"] is not None else c["p_home_us_median"]
        res[g["game_id"]] = c
    return res, books_rows


def book(ticker):
    j, _ = jget(f"{KALSHI}/markets/{ticker}/orderbook?depth=3")
    ob = j.get("orderbook_fp") or {}
    yes = sorted(((float(p), float(q)) for p, q in ob.get("yes_dollars") or []), reverse=True)[:3]
    no = sorted(((float(p), float(q)) for p, q in ob.get("no_dollars") or []), reverse=True)[:3]
    row = {}
    for side, lv in (("yes_bid", yes), ("no_bid", no)):
        for i in range(3):
            row[f"{side}{i + 1}_px"] = lv[i][0] if i < len(lv) else ""
            row[f"{side}{i + 1}_sz"] = lv[i][1] if i < len(lv) else ""
    return row


BOOK_COLS = [f"{s}{i}_{k}" for s in ("yes_bid", "no_bid") for i in (1, 2, 3) for k in ("px", "sz")]
SNAP_COLS = (["phase", "run_id", "sport", "game_id", "kalshi_event", "market", "team_k", "is_home", "label", "target_utc",
              "snap_utc", "start_utc", "min_to_start"] + BOOK_COLS +
             ["fair_source", "p_team_fair", "p_team_pinnacle", "p_team_us_median", "n_books", "n_us_books", "books",
              "odds_match", "odds_event", "odds_commence", "fee_type"])


def snapshot(g, label, target, cons, fee_types, phase, run_id):
    rows = []
    now = datetime.now(UTC); s = datetime.fromisoformat(g["start"])
    for code, tk in sorted(g["markets"].items()):
        is_home = code == g["home_k"]
        r = {"phase": phase, "run_id": run_id, "sport": g["sport"], "game_id": g["game_id"], "kalshi_event": g["kalshi_event"],
             "market": tk, "team_k": code, "is_home": int(is_home), "label": label, "target_utc": target.isoformat(),
             "snap_utc": now.isoformat(), "start_utc": g["start"], "min_to_start": round((s - now).total_seconds() / 60, 3),
             "fee_type": fee_types.get(g["sport"], "")}
        r.update(book(tk))
        if cons:
            r.update({k: cons.get(k, "") for k in ("fair_source", "n_books", "n_us_books", "books", "odds_match", "odds_event", "odds_commence")})
            for src, k in (("p_home_fair", "p_team_fair"), ("p_home_pinnacle", "p_team_pinnacle"), ("p_home_us_median", "p_team_us_median")):
                v = cons.get(src)
                r[k] = "" if v is None else round(v if is_home else 1 - v, 6)
        rows.append(r)
    return rows


def settle(g):
    """Result + pre-start trade tape for both markets. Returns (result rows, trade rows) or None if not final yet."""
    res, trades = [], []
    s = datetime.fromisoformat(g["start"])
    for code, tk in sorted(g["markets"].items()):
        j, _ = jget(f"{KALSHI}/markets/{tk}")
        m = j["market"]
        if m.get("result") not in ("yes", "no"):
            return None
        res.append({"game_id": g["game_id"], "sport": g["sport"], "market": tk, "team_k": code, "result": m["result"],
                    "status": m.get("status"), "settled_utc": m.get("settlement_ts") or m.get("close_time", "")})
        cur = ""
        for _ in range(200):
            q = {"ticker": tk, "limit": 1000, "min_ts": int((s - timedelta(minutes=70)).timestamp()), "max_ts": int(s.timestamp())}
            if cur:
                q["cursor"] = cur
            j, _ = jget(f"{KALSHI}/markets/trades?{urllib.parse.urlencode(q)}")
            for t in j.get("trades", []):
                trades.append({"game_id": g["game_id"], "market": tk, "trade_id": t["trade_id"], "created_utc": t["created_time"],
                               "yes_px": t["yes_price_dollars"], "no_px": t["no_price_dollars"], "count": t["count_fp"],
                               "taker_side": t.get("taker_side", "")})
            cur = j.get("cursor") or ""
            if not cur:
                break
    return res, trades


# ---------------------------------------------------------------- main
def main():
    if not CFG["enabled"]:
        log("disabled in config.json (KS-1 not yet registered/enabled); exiting"); return
    for v in ("ODDS_API_KEY", "DATA_REPO_TOKEN"):
        if not os.environ.get(v):
            raise Fail(f"missing secret {v}")
    repo = Repo()
    state = json.loads(repo.read("state.json") or "{}")
    state.setdefault("done", {}); state.setdefault("games", {}); state.setdefault("missed", {})
    t0 = datetime.now(UTC); run_id = t0.strftime("%Y%m%dT%H%M%SZ")
    phase = CFG["phase"]
    if phase == "live" and "live_start_utc" not in state:
        state["live_start_utc"] = t0.isoformat()               # analysis window = 21 days from here
    fee_types = {}
    for sp, (_, series, _, _) in SPORTS.items():
        j, _ = jget(f"{KALSHI}/series/{series}"); fee_types[sp] = j["series"].get("fee_type", "")
    games, unmatched = schedule(t0)
    gmap = {g["game_id"]: g for g in games}
    for g in games:
        state["games"].setdefault(g["game_id"], {"sport": g["sport"], "start": g["start"], "kalshi_event": g["kalshi_event"],
                                                 "markets": g["markets"], "settled": False, "first_seen": run_id})
        state["games"][g["game_id"]]["start"] = g["start"]                    # follow schedule changes
    horizon = t0 + timedelta(minutes=CFG["lead_minutes"])
    due = []
    for g in games:
        if g["espn_state"] not in ("pre", ""):
            continue
        for lab, t in targets(g):
            k = f"{g['game_id']}|{lab}"
            if k in state["done"]:
                continue
            late = TOL["R" if lab.startswith("R") else lab]
            if t < t0 - timedelta(minutes=late):
                state["missed"].setdefault(k, run_id); continue
            if t <= horizon:
                due.append((t, lab, g))
    due.sort(key=lambda x: x[0])
    log(f"run {run_id} phase={phase}: games={len(games)} unmatched={len(unmatched)} due_targets={len(due)}")
    snaps, books_rows = [], []
    i = 0
    while i < len(due):                                     # group targets within 60 s; one odds call per sport per group
        grp = [due[i]]
        while i + len(grp) < len(due) and (due[i + len(grp)][0] - due[i][0]).total_seconds() <= 60:
            grp.append(due[i + len(grp)])
        i += len(grp)
        wait = (grp[0][0] - datetime.now(UTC)).total_seconds()
        if wait > 0:
            time.sleep(wait)
        cons = {}
        for sp in {g["sport"] for _, lab, g in grp if not lab.startswith("R")}:
            gs = list({g["game_id"]: g for _, lab, g in grp if g["sport"] == sp and not lab.startswith("R")}.values())
            c, br = odds_call(sp, state, gs); cons.update(c)
            books_rows += [dict(b, run_id=run_id, snap_utc=datetime.now(UTC).isoformat(), phase=phase) for b in br]
        for t, lab, g in grp:
            try:
                snaps += snapshot(g, lab, t, None if lab.startswith("R") else cons.get(g["game_id"], {}), fee_types, phase, run_id)
                state["done"][f"{g['game_id']}|{lab}"] = run_id
            except Fail as e:
                log(f"snapshot failed: {e}")
    # settlement for games started >= 3 h ago
    results, trades = [], []
    for gid, gs in state["games"].items():
        if gs["settled"] or datetime.fromisoformat(gs["start"]) > datetime.now(UTC) - timedelta(hours=3):
            continue
        try:
            out = settle(dict(gs, game_id=gid))
        except Fail as e:
            log(f"settle failed: {e}"); continue
        if out:
            results += out[0]; trades += out[1]; gs["settled"] = True; gs["settled_run"] = run_id
    state["last_run"] = run_id; state["runs"] = state.get("runs", 0) + 1
    n_snap_ev = len({(r["game_id"], r["label"]) for r in snaps})
    log(f"snapshots={n_snap_ev} rows={len(snaps)} odds_calls_total={state.get('odds_calls', 0)} "
        f"credits_remaining={state.get('credits_remaining')} settled_now={len(results) // 2} trades_rows={len(trades)} "
        f"missed_total={len(state['missed'])}")
    if not (snaps or results or unmatched and state.get("unmatched_logged_day") != t0.strftime("%Y%m%d")):
        log("nothing new to write"); return
    day = t0.strftime("%Y-%m-%d"); files = {}
    if snaps:
        files[f"snapshots/{day}/{run_id}.csv"] = csv_text(snaps, SNAP_COLS)
    if books_rows:
        files[f"books/{day}/{run_id}.csv"] = csv_text(books_rows, ["phase", "run_id", "snap_utc", "game_id", "book", "p_home",
                                                                   "dec_home", "dec_away", "book_update"])
    if results:
        files[f"results/{day}/{run_id}.csv"] = csv_text(results, ["game_id", "sport", "market", "team_k", "result", "status", "settled_utc"])
    if trades:
        files[f"trades/{day}/{run_id}.csv"] = csv_text(trades, ["game_id", "market", "trade_id", "created_utc", "yes_px", "no_px",
                                                               "count", "taker_side"])
    if unmatched:
        files[f"unmatched/{day}/{run_id}.csv"] = csv_text(unmatched, ["sport", "game_id", "start", "home", "away", "espn_state", "reason"])
        state["unmatched_logged_day"] = t0.strftime("%Y%m%d")
    files["state.json"] = json.dumps(state, indent=0, sort_keys=True)
    sha = repo.commit(files, f"KS-1 {phase} run {run_id}: {n_snap_ev} snapshots, {len(results) // 2} settled")
    log(f"committed {len(files)} files to data repo ({sha[:8]})")


def selftest():
    """Checks secrets and reachability without spending credits (GET /v4/sports is free) and commits one heartbeat file."""
    for v in ("ODDS_API_KEY", "DATA_REPO_TOKEN"):
        if not os.environ.get(v):
            raise Fail(f"missing secret {v}")
    st, hd, b = http(f"{ODDS}?all=false", {"x-api-key": os.environ["ODDS_API_KEY"]})
    hd = {k.lower(): v for k, v in hd.items()}
    keys = {x["key"] for x in json.loads(b)} if st == 200 else set()
    out = {"odds_status": st, "credits_remaining": hd.get("x-requests-remaining"), "credits_used": hd.get("x-requests-used"),
           "nba_listed": "basketball_nba" in keys, "nfl_listed": "americanfootball_nfl" in keys}
    j, _ = jget(f"{KALSHI}/series/KXNBAGAME"); out["kalshi_ok"] = bool(j.get("series"))
    g, u = schedule(datetime.now(UTC)); out["games_matched"] = len(g); out["unmatched"] = len(u)
    repo = Repo(); out["state_exists"] = repo.read("state.json") is not None
    rid = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out["commit"] = repo.commit({f"selftest/{rid}.json": json.dumps(out, indent=1)}, f"KS-1 selftest {rid}")[:8]
    log("selftest " + json.dumps(out))


def status():
    """Counts only: snapshots logged by label, games matched/settled, missed targets, odds calls, credits."""
    s = json.loads(Repo().read("state.json") or "{}")
    by = {}
    for k in s.get("done", {}):
        lab = k.split("|")[1]; by[lab] = by.get(lab, 0) + 1
    miss = {}
    for k in s.get("missed", {}):
        lab = k.split("|")[1]; miss[lab] = miss.get(lab, 0) + 1
    gs = s.get("games", {})
    log(f"status: runs={s.get('runs', 0)} last_run={s.get('last_run')} games_tracked={len(gs)} "
        f"settled={sum(1 for x in gs.values() if x.get('settled'))} by_sport="
        f"{ {sp: sum(1 for x in gs.values() if x['sport'] == sp) for sp in SPORTS} } snapshots_by_label={dict(sorted(by.items()))} "
        f"missed_by_label={dict(sorted(miss.items()))} odds_calls={s.get('odds_calls', 0)} credits_remaining={s.get('credits_remaining')} "
        f"odds_skipped_reserve={s.get('odds_skipped_reserve', 0)} odds_errors={s.get('odds_errors', 0)}")


if __name__ == "__main__":
    try:
        {"run": main, "selftest": selftest, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "run"]()
    except Fail as e:
        log(f"FAILED: {e}"); sys.exit(1)
    except Exception as e:                                  # never echo payloads; type + line only
        tb = e.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        log(f"FAILED: {type(e).__name__} at line {tb.tb_lineno}"); sys.exit(1)
