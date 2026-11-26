# Report

Store report sources and selected figures here. Describe scope, architecture,
baseline provenance, methods, machine limits, measured results, original
contributions, and limitations. Reference input run IDs for tables and figures.

The authoritative editable content is [report-content.md](report-content.md). It
contains the narrative, methods, measured tables, caveats, references, diagram and
planned figures. Numbers come from the audited versioned experiment summaries.

Mustafa Tarek supplied a previous technical report as the style reference. The
compact narrative structure and measured font settings are recorded in
[style-reference.md](style-reference.md). The revised content focuses on design,
results and tradeoffs, with detailed supporting material linked to the repository.

The final report is [tpcds-report.pdf](tpcds-report.pdf): two technical pages and
one evidence appendix, authored by **Mustafa Tarek** alone. It uses US Letter,
10.45 pt Liberation Serif body text and the sample's heading/header treatment.
Liberation Serif is the recorded local fallback for unavailable Times New Roman;
the PDF does not claim exact font identity with the reference.

`scripts/build_report.py` reads the reviewed Markdown and audited summary, renders
the architecture diagram and measurement figures, and records inputs/font hashes
in `build-manifest.json`. It does not rerun SQL or put commit hashes in the PDF.
`requirements-report.txt` supplies the optional rendering packages. The completed
ZIP is produced separately under ignored `deliverables/`.

Build intermediates belong in ignored `report/build/`; final submission archives
belong in ignored `deliverables/`.
