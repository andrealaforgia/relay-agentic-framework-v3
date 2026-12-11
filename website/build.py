"""Builds the documentation page, website/dist/index.html, from README.md.

    uvx --from markdown python website/build.py

The page is served at https://www.andrealaforgia.com/relay/ from the static/relay/ directory
of the personal site's Hugo checkout: copy dist/index.html there."""

from pathlib import Path

import markdown

here = Path(__file__).parent
text = (here.parent / "README.md").read_text()
text = "\n".join(line for line in text.splitlines() if not line.startswith("[![CI]"))
body = markdown.markdown(text, extensions=["tables", "fenced_code"])
page = f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relay: idea to tested code, one approved iteration at a time</title>
<meta name="description" content="Relay turns an idea into tested code on your trunk, one iteration at a time, in any language. You approve the plan, the tests, and each iteration.">
<link rel="canonical" href="https://www.andrealaforgia.com/relay/">
<style>
body {{ font: 17px/1.6 system-ui, sans-serif; max-width: 46rem; margin: 2rem auto; padding: 0 1rem; color: #1b1f24; }}
h1 {{ font-size: 2.2rem; margin-bottom: .2rem; }}
h2 {{ margin-top: 2.4rem; border-bottom: 1px solid #ddd; padding-bottom: .2rem; }}
code {{ font: 0.9em ui-monospace, monospace; background: #f3f4f6; padding: .1em .3em; border-radius: 4px; }}
pre {{ background: #f3f4f6; padding: 1rem; white-space: pre-wrap; word-break: break-word; border-radius: 6px; }}
pre code {{ background: none; padding: 0; }}
table {{ border-collapse: collapse; width: 100%; font-size: .95rem; }}
th, td {{ border-bottom: 1px solid #ddd; padding: .4rem .5rem; text-align: left; vertical-align: top; }}
a {{ color: #0b57d0; }}
@media (prefers-color-scheme: dark) {{
  body {{ background: #16181d; color: #e6e6e6; }}
  code, pre {{ background: #23262d; }}
  th, td, h2 {{ border-color: #3a3d44; }}
  a {{ color: #8ab4f8; }}
}}
</style>
</head>
<body>
{body}
<p><a href="https://github.com/andrealaforgia/relay-agentic-framework-v3">Relay on GitHub</a></p>
</body>
</html>
"""
(here / "dist").mkdir(exist_ok=True)
(here / "dist" / "index.html").write_text(page)
print(f"wrote {here / 'dist' / 'index.html'}")
