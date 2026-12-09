# Relay documentation site

The source of https://www.andrealaforgia.com/relay/, built with Astro and Starlight into
static HTML, CSS and JavaScript. No server or database is involved.

## Working on it

Needs Node.js 22.23 or later.

```sh
npm ci
npm run dev        # http://localhost:4321/relay/, reloading as you edit
npm run build      # the production build, into dist/
npm run check-site # checks dist/: every link, asset, canonical URL and sitemap entry under /relay/
npm run preview    # serves dist/ at http://localhost:4321/relay/
```

Pages are MDX files in `src/content/docs/`. The syntax and options of each command come from
`src/data/cli.json`, generated from the CLI's own parser:

```sh
cd .. && uv run python website/scripts/cli_reference.py
```

Relay's test suite (`tests/unit/test_documentation.py`) fails if `cli.json` is out of date, if
a command of the CLI has no section in the reference, or if a `relay` command in any shell
example is one the CLI would refuse. The build fails on a broken internal link or anchor.
The page "Keeping the documentation current" says what to update when the CLI changes.

## Base path

The site is served under `/relay/`, not at the root of the domain. `astro.config.mjs` sets
`site` to `https://www.andrealaforgia.com` and `base` to `/relay`, with trailing slashes, so
every generated link, asset, the search index, canonical URLs and the sitemap carry it. Links
written in pages must be absolute and start with `/relay/`: relative links are refused by the
link checker.

## Deploying

The personal site is a Hugo site deployed by Vercel from `~/dev/andrealaforgia.com`. Hugo
copies everything under `static/` to the published site as it is, so the built
documentation goes in `static/relay/`:

```sh
scripts/deploy.sh ~/dev/andrealaforgia.com
cd ~/dev/andrealaforgia.com && git add static/relay vercel.json && git commit && git push
```

`scripts/deploy.sh` builds, checks, and replaces `static/relay/` with the new build; it
commits nothing. Vercel publishes the push.

The site's `vercel.json` redirects `/relay` to `/relay/` with a 308, as it does for the other
directories under `static/`. No other rewrite or fallback is needed: every page is a
directory with an `index.html`. A path under `/relay/` that does not exist gets the Hugo
site's own 404 page; Starlight's `404.html` is in the build but is not served for it.

The sitemap is `https://www.andrealaforgia.com/relay/sitemap-index.xml`. The domain has no
`robots.txt`, so crawlers may index everything; a `robots.txt` under `/relay/` would be
ignored by them, and none is published.
