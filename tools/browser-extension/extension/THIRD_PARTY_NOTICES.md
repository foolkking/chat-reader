# Third-party notices

Markdown code-fence sizing and KaTeX annotation extraction are adapted from approaches in otaliptus/chatgpt-markdown-exporter, reviewed 2026-10-12:
https://github.com/otaliptus/chatgpt-markdown-exporter/blob/main/content.js
MIT, Copyright (c) 2026 Talip. Full license: licenses/otaliptus-MIT.txt.

JSZip is bundled locally for ZIP creation. Its version and copyright are recorded in the jszip.min.js header; license is in licenses/JSZip-LICENSE.md. marked v15.0.12 (marked.min.js, unmodified) is bundled locally to turn Markdown into the HTML export's page. MIT, Copyright (c) 2018+ MarkedJS and 2011-2018 Christopher Jeffrey. License: licenses/marked-LICENSE.md. The PDF print page (print.html) bundles the same marked release as marked.umd.js. 

Card icons are the shapes of Lucide icons (lucide-static 1.48.0, 211 icons, embedded in dil-render.js by scripts/build-icons.cjs). ISC, Copyright (c) 2026 Lucide Icons and Contributors. License: licenses/lucide-LICENSE.txt.

No remote scripts are loaded. An exported HTML page loads only map tiles from tile.openstreetmap.org when the reader is online and the map option was on.

Reader static-capture integration (2026-12-04): reuses this repository's MIT DIL renderer and
AppBlock raster capture harness; the independent private extension previously omitted them.
Native learning-widget DOM/style rasterization is adapted from
letheli710/chat-intelligent-ui-exporter, reviewed at 0a37146972131288645f2a4638fb0af5c2472bac.
The box/row direction correction is from 9c1a0aa at that upstream.
Copyright (c) 2026 letheli710; see the root LICENSE. Reader does not use the upstream
unbounded scrolling, shared-link creation or executable HTML export. It strips
source-authored AppBlock scripts and adds a no-network, opaque sandbox and
terminable DIL compiler Worker. Only static PNG/text are sent to Reader.

Reader Markdown-ZIP alignment (2026-12-05): the DIL component/text renderer,
resolved-data/literal recovery, alternate-state Markdown, and UI/interpreter
image preparation are adapted from the same upstream MIT commit above.
Save-only native viewport capture uses verified source identity and restores
the reading anchor. PNG/text and original resource bytes use Reader's own
streaming archive/upload/receipt contract; no source programs are sent to Reader.

The exporter implementation is a new prototype. The previously installed proprietary ChatGPT Exporter has not been copied.
