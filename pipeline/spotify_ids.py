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
import base64, difflib, json, os, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAMES = os.path.join(ROOT, "public", "names.json")
OUT = os.path.join(ROOT, "public", "spotify.json")
CACHE = os.path.join(ROOT, "pipeline", "spotify_cache.json")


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


class Spotify:
    def __init__(self, cid, sec):
        self.auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        self.token, self.expires = None, 0

    def _token(self):
        if self.token and time.time() < self.expires - 60:
            return self.token
        req = urllib.request.Request(
            "https://accounts.spotify.com/api/token",
            data=b"grant_type=client_credentials",
            headers={"Authorization": f"Basic {self.auth}", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            sys.exit(f"Spotify refused the credentials ({e.code}): check SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET.")
        self.token, self.expires = d["access_token"], time.time() + d.get("expires_in", 3600)
        return self.token

    def search_artist(self, name):
        url = "https://api.spotify.com/v1/search?" + urllib.parse.urlencode({"q": name, "type": "artist", "limit": 5})
        for attempt in range(8):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token()}"})
            try:
                return json.load(urllib.request.urlopen(req, timeout=30)).get("artists", {}).get("items", [])
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    wait = int(e.headers.get("Retry-After", "5")) + 1
                    print(f"  rate limited, waiting {wait}s", flush=True)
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
    todo = [n for n in names if n not in cache]
    print(f"{len(names)} artists, {len(names) - len(todo)} already looked up, {len(todo)} to go", flush=True)
    sp, t0, last_save = Spotify(cid, sec), time.time(), time.time()

    def save():
        tmp = CACHE + ".tmp"
        json.dump(cache, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, CACHE)

    try:
        for k, name in enumerate(todo, 1):
            m = best_match(name, sp.search_artist(name))
            cache[name] = m["id"] if m else ""
            if time.time() - last_save > 20:
                save()
                last_save = time.time()
            if k % 250 == 0 or k == len(todo):
                rate = k / (time.time() - t0)
                print(f"  {k}/{len(todo)}  ({rate:.1f}/s, about {(len(todo) - k) / rate / 60:.0f} min left)", flush=True)
    except KeyboardInterrupt:
        print("\nStopped; progress saved. Run again to resume.")
    finally:
        save()

    ids = [cache.get(n, "") for n in names]
    json.dump(ids, open(OUT, "w"), separators=(",", ":"))
    found = sum(1 for i in ids if i)
    print(f"wrote public/spotify.json: {found} of {len(names)} artists have a Spotify ID")


if __name__ == "__main__":
    main()
