"""Genera docs/hoja_decisiones.pdf (y .docx intermedio temporal) desde docs/hoja_decisiones.md.
Uso: python docs/generar_hoja.py     (requiere python-docx y LibreOffice)
"""
import os, re, subprocess, tempfile
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

AQUI = os.path.dirname(os.path.abspath(__file__))
doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.59), Cm(27.94)
for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
    setattr(sec, m, Cm(1.8))
st = doc.styles["Normal"]
st.font.name = "Arial"; st.font.size = Pt(10); st.paragraph_format.space_after = Pt(4)
for nombre, tam in (("Heading 1", 14), ("Heading 2", 11)):
    h = doc.styles[nombre]
    h.font.name = "Arial"; h.font.size = Pt(tam); h.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
    rf = h.element.rPr.find(qn("w:rFonts"))
    for k in list(rf.attrib):
        del rf.attrib[k]
    rf.set(qn("w:ascii"), "Arial"); rf.set(qn("w:hAnsi"), "Arial")
    h.paragraph_format.keep_with_next = True


def runs(par, texto):
    for frag in re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)", texto):
        if not frag:
            continue
        if frag.startswith("**"):
            par.add_run(frag[2:-2]).bold = True
        elif frag.startswith("*"):
            par.add_run(frag[1:-1]).italic = True
        elif frag.startswith("`"):
            par.add_run(frag[1:-1]).font.size = Pt(9)
        else:
            par.add_run(frag)


def tabla(filas):
    t = doc.add_table(rows=0, cols=2); t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for clave, valor in filas:
        celdas = t.add_row().cells
        celdas[0].width, celdas[1].width = Cm(3.2), Cm(14.6)
        runs(celdas[0].paragraphs[0], clave); runs(celdas[1].paragraphs[0], valor)
        s = OxmlElement("w:shd"); s.set(qn("w:val"), "clear"); s.set(qn("w:fill"), "E7ECF3")
        celdas[0]._tc.get_or_add_tcPr().append(s)
    for i, gc in enumerate(t._tbl.tblGrid.findall(qn("w:gridCol"))):
        gc.set(qn("w:w"), str(int((3.2, 14.6)[i] * 567)))


filas = []
for linea in open(os.path.join(AQUI, "hoja_decisiones.md"), encoding="utf-8").read().split("\n") + [""]:
    if linea.startswith("|"):
        celdas = [c.strip() for c in linea.strip("|").split("|")]
        if len(celdas) == 2 and celdas[0] and not set(celdas[0]) <= set("-"):
            filas.append(celdas)
        continue
    if filas:
        tabla(filas); filas = []
    if linea.startswith("# "):
        doc.add_heading(linea[2:], level=1)
    elif linea.startswith("## "):
        doc.add_heading(linea[3:], level=2)
    elif linea.strip() and linea.strip() != "---":
        runs(doc.add_paragraph(), linea)

with tempfile.TemporaryDirectory() as d:
    docx = os.path.join(d, "hoja_decisiones.docx")
    doc.save(docx)
    soffice = next((x for x in (r"C:\Program Files\LibreOffice\program\soffice.exe", "soffice") if os.path.exists(x) or x == "soffice"), None)
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", AQUI, docx], check=True, capture_output=True, timeout=180)
print("pdf:", os.path.join(AQUI, "hoja_decisiones.pdf"))
