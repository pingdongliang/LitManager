# LitManager

A literature manager for Windows, with a Word add-in for citations.

Made by Pingdong Liang.

## Download

Get **LitManager-Setup-x.y.z.exe** from the [latest release](https://github.com/pingdongliang/LitManager/releases/latest) and run it.

- Close Word before installing.
- The installer is not code-signed yet, so Windows may show "Windows protected your PC". Click **More info**, then **Run anyway**.
- Setup installs for all users in Program Files (administrator approval), or "for me only" without administrator rights.
- On first start, choose a folder for your library. The two small language models for suggestions (about 220 MB) download the first time.
- New versions show an **Update** button in the status bar. Run the new installer over the old one; your library and settings are kept.

Requirements: Windows 10 or 11 (64-bit). The Word add-in needs desktop Word (Microsoft 365 or Office 2016 and later).

## What it does

- **Adding papers:** drop PDFs on the window or save them into the library's Inbox folder. Each paper is identified from its DOI, title or file name and completed from Crossref, PubMed and OpenAlex. Duplicates are detected.
- **Organizing:** collections, tags, and labs found automatically from authorship (last or corresponding author).
- **Search:** titles, authors, abstracts, notes and the full text of every PDF; a separate search over Methods sections.
- **References:** each paper's reference list, with free PDFs to download, and a citation map of a lab or collection.
- **Supplementary files:** matched to their paper automatically.
- **Word:** insert citations and a bibliography in about 10,000 journal styles; suggest references for a sentence from your library, PubMed and OpenAlex, with the supporting passage; convert Zotero, Mendeley and EndNote citations.
- **Import and export:** Zotero RDF, RIS, BibTeX, EndNote XML and CSL-JSON.

Your library stays on your computer. The matching for suggestions runs locally.

## License

Copyright © 2026 Pingdong Liang

LitManager is free software under the GNU Affero General Public License v3.0; see [LICENSE](LICENSE).
It uses PyMuPDF (AGPL), Qt for Python (LGPL) and citeproc-js (CPAL/AGPL).
