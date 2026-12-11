# Relay documentation site

The source of https://www.andrealaforgia.com/relay/, built with Astro and Starlight into
static files. Needs Node.js 22.23 or later.

```sh
npm ci
npm run dev          # http://localhost:4321/relay/
npm run build        # into dist/, checking every internal link and anchor
npm run check-site   # every link, asset, canonical URL and sitemap entry under /relay/
```

Pages are MDX files in `src/content/docs/`. The syntax of each command comes from
`src/data/cli.json`, generated from the CLI's parser:
`uv run python website/scripts/cli_reference.py` (from the repository's root). Relay's
tests fail if it is stale, if a command has no section, or if an example's `relay` command
is one the CLI refuses.

To publish: `scripts/deploy.sh ~/dev/andrealaforgia.com` builds, checks and copies the
site into `static/relay/` of the personal site's Hugo checkout; commit and push it there,
and Vercel publishes it. Links in pages must be absolute, starting with `/relay/`.
