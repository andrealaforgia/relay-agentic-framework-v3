// Checks the built site in dist/ is fit to be served from https://www.andrealaforgia.com/relay/:
// every page, asset, canonical URL and sitemap entry is under /relay/, every local link
// leads to a file that exists, and every page has a title, a description and a canonical.
import { readFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { join, relative } from 'node:path';

const DIST = new URL('../dist/', import.meta.url).pathname;
const ORIGIN = 'https://www.andrealaforgia.com';
const BASE = '/relay/';
const problems = [];

const walk = (dir) =>
	readdirSync(dir).flatMap((name) => {
		const path = join(dir, name);
		return statSync(path).isDirectory() ? walk(path) : [path];
	});

const files = walk(DIST);
const resolves = (url) => {
	const path = decodeURIComponent(url.split(/[?#]/)[0]).slice(BASE.length);
	const target = join(DIST, path);
	return existsSync(target) && (statSync(target).isFile() || existsSync(join(target, 'index.html')));
};

for (const file of files.filter((each) => each.endsWith('.html'))) {
	const page = relative(DIST, file);
	const html = readFileSync(file, 'utf8');
	for (const [, attribute, url] of html.matchAll(/\s(href|src|content|action)="([^"]*)"/g)) {
		if (attribute === 'content' && !url.startsWith('/')) continue;
		if (/^(https?:|mailto:|data:|#|$)/.test(url)) {
			if (url.startsWith(ORIGIN) && !url.startsWith(ORIGIN + BASE)) problems.push(`${page}: ${url} leaves ${BASE}`);
			continue;
		}
		if (!url.startsWith(BASE)) problems.push(`${page}: ${attribute}="${url}" is not under ${BASE}`);
		else if (!resolves(url)) problems.push(`${page}: ${url} leads nowhere`);
	}
	if (page === '404.html') continue;
	if (!/<title>[^<]+<\/title>/.test(html)) problems.push(`${page}: no title`);
	if (!/<meta name="description" content="[^"]+"/.test(html)) problems.push(`${page}: no description`);
	const canonical = html.match(/<link rel="canonical" href="([^"]+)"/);
	if (!canonical || !canonical[1].startsWith(ORIGIN + BASE)) problems.push(`${page}: canonical ${canonical?.[1]} is not under ${ORIGIN + BASE}`);
	if (!/<meta property="og:title"/.test(html)) problems.push(`${page}: no Open Graph title`);
}

for (const file of files.filter((each) => /sitemap.*\.xml$/.test(each))) {
	for (const [, url] of readFileSync(file, 'utf8').matchAll(/<loc>([^<]+)<\/loc>/g)) {
		if (!url.startsWith(ORIGIN + BASE)) problems.push(`${relative(DIST, file)}: ${url} is not under ${ORIGIN + BASE}`);
	}
}
if (!files.some((each) => each.endsWith('sitemap-index.xml'))) problems.push('no sitemap-index.xml');
if (!existsSync(join(DIST, 'pagefind'))) problems.push('no search index (pagefind/)');

const pages = files.filter((each) => each.endsWith('.html')).length;
if (problems.length) {
	console.error(problems.join('\n'));
	console.error(`\n${problems.length} problem(s) in ${pages} pages`);
	process.exit(1);
}
console.log(`${pages} pages checked: every link, asset, canonical URL and sitemap entry is under ${BASE}`);
