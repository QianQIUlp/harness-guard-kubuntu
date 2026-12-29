# Website

[`site/`](../site) is the whole website: English at `/`, Chinese at `/zh/`. It is static files that
are served as they are. There is no build step and nothing is loaded from other servers.

## Deploy to Cloudflare Pages

- **From the repository:** connect it, leave the build command empty, set the build output
  directory to `site`, and add the environment variable `SKIP_DEPENDENCY_INSTALL` = `1`. Without
  the variable Cloudflare finds `pyproject.toml`, which only holds tool settings here, runs
  `pip install .` and fails.
- **From this machine:** `npx wrangler pages deploy site`, or drag the folder into the dashboard.

`_headers` sets a content security policy that allows only the site's own files, so scripts that
Cloudflare can add to a page (Web Analytics, Rocket Loader) don't run. `404.html` is picked up by itself.

Once the domain is known, add the absolute `canonical` and `hreflang` links to both pages.

## Change it

Look at it with `python3 -m http.server -d site 8765`, at <http://localhost:8765>.

These are generated, so run `tools/site-assets.py` after changing the text of a page or the
policy compiler, or adding a kernel test:

- `assets/policy.js` is the real compiler's answer to every choice in the policy example.
- `assets/tests.js` lists the kernel tests with their file and line.
- `assets/fonts/` holds only the characters that the pages use.

`tests/unit/test_site.py` fails when one of them is out of date, when the two languages stop matching,
or when a page links to a file, a line or a test that isn't there.
