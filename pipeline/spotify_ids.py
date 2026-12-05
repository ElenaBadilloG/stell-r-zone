#!/usr/bin/env python3
"""Look up every artist's Spotify ID once, so the app can show Spotify's
player without any credentials in the browser.

    python3 pipeline/spotify_ids.py

Reads public/names.json and writes public/spotify.json: a list aligned with
names.json, holding each artist's Spotify artist ID, or "" when Spotify has
no good match. Only IDs are published; the client secret never leaves your
machine.

Credentials come from the environment, or from a .env file in the repo root
(git ignores it):
    SPOTIFY_CLIENT_ID=...
    SPOTIFY_CLIENT_SECRET=...

Matching follows best_spotify_artist_match() in the Stell-R site
(pyAlgos/stellar.py): trust Spotify's top result unless it is clearly
unrelated to the name, otherwise take the closest name among the top 5.

Progress is saved to pipeline/spotify_cache.json as it goes, so you can stop
with Ctrl-C and rerun to resume. After a data rebuild, rerun it: only new
artists are looked up. Uses only the Python standard library.
"""
import base64, difflib, json, os, sys, threading, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = os.path.join(ROOT, "public", "names.json")
GRAPH = os.path.join(ROOT, "public", "graph.json")
OUT = os.path.join(ROOT, "public", "spotify.json")
CACHE = os.path.join(ROOT, "pipeline", "spotify_cache.json")
ACCOUNTS = os.environ.get("SPOTIFY_ACCOUNTS_URL", "https://accounts.spotify.com")
API = os.environ.get("SPOTIFY_API_URL", "https://api.spotify.com")
WORKERS = int(os.environ.get("SPOTIFY_WORKERS", "4"))


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    cid, sec = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not cid or not sec:
        sys.exit("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET (environment or .env file).")
    return cid, sec


def ratio(a, b):
    """0-100 string similarity, like fuzz.ratio."""
    return round(100 * difflib.SequenceMatcher(None, a, b).ratio())


def best_match(query, items):
    if not items:
        return None
    q = query.lower()
    if ratio(q, items[0]["name"].lower()) >= 30:
        return items[0]
    best, score = None, 0
    for it in items:
        s = ratio(q, it["name"].lower())
        if s > score:
            best, score = it, s
    return best if score >= 70 else None


class LongPause(Exception):
    """Spotify asked for a long wait (its daily limit): save and stop instead of sleeping."""


class Spotify:
    def __init__(self, cid, sec):
        self.auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        self.token, self.expires = None, 0
        self.lock = threading.Lock()
        self.pause_until = 0

    def _token(self):
        with self.lock:
            return self._token_locked()

    def _token_locked(self):
        if self.token and time.time() < self.expires - 60:
            return self.token
        req = urllib.request.Request(
            ACCOUNTS + "/api/token",
            data=b"grant_type=client_credentials",
            headers={"Authorization": f"Basic {self.auth}", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            sys.exit(f"Spotify refused the credentials ({e.code}): check SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET.")
        self.token, self.expires = d["access_token"], time.time() + d.get("expires_in", 3600)
        return self.token

    def search_artist(self, name):
        url = API + "/v1/search?" + urllib.parse.urlencode({"q": name, "type": "artist", "limit": 5})
        for attempt in range(8):
            wait = self.pause_until - time.time()
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token()}"})
            try:
                return json.load(urllib.request.urlopen(req, timeout=30)).get("artists", {}).get("items", [])
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    wait = int(e.headers.get("Retry-After", "5")) + 1
                    if wait > 300:
                        raise LongPause(wait)
                    self.pause_until = max(self.pause_until, time.time() + wait)
                    print(f"  rate limited, all workers pausing {wait}s", flush=True)
                    time.sleep(wait)
                elif e.code == 401:
                    self.token = None
                elif e.code >= 500:
                    time.sleep(2 * (attempt + 1))
                else:
                    raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"gave up on {name!r} after repeated errors")


def main():
    cid, sec = load_env()
    names = json.load(open(NAMES, encoding="utf-8"))
    cache = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    # most-connected artists first, so a partial run already covers the ones people visit most
    deg = [0] * len(names)
    if os.path.exists(GRAPH):
        e = json.load(open(GRAPH))["e"]
        for k in range(0, len(e), 3):
            deg[e[k]] += 1
            deg[e[k + 1]] += 1
    order = sorted(range(len(names)), key=lambda i: -deg[i])
    todo = [names[i] for i in order if names[i] not in cache]
    print(f"{len(names)} artists, {len(names) - len(todo)} already looked up, {len(todo)} to go ({WORKERS} at a time)", flush=True)
    sp, t0, done, lock = Spotify(cid, sec), time.time(), 0, threading.Lock()
    sp._token()  # fail fast on bad credentials

    def save():
        with lock:
            snap = dict(cache)
        tmp = CACHE + ".tmp"
        json.dump(snap, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, CACHE)
        ids = [snap.get(n, "") for n in names]
        tmp = OUT + ".tmp"
        json.dump(ids, open(tmp, "w"), separators=(",", ":"))
        os.replace(tmp, OUT)
        return sum(1 for i in ids if i)

    def work(name):
        m = best_match(name, sp.search_artist(name))
        return name, (m["id"] if m else "")

    last = time.time()
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        futs = [pool.submit(work, n) for n in todo]
        for f in as_completed(futs):
            name, sid = f.result()
            with lock:
                cache[name] = sid
            done += 1
            if time.time() - last > 15:
                found = save()
                last = time.time()
                rate = done / (time.time() - t0)
                print(f"  {done}/{len(todo)} looked up, {found} with a player so far ({rate:.1f}/s, about {(len(todo) - done) / max(rate, .01) / 60:.0f} min left)", flush=True)
    except KeyboardInterrupt:
        print("\nStopped; progress saved. Run again to resume.")
        pool.shutdown(wait=False, cancel_futures=True)
    except LongPause as e:
        hours = e.args[0] / 3600
        print(f"\nSpotify's rate limit asks to wait {hours:.0f} h before more lookups. Progress saved; run again after that.")
        pool.shutdown(wait=False, cancel_futures=True)
    finally:
        found = save()
    print(f"public/spotify.json: {found} of {len(names)} artists have a Spotify player. Commit and push to publish.")


if __name__ == "__main__":
    main()
