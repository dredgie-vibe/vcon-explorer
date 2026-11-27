# vCon Explorer

A single-page viewer for vCon (virtual conversation) JSON records. It shows a library of sample conversations, filters and analytics across them, detailed views of each conversation, and short educational pages on the format.

The live site is served from GitHub Pages. The whole viewer is one file, `index.html`, with no build step.

## What is here

- `index.html` is the viewer: discovery, library, analytics, conversation detail (timeline, structure and JSON views), Learn, and Import.
- `index.json` is the manifest the viewer reads first. It lists each sample file.
- `vcon-*.json` are the sample conversations. They are synthetic. Names, numbers and organisations are invented.
- `education.json` holds the editorial titles, summaries and categories shown on the cards.
- `media/` holds the attached recordings, documents and packet captures that some samples reference. The media folder is not published to GitHub Pages, so links to it point to the repository on GitHub.
- `_index.py` rebuilds `index.json` by scanning the vCon files. Run it after you add or change a sample.
- `_generate.py` and the other `_make_*.py` scripts generate the samples and their media.

## Running locally

The viewer loads its data with `fetch()`, which browsers block for `file://` URLs. Serve the folder instead:

    python3 -m http.server 8000

Then open `http://localhost:8000/`.

## Publishing

Commit the changed files and push to `main`. GitHub Pages re-serves the site within a few minutes. `upload_to_github.py` uploads the `.json`, `.html` and `.py` files in the folder; it does not upload `media/`.

## Pages in the viewer

Discover is the landing page with category entry points. Explore lists every conversation, filterable by extension, channel, quality, form and text. Analytics shows aggregate charts across the corpus and can share its filters as links. Each conversation has Timeline, Structure and JSON tabs. Learn has short explanations of anatomy, redaction, consent, encryption, SIP call flow, SCITT receipts, and storage and quality trade-offs.

## Importing a file

Import opens a vCon JSON file from your computer. The file is read by your browser only. It is not uploaded, and it is cleared when you reload the page. Files over 5 MB are not read.

The report separates two kinds of check. Schema checks test the structure this explorer expects from core-05: required fields, types, and party and event references. They are not the official schema validator. Heuristic checks are pattern checks, such as unknown extension names, transfers without a target, and credential-like strings. They can miss problems and can flag valid content.

A file with a version other than 0.5.0 is reported as an unrecognised version, and its schema checks may not apply. Encrypted envelopes are reported but not opened. A file whose uuid matches a sample is not replaced.

## Dark theme

The header button switches between light and dark. Your choice is remembered in this browser. Without a choice, the page follows the system setting.

## Standards status

The vCon core format and its extensions (CC, WTF, SIP signalling, lifecycle, AI agent) are IETF work in progress, and some of the draft extensions are experimental. The viewer labels them as drafts. Check the IETF datatracker for current status before relying on any of them.

## Known limits

Sample JSON still contains example domains and vendor strings from earlier versions. These are not yet removed, and removing them could break hashed or signed content. The viewer has been tested in Node with stubbed DOM calls, but not yet in a browser across browsers or inside an iframe. The dark theme is generated from the light styles and has not been reviewed on every screen.
