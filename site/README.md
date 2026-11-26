# The landing page

The page at **acs.slickagent.ai**: what Agentic Cinema Studio is, the one-minute story playing on it, and how to get
it. It also serves the installer the README points at (`curl -fsSL https://acs.slickagent.ai/install.sh | sh`) once
the repo is public. No cookies, analytics or third-party requests: `pages/_headers` enforces that with a
Content-Security-Policy, and the tests check every link.

It's static files on Cloudflare, built by `build.mjs`. The only Worker code is `src/index.js`, which serves the video
in byte ranges, because Safari won't play a video served whole.

| Path | What |
|------|------|
| `brand.json` | The name, the addresses, and the go-public switch: `sourceUrl`, `guidesUrl`, `youtubeUrl` (null until they exist) |
| `pages/` | `index.html`, `404.html`, `_headers`, `robots.txt`, `sitemap.xml`, rendered with `brand.json` (`{{key}}`, `{{#key}}…{{/key}}` when it's set, `{{^key}}…{{/key}}` when it isn't) |
| `assets/` | `styles.css` (the screening room), `main.js` (the Copy button and the year), fonts (OFL, see `fonts/LICENSE.md`), the Studio screenshots, the sharing image, the icon |
| `src/index.js` | The Worker for `/media/*`: byte ranges for the video |
| `make-media.sh` | Makes the page's video, captions and poster from a story's export folder |
| `test/` | The build and the switch, the page's links and claims, the range Worker, the media script, and what may be tracked here |

## Make the media

The video isn't committed (it's about 18 MB). Make it once, from the story's export folder, into `media/` (git-ignored):

```bash
sh make-media.sh "$HOME/Movies/Agentic Cinema Studio/stories/ai-in-film-making/export"
```

It needs ffmpeg, and keeps the video at 20 MiB or less (Cloudflare serves files up to 25 MiB). The build stops with
this command if `media/` is empty.

## Develop

```bash
npm install
npm test          # the site's tests (the media one runs only where ffmpeg is installed)
npm run dev       # wrangler dev at http://localhost:8787, rebuilding when pages/, assets/ or src/ change
```

## Deploy

From `main`, with nothing uncommitted, and with `wrangler` logged in to the Cloudflare account that has the
slickagent.ai zone (the account comes from the login; none is written in `wrangler.toml`):

```bash
git branch --show-current     # main
git status --porcelain        # nothing
npm run deploy
```

Then check: the page loads at https://acs.slickagent.ai, `curl -s -D - -o /dev/null -H 'Range: bytes=0-1'
https://acs.slickagent.ai/media/story.mp4` answers `206` with `Content-Range: bytes 0-1/<size>`, the video plays and
seeks in Safari, and `/install.sh` is 404 until going public.

## Going public

Once the repo is public and its release exists, set in `brand.json`:

```json
"sourceUrl": "https://github.com/jishnupramod/agentic-cinema-studio",
"guidesUrl": "https://github.com/jishnupramod/agentic-cinema-studio/tree/main/docs"
```

Run `npm test` and `npm run build`, check `dist/install.sh` is the repo's `scripts/install.sh`, and deploy. The page
then shows the install line with a Copy button and links GitHub and the guides, and `/install.sh` serves the
installer. When the story is on YouTube, set `youtubeUrl` too: the page links it under the video (a link, never an
embed).
