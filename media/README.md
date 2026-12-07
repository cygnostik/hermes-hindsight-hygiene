# Launch media

Reproducible generator for every launch image of the Hindsight Hygiene plugin. Nothing
is hand-edited: each export is composed by `promo.html` from the verbatim CLI stdout in
`docs/demo/*.txt` and rendered by `render_media.mjs` at exact pixel sizes.

## Regenerate everything

From the repository root:

```sh
node media/render_media.mjs            # all exports below into docs/media/
node media/render_media.mjs catalog    # only exports matching "catalog"
```

Requirements: Node 18+ (no npm dependencies), a Chromium-family browser (Chrome,
Chromium, or Edge; override with `HH_BROWSER=/path/to/browser`), and Pillow for the
post-processing gate. The only network traffic is a loopback HTTP server the driver
starts to serve this directory, because Chromium refuses to load local woff2 fonts
from `file://` URLs. The driver bakes the current `docs/demo/` stdout into
`promo.html`'s demo-data block before rendering, so the committed HTML always renders
the latest demo output.

## Exports, consumers, and safe-area bounds

| Export | Dimensions | Consumer | Essential-content bounds (source px) |
| --- | --- | --- | --- |
| `catalog-banner.png` | 1200x600 (2:1) | catalog `image`: Marketplace card (rendered 1.9:1, masked) and `/marketplace/hindsight-hygiene` detail hero | eyebrow/title/value/proof at x 312..888, y 137..328 (DOM-measured) |
| `social-preview.png` | 1280x640, opaque | GitHub repository Social preview (uploaded separately after approval) | full-frame composition, no crop surface |
| `readme-hero.png` | 1600x800 | README lead image | full-frame composition |
| `screenshot-isolation.png` | 1440x900 (16:10) | `screenshots:` gallery, README proof | full-frame composition |
| `screenshot-guard.png` | 1440x900 (16:10) | same | same |
| `screenshot-correction-and-gate.png` | 1440x900 (16:10) | same | same |

### Why the banner bounds are what they are

The Marketplace geometry (measured live on hermesagent.com, 2026-12-07, and recorded in
the launch skill's catalog contract) crops and masks one `image` in three places:

- the 1.9:1 card image inside an aspect-1.52 parent at opacity 0.8, with a vertical fade
  mask whose full-opacity band on a 1200x600 source is y 135..360;
- the right-anchored detail hero, whose visible rectangle varies from x 0..1200 at
  1440px wide down to x 292..908 at 390px wide (mobile), with left/bottom fades on
  desktop and a 35% wash on mobile;
- the featured carousel, if curated.

`promo.html` expresses the banner's core content column as fractions of the 2:1 frame
(`left 25% / width 50% / top 22.5% / height 32.5%`), which keeps the title, value prop,
and proof strip inside the intersection of all of the above at both 1200x600 and
1440x720. The bounds in the table are measured with DOM geometry (`Range`
client rects) after fonts load, not by eye. Remeasure the live site before each release;
the geometry is an observation, not a platform promise.

## Post-processing gate

`optimize_media.py` runs after every render. It verifies each export's pixel dimensions
and quantizes every PNG to a 256-colour palette in which the compositor's exact text
colours occupy reserved slots before Floyd-Steinberg dithering. Two reasons:

- every file must stay under the plugin scanner's 1 MB single-file cap (and GitHub's
  Social preview budget); the unquantized renders are ~1.4 MB;
- a plain adaptive palette silently drops rare accent colours (the mint `true` tokens
  repainted beige in an earlier iteration), so the exact key colours are forced into the
  palette and the dither handles the atmospheric gradients.

## Layout modes

`promo.html` selects its layout with a URL fragment: `#mode=catalog|social|hero|shot1|
shot2|shot3`. Every export is a recomposition at its own viewport, never a resize. The
compositor fits the display title and every terminal block to its box after the webfonts
load, so no text wraps awkwardly or clips; long stdout lines wrap like a narrow terminal
(`pre-wrap`), and curated excerpts end with a visible ellipsis and are labeled as
synthetic fixture data.

## Scan hygiene

This directory is dev tooling, not plugin runtime code. The compositor and docs are
plain text files with no network calls, no embedded binaries, and no owner-specific
paths; the fonts are OFL-licensed woff2 files with their license texts beside them (see
`NOTICE.md`); the driver is an ESM module that never enters the Python runtime. The
validator and the full pytest suite (including the repo-wide neutral-defaults scan) were
re-run with this tree in place and stay green.
