# Stell-R · Universe

An explorable 3D universe of 25,344 artists and 165,356 musical connections, built from the Stell-R artist network.

- **Intro:** the universe forms around today's star, then opens to search.
- **Explore:** drag to rotate, scroll or pinch to zoom, right-drag or Shift-drag to pan.
- **Visit an artist:** their closest artists (up to 100) arrange on 3D shells around them, with every connection among them drawn. Sparse neighbourhoods are filled from two steps away.
- **Wander:** jumps two steps away through a shared neighbour.
- **Colour:** decade of each artist's average review year.

It's a static site: `public/index.html` plus two data files, with no build step and no server code.

## Run locally

```sh
cd public && python3 -m http.server 8000
# open http://localhost:8000
```

(Opening the file directly won't work: the page loads its data with `fetch`.)

## Deploy

Any static host works. Configs for three are included; pick one.

**GitHub Pages:** push to `main`, then in the repo go to *Settings → Pages → Source: GitHub Actions*. The workflow in `.github/workflows/pages.yml` publishes `public/` on every push. The site appears at `https://<user>.github.io/<repo>/`.

**Vercel:** *Add New → Project*, import the repo, and deploy. `vercel.json` points it at `public/`. Every push redeploys.

**Netlify:** *Add new site → Import from Git*, choose the repo, and deploy. `netlify.toml` points it at `public/`.

A custom domain (for example `universe.stell-r.com`) can be added in the host's domain settings.

## Update the data

When the artist network changes, rebuild the two data files from the undirected network pickle:

```sh
pip install -r pipeline/requirements.txt
python pipeline/build_data.py path/to/artnetUND-red-YYYY-MMDD.pickle public/
```

It takes about two minutes. The layout is random-seeded, so each rebuild gives a new arrangement and a new set of today's stars; pass `--seed` to vary it. The "Last update" counts on the welcome screen update by themselves. Commit `public/` and the host redeploys.

## Spotify player

The artist panel shows Spotify's player for the artist you're visiting. The page looks the artist up live: it gets a client-credentials token, searches Spotify's artists, and picks the match with the same rule as `best_spotify_artist_match()` on the Stell-R site. Credentials are in `public/spotify-config.js`, which is served publicly with the site.

Optional: `pipeline/spotify_ids.py` looks up every artist's ID ahead of time and writes `public/spotify.json`. When that file exists the page uses its IDs directly and skips the live lookup.
