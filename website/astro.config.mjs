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
				'Relay turns an idea into tested code on your trunk, one iteration at a time, in any language. AI agents plan, write the acceptance tests and write the code; you approve the plan, the tests and each iteration.',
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
					],
				},
				{
					label: 'How it works',
					items: ['how-relay-works', 'what-relay-checks', 'agents', 'project-notes'],
				},
				{
					label: 'Using Relay',
					items: [
						'reviewing',
						'languages',
						'configuration',
						'troubleshooting',
						'files-and-state',
						'costs',
					],
				},
				{
					label: 'Reference',
					items: ['commands', 'limits', 'contributing'],
				},
			],
		}),
	],
});
