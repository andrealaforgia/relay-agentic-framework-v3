#!/bin/sh
# Builds the site, checks it, and copies it into a checkout of the andrealaforgia.com site,
# whose static/relay/ directory Hugo publishes as https://www.andrealaforgia.com/relay/.
# Usage: scripts/deploy.sh [PATH TO THE SITE'S CHECKOUT] (default ~/dev/andrealaforgia.com)
# It commits nothing: review the change in that checkout, then commit and push it there.
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
site=${1:-"$HOME/dev/andrealaforgia.com"}
[ -f "$site/hugo.toml" ] || { echo "no Hugo site at $site" >&2; exit 2; }
cd "$here"
npm run build
npm run check-site
mkdir -p "$site/static/relay"
rsync -a --delete "$here/dist/" "$site/static/relay/"
echo "copied to $site/static/relay/: review it there, then commit and push"
