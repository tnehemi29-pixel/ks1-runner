"""KR-1: Kronos zero-shot forecasts, FORWARD paper test (trials KR-X, KR-NQ). Rules: trading-bot TRIALS.md (KR-1).
Paper only, read-only data (Alpaca market data + calendar GETs), no orders. Keys from env/secrets only; logs print
counts/status only. All outputs are committed to the PRIVATE data repo (data/kr1/ on research-results).

  python kr1/kr1.py due        -> prints DUE=1 if a forecast is owed now (light check, no torch); used by the workflow
  python kr1/kr1.py run        -> forecast the latest completed session t (if owed and before the next open) + log
                                  realized next-day prices for earlier forecasts
  python kr1/kr1.py dryrun     -> forecast the latest completed session into data/kr1/dryrun/ (not counted)

FIXED at registration (never change): Kronos commit, model/tokenizer revisions, context 400 daily bars, pred_len 1,
T 1.0, top_k 0, top_p 0.9, sample_count 20, seed 20261201 per chunk of 10 series (fixed order), max_context 512, clip 5."""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNIVERSE = json.load(open(HERE / "universe.json"))["tickers"]
NQ_PROXY = "QQQ"
SYMS = UNIVERSE + [NQ_PROXY]
KRONOS_COMMIT = "67b630e67f6a18c9e9be918d9b4337c960db1e9a"
MODEL, MODEL_REV = "NeoQuasar/Kronos-small", "901c26c1332695a2a8f243eb2f37243a37bea320"
TOK, TOK_REV = "NeoQuasar/Kronos-Tokenizer-base", "0e0117387f39004a9016484a186a908917e22426"
CONTEXT, PRED_LEN, T, TOP_K, TOP_P, SAMPLES, SEED, MAX_CONTEXT, CLIP, CHUNK = 400, 1, 1.0, 0, 0.9, 20, 20261201, 512, 5, 10
START, END = "2026-12-01", "2027-02-26"          # forecasts made after the closes of sessions START..END
DATA_REPO, BRANCH, DIR = "tnehemi29-pixel/trading-bot", "research-results", "data/kr1"
DATA = "https://data.alpaca.markets"; TRADE = "https://paper-api.alpaca.markets"; GH = "https://api.github.com"
UTC = timezone.utc


def log(m):
    print(f"[{datetime.now(UTC):%H:%M:%S}] {m}", flush=True)


def http(url, headers=None, data=None, method=None, tries=5):
    h = dict({"User-Agent": "kr1-research/1.0 (non-commercial, read-only)"}, **(headers or {}))
    body = json.dumps(data).encode() if data is not None else None
    if body is not None:
        h["Content-Type"] = "application/json"
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h, method=method), timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 409, 422) or k == tries - 1:
                return e.code, b""
        except Exception:
            if k == tries - 1:
                raise RuntimeError("network error: " + urllib.parse.urlsplit(url).netloc)
        time.sleep(2 ** k)


def alpaca(base, path, params):
    h = {"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY_ID"], "APCA-API-SECRET-KEY": os.environ["ALPACA_API_SECRET_KEY"]}
    st, b = http(f"{base}{path}?{urllib.parse.urlencode(params)}", h)
    if st != 200:
        raise RuntimeError(f"alpaca HTTP {st} on {path}")
    return json.loads(b)


class Repo:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {os.environ['DATA_REPO_TOKEN']}", "Accept": "application/vnd.github+json"}

    def ls(self, path):
        st, b = http(f"{GH}/repos/{DATA_REPO}/contents/{DIR}/{path}?ref={BRANCH}", self.h)
        return [] if st == 404 else [x["name"] for x in json.loads(b)]

    def commit(self, files, msg):
        for k in range(5):
            st, b = http(f"{GH}/repos/{DATA_REPO}/git/ref/heads/{BRANCH}", self.h); head = json.loads(b)["object"]["sha"]
            st, b = http(f"{GH}/repos/{DATA_REPO}/git/commits/{head}", self.h); base = json.loads(b)["tree"]["sha"]
            tree = [{"path": f"{DIR}/{p}", "mode": "100644", "type": "blob", "content": t} for p, t in files.items()]
            st, b = http(f"{GH}/repos/{DATA_REPO}/git/trees", self.h, {"base_tree": base, "tree": tree}, "POST")
            st, b = http(f"{GH}/repos/{DATA_REPO}/git/commits", self.h, {"message": msg, "tree": json.loads(b)["sha"], "parents": [head]}, "POST")
            sha = json.loads(b)["sha"]
            st, _ = http(f"{GH}/repos/{DATA_REPO}/git/refs/heads/{BRANCH}", self.h, {"sha": sha, "force": False}, "PATCH")
            if st == 200:
                return sha
            time.sleep(3 + 3 * k)
        raise RuntimeError("commit failed")


def csv_text(rows):
    f = io.StringIO(); w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows); return f.getvalue()


def sessions(now):
    a = (now - timedelta(days=12)).strftime("%Y-%m-%d"); b = (now + timedelta(days=12)).strftime("%Y-%m-%d")
    cal = alpaca(TRADE, "/v2/calendar", {"start": a, "end": b})
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York"); out = []
    for c in cal:
        o = datetime.fromisoformat(f"{c['date']}T{c['open']}").replace(tzinfo=et).astimezone(UTC)
        cl = datetime.fromisoformat(f"{c['date']}T{c['close']}").replace(tzinfo=et).astimezone(UTC)
        out.append((c["date"], o, cl))
    return out


def latest_completed(now):
    """(t, next session, next open UTC): t = latest session whose close + 20 min has passed."""
    ss = sessions(now)
    done = [i for i, (_, _, cl) in enumerate(ss) if cl + timedelta(minutes=20) <= now]
    i = done[-1]
    return ss[i][0], ss[i + 1][0], ss[i + 1][1], [s[0] for s in ss]


def safe_end(day):
    """Free SIP plan: the query must end >= 15 min in the past; an explicit timestamp (not a bare date) is required."""
    e = min(datetime.now(UTC) - timedelta(minutes=16), datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(hours=23, minutes=59))
    return e.strftime("%Y-%m-%dT%H:%M:%SZ")


def bars(syms, start, end):
    rows = {}; tok = None
    while True:
        p = {"symbols": ",".join(syms), "timeframe": "1Day", "start": start, "end": end, "adjustment": "all", "feed": "sip", "limit": 10000}
        if tok:
            p["page_token"] = tok
        j = alpaca(DATA, "/v2/stocks/bars", p)
        for s, bs in (j.get("bars") or {}).items():
            rows.setdefault(s, []).extend(bs)
        tok = j.get("next_page_token")
        if not tok:
            return rows


def forecast(t, nxt):
    import numpy as np
    import pandas as pd
    import torch
    sys.path.insert(0, str(HERE.parent / "kronos_src"))
    from model import Kronos, KronosPredictor, KronosTokenizer
    tday = datetime.strptime(t, "%Y-%m-%d").replace(tzinfo=UTC)
    raw = {}
    for i in range(0, len(SYMS), 50):
        raw.update(bars(SYMS[i:i + 50], (tday - timedelta(days=720)).strftime("%Y-%m-%d"), safe_end(t)))
    tok = KronosTokenizer.from_pretrained(TOK, revision=TOK_REV)
    mdl = Kronos.from_pretrained(MODEL, revision=MODEL_REV)
    pr = KronosPredictor(mdl, tok, device="cpu", max_context=MAX_CONTEXT, clip=CLIP)
    ok, dfs, xs, ys, meta = [], [], [], [], {}
    for s in SYMS:
        b = raw.get(s, [])
        df = pd.DataFrame([{"date": x["t"][:10], "open": x["o"], "high": x["h"], "low": x["l"], "close": x["c"], "volume": x["v"],
                            "amount": x["v"] * x.get("vw", x["c"])} for x in b])
        if len(df) < CONTEXT + 21 or df.date.iloc[-1] != t:
            meta[s] = None; continue
        df = df.tail(CONTEXT + 21).reset_index(drop=True)
        c = df.close.values
        meta[s] = dict(last_close=float(c[-1]), ret_1d=float(c[-1] / c[-2] - 1), mom_20d=float(c[-1] / c[-21] - 1))
        d = df.tail(CONTEXT).reset_index(drop=True)
        ok.append(s); dfs.append(d[["open", "high", "low", "close", "volume", "amount"]])
        xs.append(pd.to_datetime(d.date)); ys.append(pd.Series(pd.to_datetime([nxt])))
    preds = {}
    for k in range(0, len(ok), CHUNK):
        torch.manual_seed(SEED); np.random.seed(SEED)
        out = pr.predict_batch(dfs[k:k + CHUNK], xs[k:k + CHUNK], ys[k:k + CHUNK], pred_len=PRED_LEN, T=T, top_k=TOP_K, top_p=TOP_P,
                               sample_count=SAMPLES, verbose=False)
        for s, o in zip(ok[k:k + CHUNK], out):
            preds[s] = float(o.close.iloc[0])
    gen = datetime.now(UTC).isoformat()
    rows = []
    for s in SYMS:
        m = meta.get(s)
        if m is None:
            rows.append(dict(session=t, next_session=nxt, symbol=s, last_close="", fc_close="", fc_ret="", ret_1d="", mom_20d="",
                             generated_utc=gen, status="missing_data")); continue
        rows.append(dict(session=t, next_session=nxt, symbol=s, last_close=m["last_close"], fc_close=preds[s],
                         fc_ret=preds[s] / m["last_close"] - 1, ret_1d=m["ret_1d"], mom_20d=m["mom_20d"], generated_utc=gen, status="ok"))
    return rows


def realized(t_list, cal_dates):
    """Next-session open/close (adjustment=all) for each forecast session whose next session has closed."""
    out = {}
    for t in t_list:
        nxt = cal_dates[cal_dates.index(t) + 1] if t in cal_dates and cal_dates.index(t) + 1 < len(cal_dates) else None
        if nxt is None:
            continue
        raw = {}
        for i in range(0, len(SYMS), 50):
            raw.update(bars(SYMS[i:i + 50], nxt, safe_end(nxt)))
        out[t] = [dict(session=t, next_session=nxt, symbol=s, next_open=(raw.get(s) or [{}])[0].get("o", ""),
                       next_close=(raw.get(s) or [{}])[0].get("c", "")) for s in SYMS]
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    now = datetime.now(UTC)
    t, nxt, nxt_open, cal = latest_completed(now)
    repo = Repo()
    have = set(x.replace(".csv", "") for x in repo.ls("forecasts"))
    owed = START <= t <= END and t not in have and now < nxt_open
    if mode == "due":
        print(f"DUE={1 if owed else 0}"); log(f"latest completed session {t}; next open {nxt_open:%Y-%m-%d %H:%M}Z; owed={owed}")
        gh = os.environ.get("GITHUB_OUTPUT")
        if gh:
            open(gh, "a").write(f"due={1 if owed else 0}\n")
        return
    files = {}
    if mode == "dryrun":
        rows = forecast(t, nxt)
        files[f"dryrun/{t}.csv"] = csv_text(rows)
        log(f"dry-run forecasts for session {t} -> {nxt}: {sum(r['status'] == 'ok' for r in rows)} ok / {len(rows)}")
    elif owed:
        rows = forecast(t, nxt)
        if datetime.now(UTC) >= nxt_open:
            log("finished after the next open: forecast NOT logged (no look-ahead)"); return
        files[f"forecasts/{t}.csv"] = csv_text(rows)
        log(f"forecasts for session {t} -> {nxt}: {sum(r['status'] == 'ok' for r in rows)} ok / {len(rows)}")
    done = set(x.replace(".csv", "") for x in repo.ls("realized"))
    todo = sorted(x for x in have if x not in done)
    todo = [x for x in todo if x in cal and cal.index(x) + 1 < len(cal) and cal[cal.index(x) + 1] <= t]
    for k, rr in realized(todo, cal).items():
        files[f"realized/{k}.csv"] = csv_text(rr)
    if files and os.environ.get("KR1_LOCAL_OUT"):                 # local testing only: write files, no commit
        for p_, txt in files.items():
            q = Path(os.environ["KR1_LOCAL_OUT"]) / p_; q.parent.mkdir(parents=True, exist_ok=True); q.write_text(txt)
        log(f"wrote {len(files)} file(s) locally (no commit)")
    elif files:
        sha = repo.commit(files, f"KR-1 {mode}: {', '.join(sorted(files))}")
        log(f"committed {len(files)} file(s) to the data repo ({sha[:8]})")
    else:
        log("nothing owed")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"FAILED: {type(e).__name__}: {str(e)[:120]}"); sys.exit(1)
