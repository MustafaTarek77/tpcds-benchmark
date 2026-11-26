"""Build the report and figures from audited experiment JSON, without rerunning SQL."""

import argparse
import csv
import html
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, PageBreak

from recoverable.storage import file_hash, atomic_json

ROOT = Path(__file__).resolve().parents[1]


def build(summary_path, output_dir):
    data = json.loads(summary_path.read_text())
    if data["status"] != "COMPLETE" or len(data["scales"]) != 4:
        raise ValueError("Report requires a completed audited four-scale experiment")
    output_dir.mkdir(parents=True, exist_ok=True)
    figures = output_dir / "figures"
    figures.mkdir(exist_ok=True)
    rows = data["scales"]
    scales = [row["scale"] for row in rows]
    original = [next(x for x in row["comparison"]["layouts"] if x["id"] == "original") for row in rows]
    candidate = [next(x for x in row["comparison"]["layouts"] if x["id"] != "original") for row in rows]
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})

    def save(name):
        plt.tight_layout()
        for suffix in ("png", "svg"):
            plt.savefig(figures / f"{name}.{suffix}", dpi=180)
        plt.close()

    plt.figure(figsize=(7, 3.1))
    for values, label, color in [(original, "Original", "#345995"), (candidate, "Date + item order", "#e07a5f")]:
        medians = [row["median_weighted_ms"] / 1000 for row in values]
        errors = [[median - row["min_weighted_ms"] / 1000 for median, row in zip(medians, values)],
                  [row["max_weighted_ms"] / 1000 - median for median, row in zip(medians, values)]]
        plt.errorbar(scales, medians, yerr=errors, marker="o", capsize=3, label=label, color=color)
    plt.xlabel("Scale factor"); plt.ylabel("Measured workload time (s)")
    plt.title("Median weighted workload; bars show observed round range")
    plt.legend(); save("workload-runtime")

    plt.figure(figsize=(7, 3.0))
    width = .35
    positions = list(range(4))
    plt.bar([x-width/2 for x in positions], [row["dataset"]["database"]["bytes"] / 1024**3 for row in rows], width, label="Loaded source")
    plt.bar([x+width/2 for x in positions], [row["database_bytes"] / 1024**3 for row in candidate], width,
            label="Rebuilt artifact (allocator history retained)", color="#e07a5f")
    plt.xticks(positions, [f"SF{x}" for x in scales]); plt.ylabel("Observed file size (GiB)")
    plt.legend(fontsize=8); save("database-files")

    plt.figure(figsize=(7, 3.1))
    generate = [next(x["wall_seconds"] for x in row["dataset"]["phases"] if x["phase"] == "generate") for row in rows]
    load = [next(x["wall_seconds"] for x in row["dataset"]["phases"] if x["phase"] == "load") for row in rows]
    plt.bar(positions, generate, label="Generation command")
    plt.bar(positions, load, bottom=generate, label="Load command", color="#e07a5f")
    plt.xticks(positions, [f"SF{x}" for x in scales]); plt.ylabel("Wall time (s)"); plt.legend()
    plt.title("Separate phase commands, including startup/cache verification")
    save("preparation-time")

    fig, ax = plt.subplots(figsize=(7, 1.65))
    names = ["BenchBox\ngeneration", "Frozen SQL\n+ journal", "Dynamic votes\n+ fixed pair", "Paired runs\n+ validation", "Audited\nreport"]
    for index, name in enumerate(names):
        ax.text(index, 0, name, ha="center", va="center", fontsize=9,
                bbox={"boxstyle": "round,pad=.45", "facecolor": "#eaf0f8", "edgecolor": "#345995"})
        if index < 4:
            ax.annotate("", xy=(index+.72, 0), xytext=(index+.35, 0), arrowprops={"arrowstyle": "->", "color": "#345995"})
    ax.set_xlim(-.6, 4.6); ax.set_ylim(-.6, .6); ax.axis("off"); save("architecture")

    fonts = Path("/usr/share/fonts/truetype/dejavu")
    if (fonts / "DejaVuSans.ttf").exists():
        pdfmetrics.registerFont(TTFont("Project", str(fonts / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("ProjectBold", str(fonts / "DejaVuSans-Bold.ttf")))
    else:
        pdfmetrics.registerFontFamily("Helvetica")
    normal = "Project" if "Project" in pdfmetrics.getRegisteredFontNames() else "Helvetica"
    bold = "ProjectBold" if normal == "Project" else "Helvetica-Bold"
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("BodyProject", fontName=normal, fontSize=9.4, leading=14, spaceAfter=9))
    styles.add(ParagraphStyle("HeadingProject", fontName=bold, fontSize=14, leading=19, spaceBefore=12, spaceAfter=8))
    styles.add(ParagraphStyle("TitleProject", fontName=bold, fontSize=23, leading=29, spaceAfter=18))
    styles.add(ParagraphStyle("CellProject", fontName=normal, fontSize=7.5, leading=10))
    story, markdown = [], []

    def title(text):
        story.append(Paragraph(html.escape(text), styles["TitleProject"])); markdown.extend([f"# {text}", ""])

    def heading(text):
        story.append(Paragraph(html.escape(text), styles["HeadingProject"])); markdown.extend([f"## {text}", ""])

    def paragraph(text):
        story.append(Paragraph(html.escape(text), styles["BodyProject"])); markdown.extend([text, ""])

    def table(headers, body):
        content = [[Paragraph(html.escape(str(value)), styles["CellProject"]) for value in row] for row in [headers, *body]]
        tab = Table(content, colWidths=[505 / len(headers)] * len(headers), repeatRows=1, hAlign="LEFT")
        tab.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#eaf0f8")),
                                 ("VALIGN", (0,0), (-1,-1), "TOP"), ("GRID", (0,0), (-1,-1), .25, colors.HexColor("#ccd4de")),
                                 ("TOPPADDING", (0,0), (-1,-1), 5), ("BOTTOMPADDING", (0,0), (-1,-1), 5)]))
        story.extend([tab, Spacer(1, 10)])
        markdown.extend(["| " + " | ".join(map(str, headers)) + " |", "| " + " | ".join(["---"] * len(headers)) + " |",
                         *["| " + " | ".join(map(str, row)) + " |" for row in body], ""])

    def figure(name, caption, height=220):
        story.append(Image(str(figures / f"{name}.png"), width=505, height=height))
        paragraph(caption); markdown.extend([f"![{caption}](figures/{name}.png)", ""])

    def page():
        story.append(PageBreak())

    title("TPC-DS on DuckDB: reproducible execution and a workload-driven layout advisor")
    paragraph("INFO-H419 Data Warehouses — Part I | Mohamed Samir | 26 November 2026")
    heading("Abstract")
    paragraph(f"This project extends pinned BenchBox tooling with durable query-level recovery and a transparent physical-layout advisor. "
              f"It evaluates four dataset scales {scales}, with reference SF{data['reference_scale']} selected by measured capacity probes under declared budgets. "
              f"The final experiment contains {data['successful_final_executions']:,} successful query executions. Each scale compares the original layout "
              "with a store_sales copy ordered by sold date and item, using frozen SQL and paired repeated runs. Recommendations consider workload latency, "
              "individual query regressions and preprocessing cost. Faster aggregate execution does not automatically imply a recommendation. "
              "Result values and independent raw-data aggregates are checked separately from performance measurements.")
    paragraph("The work is an educational partial reproduction. It does not execute the full official throughput/maintenance procedure, use official qualification "
              "parameters, or report a certified TPC-DS metric. The reference is the largest tested feasible scale within explicit time, memory and disk budgets; "
              "it is not an absolute hardware limit.")
    table(["Evidence", "Outcome"], [["Final scale factors", ", ".join(map(str, scales))],
          ["Timed SQL executions", f"{data['successful_final_executions']:,}, all successful"],
          ["Candidate", "store_sales: ss_sold_date_sk, ss_item_sk; ASC NULLS LAST"],
          ["Code and measurements", "Pinned upstream; archived experiment code; hashed SQL/databases and checksummed journals"]])
    page()

    heading("1. Scope, baseline and contribution")
    paragraph("The warehouse and SQL originate from BenchBox v0.5.1 at commit 91d357a1a2e4a6f327e7f14717c98470e3aa2f79, with its bundled TPC-DS 4.0.0 tools. "
              "DuckDB 2.0.0 is the embedded execution engine; Python 3.12.3 and the package environment are pinned. The BenchBox Python project is MIT licensed; "
              "bundled TPC tooling retains its separate notices. Upstream code is installed from its exact commit rather than copied into this project's source. [1,2]")
    paragraph("The course asks for an upstream-based reproduction, assessment of the delta, four sizes relative to a feasible reference, and a PDF plus reproduction ZIP. "
              "TPC-DS models a retail decision-support warehouse. Its Version 4 published scale points start at SF1000; our much smaller datasets are exploratory. "
              "The official procedure includes throughput, maintenance and qualification steps beyond these single-user experiments. [1]")
    table(["Component", "Upstream / engine", "Project extension"], [
        ["Data and SQL", "BenchBox bundled dsdgen/dsqgen", "Frozen selected SQL and input fingerprints"],
        ["Execution", "DuckDB SQL; BenchBox native runner/results", "Process deadlines, durable attempt chain, explicit resume/retry and performance eligibility"],
        ["Physical layout", "DuckDB zonemaps; BenchBox static tuning profiles and sort DDL", "Scope-aware dynamic votes, bounded candidate shortlist, isolated validated construction"],
        ["Selection", "Existing profiling and tuning facilities", "Repeated controlled comparison with explicit regression/amortization gates and held-out validation"]])
    figure("architecture", "Figure 1. Flow from upstream generation to auditable measurements and report.", 125)
    paragraph("Neither SQL parsing nor sorting is claimed as a new database algorithm. The contribution is an inspectable end-to-end experimental advisor plus a recovery layer. "
              "DSB provides related motivation for evaluating workload-driven systems, including parameter diversity and tuning costs; this project uses TPC-DS generation, not DSB data or templates. [4]")
    page()

    heading("2. Execution and advisor architecture")
    paragraph("Preparation freezes one SELECT per query part and fingerprints the database, SQL, runtime and runner code. A Linux worker holds a read-only DuckDB connection. "
              "The coordinator journals a start before dispatch and an outcome after complete retrieval. The checksummed append-only journal is authoritative; JSON state and CSV reports "
              "are derived. SIGTERM/SIGKILL, worker crashes, torn writes and concurrent writers are covered by integration tests. Resume selects unfinished work; explicit retry appends "
              "another attempt without deleting the failure. Resumed, retried or restarted trials cannot qualify as uninterrupted performance comparisons.")
    paragraph("The analyzer uses pinned BenchBox's vendored SQLGlot to resolve aliases and simple pass-through scopes. Per query and column, only the strongest role votes: literal filter 4, "
              "filtered inner join 3, plain join 1, group/order 0.5, multiplied by declared workload weight. Ambiguous or unsupported lineage is reported instead of guessed. "
              "The initial shortlist keeps original plus three single keys and two co-occurring ordered pairs. Voting is heuristic; 95 of 103 initial parts had recorded analysis limits. "
              "A score is a proposal priority, not a selectivity or speedup prediction.")
    paragraph("A candidate is a whole-database verified copy with one table transactionally reinserted in the proposed order. The original definition and dependent views are retained; "
              "no ART index is added. Catalog definitions, all table counts and bidirectional EXCEPT ALL on the target verify construction. Initial rewrites support NOT NULL/CHECK targets "
              "without indexes/defaults and databases without foreign keys. Ordered data may improve the engine's automatic zonemap pruning, but useful speedup must be measured. [3]")
    paragraph("The date/item pair was fixed from the SF1/SF2 pilot before larger-scale and held-out evaluation. Final evaluation compares only this fixed candidate with the original, "
              "rather than selecting again from the final results. This bounds construction/search cost and avoids presenting the large-scale measurements as an independent candidate search.")
    heading("3. Machine and capacity protocol")
    paragraph(f"Machine: {data['machine']['cpu']}; {data['machine']['logical_cores']} logical CPUs; total RAM {data['machine']['memory']}. "
              f"Final runtime platform: {data['machine']['platform']}. Queries use four threads and a 4 GB DuckDB setting, which is not a hard total-process RSS limit.")
    paragraph("Capacity search doubles SF from 10. Each generation-plus-load receives 600 seconds, with a 25 GiB database cap and 100 GiB free-disk reserve. Successful loads must pass "
              "representative templates 4,14,23,64,95 under 30-second per-query deadlines. The search was bounded at the user's request to finish the project; "
              "larger datasets may work with more time or different resource settings. Native generator/load phase commands use fresh paths so cached generation is not mistaken for new work.")
    paragraph(data["capacity"]["scope"])
    table(["Probe SF", "Generation + load (s)", "Feasible", "Evidence"],
          [[probe["scale"], f"{probe['dataset']['wall_seconds']:.1f}", "Cancelled" if probe["feasible"] is None else str(probe["feasible"]),
            "Representative queries passed" if probe["feasible"] else probe.get("outcome", "Declared budget/size/disk/query condition failed")] for probe in data["capacity"]["probes"]])
    page()

    heading("4. Four-scale measurement protocol")
    paragraph("The four final sizes are exactly 0.1, 0.2, 0.5 and 1.0 times the selected reference. Both layouts receive ANALYZE on every physical table in separate measurement copies. "
              "Four paired rounds alternate layout order. Each reader gets one full warmup and one measured pass, with the same frozen seed-42 SQL, fixed query order, four threads, "
              "4 GB memory setting and 30-second deadlines. OS caches are not flushed. There are 99 template IDs and 103 SQL parts because four templates expand into a/b parts. "
              "Each scale therefore executes 2 layouts × 4 rounds × 2 passes × 103 parts = 1,648 SQL statements.")
    paragraph("Latency includes execute and fetch-to-completion, excluding startup, IPC and durable logging. The workload statistic is the median of round totals, with all part weights equal to one. "
              "Observed minimum/maximum round totals are shown as ranges, not confidence intervals. Query gates use per-query medians. Timeout/failure samples are never replaced with their deadline "
              "or silently dropped; any incomplete comparison has no recommendation.")
    paragraph("A candidate must reduce median workload time by at least 5%, have no query slowdown exceeding both 25% and 2 ms, and amortize incremental preprocessing within 100 workload runs. "
              "Among eligible layouts, minimize median workload time plus incremental build cost divided by expected repeats. Preprocessing includes copy, rewrite, validation and statistics refresh; "
              "common original preprocessing is subtracted. These rules were retained throughout validation and are not statistical significance tests.")
    table(["SF", "Total rows", "store_sales rows", "Loaded GiB"],
          [[row["scale"], f"{row['dataset']['total_rows']:,}", f"{row['dataset']['table_rows']['store_sales']:,}",
            f"{row['dataset']['database']['bytes']/1024**3:.3f}"] for row in rows])
    figure("preparation-time", "Figure 2. Measured phase-command wall time; load includes startup and cached-file verification.")
    page()

    heading("5. Measured performance and decisions")
    figure("workload-runtime", "Figure 3. Within-scale layout comparison. Different scales have different data volumes; compare gains against each scale's own original.")
    table(["SF", "Original median (s)", "Date/item median (s)", "Workload gain", "Regressed queries", "Recommendation"],
          [[scale, f"{a['median_weighted_ms']/1000:.3f}", f"{b['median_weighted_ms']/1000:.3f}",
            f"{b['runtime_improvement_percent']:.1f}%", ", ".join(b["regressed_query_ids"]) or "None",
            row["comparison"]["recommended_layout"]] for scale, a, b, row in zip(scales, original, candidate, rows)])
    paragraph("A positive workload gain means a lower total median latency. The recommendation additionally reflects individual-query and cost constraints. Keeping the original is a valid advisor outcome; "
              "it does not establish that every proposed order is useless. Conversely, a lower aggregate runtime is not a guarantee for all queries or future workloads. The full per-query CSV and JSON retain "
              "the decision reasons so another user can evaluate the tradeoff without silently changing the policy.")
    table(["SF", "Incremental preprocessing (s)", "Break-even workloads", "Amortized workload (s)"],
          [[scale, f"{row['incremental_build_seconds']:.2f}", row["break_even_workload_runs"] or "No measured saving",
            f"{row['amortized_ms_per_workload']/1000:.3f}"] for scale, row in zip(scales, candidate)])
    page()

    heading("6. Storage, correctness and follow-up evidence")
    figure("database-files", "Figure 4. Actual source/rebuilt file bytes. Copy-plus-delete/insert retains allocator history; these are not compact-layout storage-efficiency estimates.")
    table(["SF", "Raw-value passes", "Deterministic variant passes", "Independent input aggregates"],
          [[row["scale"], row["values"]["status_counts"].get("PASS", 0), row["values"]["status_counts"].get("PASS_DETERMINISTIC_VARIANT", 0),
            "Count, quantity and net-paid cents match"] for row in rows])
    paragraph("Validation retrieves both layouts' actual result rows outside timed runs. Names/types, exact non-floating values, duplicate multiplicities and NULLs are compared as unordered bags; "
              "floating values use relative 1e-6 and absolute 1e-8 tolerances with one-to-one matching. If a root ORDER BY/LIMIT returns different tied rows, a separately recorded validation-only variant "
              "appends all output ordinals as tie-breakers. Its status is distinct from a raw-value pass, and benchmark SQL is never changed. An independent Python parser also decompresses every generated "
              "store_sales row and checks count, quantity sum and exact money cents against DuckDB. These checks provide layout/load evidence, not an independent official answer oracle.")
    paragraph("Before the final experiment, all 412 value comparisons across SF1/SF2 and seeds 42/123 passed directly. The old Q37 (SF1), Q90 and Q91 (SF2) slowdown flags did not reproduce in selected-query "
              "20-block diagnostics. All three avoid store_sales and had identical EXPLAIN plans across layouts; Q19 uses the target and had a different plan. Selected-query warmup differs from a full workload, "
              "so this does not prove that the old flags were noise: cache interactions remain possible.")
    heldout = [row for row in data["followups"] if row["mode"] == "holdout"]
    table(["Held-out seed", "SF", "Observed workload gain", "Recommendation"],
          [[123, row["scale"], f"{next(x for x in row['layouts'] if x['id'] != 'original')['runtime_improvement_percent']:.1f}%", row["recommended_layout"]] for row in heldout])
    paragraph("SF2's interrupted held-out run was discarded for uninterrupted comparison and rerun fresh. The OS kernel changed overnight from 7.0.0-43 to 7.0.0-44 while Python, engine, upstream and runner code "
              "stayed pinned. That platform change is recorded explicitly; historical timings are not pooled with the final current-kernel experiment.")
    page()

    heading("7. Limitations, reproducibility and conclusion")
    paragraph("The experiment has one machine, bounded resources, four repeated final rounds and limited parameter diversity. Timing ranges reveal variation; neither the 5% gate nor diagnostic repeatability "
              "labels establish statistical significance. The advisor targets one fact table, uses conservative incomplete SQL lineage and fixed heuristic weights, and does not estimate selectivity or search "
              "joint multi-table designs. Sorted insertion is not proof of pruning; query-plan changes and memory/cache effects can contribute. Build time and observed file allocation are included, but compact "
              "storage and long-term refresh maintenance are not evaluated. Only same-engine layout equality and independent aggregate sanity are checked; complete qualification remains outside scope.")
    paragraph("Reproduction starts with Python 3.12 on Linux, requirements-lock.txt and optional requirements-report.txt. baseline/README.md documents the pinned tooling. scripts/final_experiments.py runs "
              "capacity then four-scale experiments; collect_evidence.py audits journals, frozen SQL, databases and code snapshots; build_report.py renders these tables/figures. The ZIP includes source, tests, "
              "report and compact evidence; generated warehouse data, database files, credentials and the virtual environment are excluded. Fresh paths prevent generation-cache bias, and interrupted trials "
              "must be rerun in new directories. Exact commands and software-validation results are included with the submission.")
    paragraph("The resulting contribution is a reproducible decision process: derive explainable candidates from the actual workload, construct isolated equivalent layouts, measure them under declared conditions, "
              "and report an auditable recommendation with failure, regression and preprocessing costs. The recovery layer preserves incomplete attempts without relabelling retries as uninterrupted trials. "
              "The final recommendation is conditional on the measured workload and constraints; the data remains useful even when the conservative policy keeps the original.")
    heading("References")
    references = [
        "[1] Transaction Processing Performance Council. TPC-DS Standard Specification, Version 4.0.0, November 2024. https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DS_v4.0.0.pdf",
        "[2] BenchBox Project. BenchBox v0.5.1, commit 91d357a1a2e4a6f327e7f14717c98470e3aa2f79. https://github.com/BenchBox-dev/benchbox/tree/91d357a1a2e4a6f327e7f14717c98470e3aa2f79",
        "[3] DuckDB. Indexing and zonemap performance documentation, version 2.0. https://duckdb.org/docs/2.0/guides/performance/indexing",
        "[4] Ding, B., Chaudhuri, S., Gehrke, J., Narasayya, V. DSB: A Decision Support Benchmark for Workload-Driven and Traditional Database Systems. PVLDB 14(13), 3376–3388, 2021. https://vldb.org/pvldb/vol14/p3376-ding.pdf",
    ]
    for reference in references:
        paragraph(reference)
    page()
    heading("Appendix A. Loaded table cardinalities")
    names = sorted(rows[0]["dataset"]["table_rows"])
    table(["Table", *[f"SF{scale}" for scale in scales]],
          [[name, *[f"{row['dataset']['table_rows'][name]:,}" for row in rows]] for name in names])
    paragraph(f"Audited input: {summary_path.name}; SHA256 {file_hash(summary_path)}. Source run IDs, database/code fingerprints, per-round times, query medians and "
              "independent aggregate values are retained in the JSON/CSV evidence. Counts include the single-row dbgen_version metadata table alongside the 24 warehouse tables.")

    def footer(canvas, document):
        canvas.setFont(normal, 7)
        canvas.setFillColor(colors.HexColor("#586174"))
        canvas.drawString(45, 24, "Educational TPC-DS reproduction | DuckDB 2.0.0 | BenchBox pinned source")
        canvas.drawRightString(A4[0]-45, 24, str(document.page))

    pdf = output_dir / "tpcds-report.pdf"
    SimpleDocTemplate(str(pdf), pagesize=A4, leftMargin=45, rightMargin=45, topMargin=40, bottomMargin=40,
                      title="TPC-DS on DuckDB: reproducible execution and workload-driven layout advising", author="Mohamed Samir").build(story, onFirstPage=footer, onLaterPages=footer)
    (output_dir / "report.md").write_text("\n".join(markdown))
    atomic_json(output_dir / "build-manifest.json", {"input": str(summary_path), "input_sha256": file_hash(summary_path),
                "builder_sha256": file_hash(__file__), "pdf_sha256": file_hash(pdf),
                "figures": {path.name: file_hash(path) for path in figures.iterdir()}})
    return pdf


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, default=Path("results/summaries/final-evaluation-20261126.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("report"))
    args = parser.parse_args()
    print(build(args.summary, args.output_dir))
