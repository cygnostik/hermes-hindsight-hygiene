# Notices

## Fonts

Both bundled fonts are SIL Open Font License 1.1; the full license text ships beside
each font file.

- `fonts/Oxanium-wght.woff2` — Oxanium, variable weight 200-800.
  Copyright 2019 The Oxanium Project Authors (https://github.com/sevmeyer/oxanium).
  License: `fonts/OFL-Oxanium.txt`. Used as the display face for titles and value copy.
- `fonts/DepartureMono-Regular.woff2` — Departure Mono, weight 400.
  Copyright 2022-2024 Helena Zhang (helenazhang.com).
  License: `fonts/OFL-DepartureMono.txt`. Used for terminal readouts, chips, and labels.

The fonts are embedded in generated PNG artwork only; they are not loaded by the plugin
at runtime and add nothing to prompt or tool schemas.

## Data

All terminal output shown in the launch artwork is verbatim stdout from
`docs/demo/*.txt`, produced by `scripts/make_demo_outputs.py` against a local mock of
the Hindsight REST API with synthetic fixture data (profiles `default`, `alpha`, `beta`).
No live service, credentials, or personal data are involved. Excerpts are marked with an
ellipsis where output continues, and every proof screenshot carries a
`SYNTHETIC FIXTURE DATA / VERBATIM STDOUT / docs/demo/*.txt` footer.

## Artwork license

The generated launch artwork (docs/media/*.png) and the compositor source in this
directory are part of this repository and covered by its MIT license. The fonts keep
their OFL terms; OFL fonts may be bundled, but neither font may be sold by itself.
