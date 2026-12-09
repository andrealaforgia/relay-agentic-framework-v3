// The Relay documentation. Built as static files to be served from
// https://www.andrealaforgia.com/relay/ : every link, asset, search index, canonical URL
// and sitemap entry is written under that base. See README.md for how it is deployed.
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import starlightLinksValidator from 'starlight-links-validator';

export default defineConfig({
	site: 'https://www.andrealaforgia.com',
	base: '/relay',
	trailingSlash: 'always',
	build: { format: 'directory' },
	integrations: [
		starlight({
			title: 'Relay',
			description:
				'Relay is a framework in which AI agents work together on software: they understand a problem, discover behaviours, write failing acceptance tests, implement and review changes, while a person keeps control of what is built.',
			plugins: [starlightLinksValidator({ errorOnRelativeLinks: true })],
			social: [
				{
					icon: 'github',
					label: 'Source on GitHub',
					href: 'https://github.com/andrealaforgia/relay-agentic-framework-v3',
				},
			],
			customCss: ['./src/styles/relay.css'],
			// Long commands wrap rather than scroll out of sight.
			expressiveCode: { defaultProps: { wrap: true } },
			lastUpdated: false,
			head: [
				{ tag: 'meta', attrs: { property: 'og:site_name', content: 'Relay' } },
				{ tag: 'meta', attrs: { name: 'twitter:card', content: 'summary' } },
			],
			sidebar: [
				{
					label: 'Start here',
					items: [
						{ label: 'Introduction', link: '/' },
						'getting-started',
						'first-feature',
						'claude-and-codex',
					],
				},
				{
					label: 'Concepts',
					items: [
						'how-relay-works',
						'agents',
						'principles',
						'architecture',
					],
				},
				{
					label: 'Existing projects',
					items: [
						'ingest',
						'ingest/discovery',
						'ingest/running-tests',
						'ingest/review-and-questions',
						'ingest/theory-and-readiness',
						'ingest/refresh-and-recovery',
					],
				},
				{
					label: 'Using Relay',
					items: [
						'configuration',
						'observability',
						'costs-budgets-autonomy',
						'troubleshooting',
					],
				},
				{
					label: 'Command reference',
					items: [
						'commands',
						'commands/setup',
						'commands/processes',
						'commands/features',
						'commands/decisions',
						'commands/observing',
						'commands/limits',
						'commands/counterpart',
						'commands/session',
						'commands/ingest',
						'commands/theory',
					],
				},
				{
					label: 'About',
					items: ['roadmap', 'glossary', 'contributing'],
				},
			],
		}),
	],
});
