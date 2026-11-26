"""Render the reviewed Markdown in the user's compact technical-report style."""

import argparse
import html
import json
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from reportlab.graphics.shapes import Drawing, Rect, String, Line, Polygon
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image,
    PageBreak, Flowable, HRFlowable, Preformatted,
)

from recoverable.storage import atomic_json, file_hash

ROOT = Path(__file__).resolve().parents[1]
WIDTH = letter[0] - 129


def fonts():
    """Use full local fonts, never extract restricted subsets from the reference PDF."""
    candidates = [
        (Path('/mnt/c/Windows/Fonts'), ['times.ttf', 'timesbd.ttf', 'timesi.ttf', 'timesbi.ttf'], 'Times New Roman'),
        (Path('/usr/share/fonts/truetype/liberation'), ['LiberationSerif-Regular.ttf', 'LiberationSerif-Bold.ttf',
          'LiberationSerif-Italic.ttf', 'LiberationSerif-BoldItalic.ttf'], 'Liberation Serif'),
    ]
    for directory, names, family in candidates:
        paths = [directory / name for name in names]
        if all(path.is_file() for path in paths):
            registered = ['ReportSerif', 'ReportSerifBold', 'ReportSerifItalic', 'ReportSerifBoldItalic']
            for name, path in zip(registered, paths):
                pdfmetrics.registerFont(TTFont(name, str(path)))
            pdfmetrics.registerFontFamily('ReportSerif', normal=registered[0], bold=registered[1],
                                          italic=registered[2], boldItalic=registered[3])
            return family, {str(path): file_hash(path) for path in paths}
    raise RuntimeError('No complete Times New Roman or Liberation Serif font family available')


def inline(text):
    text = html.escape(text)
    def link(match):
        label, target = match.groups()
        target = html.unescape(target)
        if target.startswith('../'):
            target = 'https://github.com/MustafaTarek77/tpcds-benchmark/blob/main/' + target[3:]
        return f'<link href="{html.escape(target, quote=True)}" color="#0645ad">{label}</link>'
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', link, text)
    text = re.sub(r'`([^`]+)`', r'<font name="Courier" size="8.8">\1</font>', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', text)
    text = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<i>\1</i>', text)
    return text


class Section(Flowable):
    _ZEROSIZE = False
    def __init__(self, text):
        Flowable.__init__(self)
        self.text = text
        self.keepWithNext = True
    def wrap(self, available_width, available_height):
        self.width = available_width
        return available_width, 21
    def draw(self):
        self.canv.setFont('ReportSerifBold', 11.5)
        self.canv.drawString(0, 7, self.text)
        self.canv.setLineWidth(.45)
        self.canv.line(0, 2, self.width, 2)
    def getSpaceBefore(self):
        return 5
    def getSpaceAfter(self):
        return 4


def architecture():
    drawing = Drawing(WIDTH, 66)
    labels = ['BenchBox\ngeneration', 'Source DB\n+ frozen SQL', 'Workload\nvotes', 'Validated\nlayout copies', 'Query runner\n+ journal', 'Cost/regression\ndecision']
    box, gap, y = 68, 15, 26
    for index, label in enumerate(labels):
        x = index * (box + gap)
        drawing.add(Rect(x, y, box, 30, fillColor=colors.HexColor('#fff4de'),
                         strokeColor=colors.HexColor('#b5a994'), strokeWidth=.45))
        for line_index, line in enumerate(label.split('\n')):
            drawing.add(String(x + box/2, y + 18 - line_index*9, line, textAnchor='middle',
                               fontName='ReportSerif', fontSize=7.7))
        if index < len(labels)-1:
            drawing.add(Line(x+box, y+15, x+box+gap-2, y+15, strokeWidth=.6))
            drawing.add(Polygon([x+box+gap-2, y+15, x+box+gap-6, y+17, x+box+gap-6, y+13], fillColor=colors.black, strokeColor=None))
    drawing.add(String(0, 9, 'State: frozen SQL and manifests. History: durable attempts. Evaluation: paired measurements.',
                       fontName='ReportSerif', fontSize=8))
    return drawing


def figures(data, destination):
    destination.mkdir(parents=True, exist_ok=True)
    rows = data['scales']
    plt.rcParams.update({'font.family':'DejaVu Serif', 'font.size':9,
                         'axes.spines.top':False, 'axes.spines.right':False})
    generated = []
    fig, ax = plt.subplots(figsize=(7.2, 2.5))
    for original, label, marker, color in [(True, 'Original', 'o', '#345995'), (False, 'Date + item', 's', '#ba6045')]:
        values = [next(item for item in row['comparison']['layouts'] if (item['id']=='original')==original) for row in rows]
        medians = [item['median_weighted_ms']/1000 for item in values]
        errors = [[median - item['min_weighted_ms']/1000 for median,item in zip(medians,values)],
                  [item['max_weighted_ms']/1000 - median for median,item in zip(medians,values)]]
        ax.errorbar([row['scale'] for row in rows], medians, yerr=errors, marker=marker, capsize=3, label=label, color=color)
    ax.set_xlabel('Nominal scale factor (table populations differ)')
    ax.set_ylabel('Workload time (s)')
    ax.set_xticks([row['scale'] for row in rows]); ax.legend(frameon=False)
    fig.tight_layout()
    for extension in ('png','svg'):
        path=destination/f'workload-runtime.{extension}';fig.savefig(path,dpi=200);generated.append(path)
    plt.close(fig)
    fig,ax=plt.subplots(figsize=(7.2,2.4))
    values=[next(item for item in row['comparison']['layouts'] if item['id']!='original') for row in rows]
    positions=list(range(len(rows)))
    bars=ax.bar(positions,[item['incremental_build_seconds'] for item in values],width=.55,color='#345995')
    ax.set_xticks(positions,[f"SF{row['scale']}" for row in rows])
    ax.set_ylabel('Incremental preparation (s)')
    for bar,item in zip(bars,values):
        ax.annotate(f"{item['incremental_build_seconds']:.1f}s / {item['break_even_workload_runs']} repeats",
                    (bar.get_x()+bar.get_width()/2,bar.get_height()),xytext=(0,5),textcoords='offset points',ha='center',fontsize=8)
    ax.set_ylim(0,max(item['incremental_build_seconds'] for item in values)*1.2)
    fig.tight_layout()
    for extension in ('png','svg'):
        path=destination/f'preparation-cost.{extension}';fig.savefig(path,dpi=200);generated.append(path)
    plt.close(fig)
    return generated


def build(summary_path, output_dir, content_path=None):
    content_path = content_path or ROOT/'report/report-content.md'
    data=json.loads(summary_path.read_text());text=content_path.read_text()
    if data['status']!='COMPLETE' or len(data['scales'])!=4:
        raise ValueError('Report requires a complete audited four-scale summary')
    if '**Author:** Mustafa Tarek' not in text:
        raise ValueError('Reviewed content must identify Mustafa Tarek as author')
    if re.search(r'\b[0-9a-fA-F]{40}\b',text):
        raise ValueError('Commit hashes must not appear in the report content')
    output_dir.mkdir(parents=True,exist_ok=True)
    family,font_hashes=fonts()
    generated=figures(data,output_dir/'figures')
    body=ParagraphStyle('body',fontName='ReportSerif',fontSize=10.45,leading=12.25,
                        alignment=TA_JUSTIFY,spaceAfter=5,allowWidows=0,allowOrphans=0)
    center=ParagraphStyle('center',parent=body,alignment=TA_CENTER,spaceAfter=2)
    title=ParagraphStyle('title',parent=center,fontName='ReportSerifBold',fontSize=15,leading=17.5,spaceAfter=4)
    subtitle=ParagraphStyle('subtitle',parent=center,fontName='ReportSerifBoldItalic',fontSize=11.5,leading=14,spaceAfter=4)
    caption=ParagraphStyle('caption',parent=body,fontName='ReportSerifItalic',fontSize=8.5,leading=10.3,alignment=0,spaceAfter=7)
    cell=ParagraphStyle('cell',parent=body,fontSize=8.8,leading=10.2,alignment=0,spaceAfter=0)
    reference=ParagraphStyle('reference',parent=body,fontSize=8.8,leading=10.4,alignment=0,spaceAfter=4)
    code=ParagraphStyle('code',fontName='Courier',fontSize=8.8,leading=10)
    story=[]
    title_text=text.splitlines()[0][2:]
    story.extend([Paragraph(inline(title_text),title),
                  Paragraph('Technical Report — INFO-H419, Data Warehouses, Part I',subtitle),
                  Paragraph('<b>Author:</b> Mustafa Tarek',center),
                  Paragraph('<b>Repository:</b> <link href="https://github.com/MustafaTarek77/tpcds-benchmark" color="#0645ad">https://github.com/MustafaTarek77/tpcds-benchmark</link>',center),
                  HRFlowable(width=WIDTH,thickness=.8,spaceBefore=3,spaceAfter=8)])
    references=[]
    supporting=[]
    lines=text.splitlines();index=0;in_references=False
    while index<len(lines):
        line=lines[index].strip()
        if not line:
            index+=1;continue
        if line.startswith('# ') or line.startswith('*Technical Report') or line.startswith('**Author:') or line.startswith('**Repository:'):
            index+=1;continue
        if line=='## REFERENCES':
            in_references=True;index+=1;continue
        if line.startswith('## '):
            story.append(Section(line[3:]));index+=1;continue
        if line.startswith('```'):
            language=line[3:];block=[];index+=1
            while index<len(lines) and not lines[index].startswith('```'):
                block.append(lines[index]);index+=1
            story.append(architecture() if language=='mermaid' else Preformatted('\n'.join(block),code))
            index+=1;continue
        if line.startswith('|'):
            records=[]
            while index<len(lines) and lines[index].strip().startswith('|'):
                cells=[item.strip() for item in lines[index].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-+:?',item or ' ') for item in cells):records.append(cells)
                index+=1
            widths=[25,77,84,84,83,WIDTH-353]
            if len(records[0])!=6:widths=[WIDTH/len(records[0])]*len(records[0])
            tab=Table([[Paragraph(inline(item),cell) for item in row] for row in records],colWidths=widths,repeatRows=1,hAlign='LEFT')
            tab.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#eeeeee')),
                ('GRID',(0,0),(-1,-1),.35,colors.HexColor('#a8a8a8')),('VALIGN',(0,0),(-1,-1),'TOP'),
                ('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.extend([Spacer(1,3),tab,Spacer(1,5)]);continue
        paragraph=[]
        while index<len(lines) and lines[index].strip() and not lines[index].startswith(('## ','```','|')):
            paragraph.append(lines[index].strip());index+=1
        value=' '.join(paragraph)
        if in_references:
            references.append(value)
        elif value.startswith('Pinned requirements, tests,'):
            supporting.append(value)
        else:
            is_caption=value.startswith(('*Figure ','*Table '))
            story.append(Paragraph(inline(value),caption if is_caption else body))
    story.extend([PageBreak(),Section('APPENDIX A. MEASUREMENT EVIDENCE'),
                  Image(str(output_dir/'figures/workload-runtime.png'),width=WIDTH,height=160),
                  Paragraph('Figure 2. Measured workload medians; error bars show the observed minimum and maximum across four rounds, not confidence intervals. Compare layouts within each dataset; nominal SF does not imply monotonic growth of every table.',caption),
                  Spacer(1,5),Image(str(output_dir/'figures/preparation-cost.png'),width=WIDTH,height=150),
                  Paragraph('Figure 3. Incremental preprocessing relative to the copied control, including construction, exact validation and statistics preparation. Labels also show break-even workload repetitions under measured runtime savings.',caption)])
    overview=[['SF','Source DB (GiB)','Sales rows (M)','Inventory rows (M)']]
    for row in data['scales']:
        overview.append([str(row['scale']),f"{row['dataset']['database']['bytes']/1024**3:.3f}",
                         f"{row['dataset']['table_rows']['store_sales']/1e6:.2f}",f"{row['dataset']['table_rows']['inventory']/1e6:.2f}"])
    tab=Table([[Paragraph(item,cell) for item in row] for row in overview],colWidths=[35,140,145,WIDTH-320],hAlign='LEFT')
    tab.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#eeeeee')),('GRID',(0,0),(-1,-1),.35,colors.grey),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story.extend([tab,Spacer(1,4),Paragraph('Table 2. Actual populations and allocated source file sizes. Inventory shrinks at SF20; cross-scale workload changes are not explained by sales growth alone.',caption)])
    story.extend(Paragraph('<b>Reproduction.</b> '+inline(value),reference) for value in supporting)
    story.append(Section('REFERENCES'))
    story.extend(Paragraph(inline(value),reference) for value in references)
    pdf=output_dir/'tpcds-report.pdf'
    def footer(canvas,document):
        canvas.setFont('ReportSerif',8)
        canvas.drawCentredString(letter[0]/2,22,str(document.page))
    SimpleDocTemplate(str(pdf),pagesize=letter,leftMargin=58.5,rightMargin=58.5,topMargin=53,bottomMargin=42,
                      title=title_text,author='Mustafa Tarek',subject='INFO-H419 Part I Technical Report',
                      pageCompression=1).build(story,onFirstPage=footer,onLaterPages=footer)
    atomic_json(output_dir/'build-manifest.json',{'content':str(content_path),'content_sha256':file_hash(content_path),
        'summary':str(summary_path),'summary_sha256':file_hash(summary_path),'builder_sha256':file_hash(__file__),
        'author':'Mustafa Tarek','page_size':'US Letter','font_family':family,
        'font_substitution':family!='Times New Roman','font_files':font_hashes,'body_points':10.45,'effective_side_margin_points':64.5,
        'pdf_sha256':file_hash(pdf),'figures':{path.name:file_hash(path) for path in generated}})
    print(f'Rendered {pdf} using {family}; no SQL was executed.')
    return pdf


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary',type=Path,default=Path('results/summaries/final-evaluation-20261126.json'))
    parser.add_argument('--content',type=Path,default=Path('report/report-content.md'))
    parser.add_argument('--output-dir',type=Path,default=Path('report'))
    args=parser.parse_args()
    build(args.summary,args.output_dir,args.content)
