# Report style reference

Reference supplied by Mustafa Tarek: `technical-report.pdf` (four pages).
The sample has two core technical pages followed by two evidence appendices.
Its subject matter and screenshots are not copied into this project's report.

## Writing and structure

- Short introduction stating what the system does, followed by the measured result.
- Four main sections: architecture/design; state/recovery; execution/results;
  tradeoffs/limitations/reproduction.
- Concrete implementation decisions and their consequences; measured numbers
  appear beside their interpretation.
- One compact architecture diagram and a results table in the main text.
- Setup commands, module inventories, full data cardinalities and investigation
  history stay in repository documentation rather than the report narrative.
- Evidence figures can occupy separate appendices when the PDF is produced.

The revised `report-content.md` follows this structure. It retains the material
SF20 population anomaly, the Q65 validation distinction, and preprocessing costs.

## Observed typography and page treatment

These values were read from the sample PDF's embedded font resources/text:

| Element | Sample setting |
| --- | --- |
| Page | US Letter, 612 × 792 pt |
| Title | Times New Roman Bold, 15 pt, centered |
| Subtitle | Times New Roman Bold Italic, 11.5 pt, centered |
| Body | Times New Roman, 10.45 pt, justified |
| Section headings | Times New Roman Bold, 11.5 pt, uppercase, rule below |
| Inline code | Courier, 8.8 pt |
| Main results table | Approximately 9 pt |
| Figure captions | Times New Roman Italic, 8.5 pt |
| Header | Centered author/repository, horizontal rule |
| Footer | Centered page number |

The completed PDF embeds Liberation Serif, the installed fallback for unavailable
Times New Roman. The substitution is recorded in `build-manifest.json`; no exact
Times New Roman font identity is claimed. All four serif styles are embedded.

The renderer now reads the compact reviewed Markdown. Two main pages retain its
four engineering sections; a third evidence page holds measured figures, actual
dataset counts, reproduction links and references. No group members are added.
