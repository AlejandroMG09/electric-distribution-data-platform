"""Genera docs/Informe_Proyecto_ISW623_G10.docx (formato APA 7) y, si hay LibreOffice, el PDF.
Uso: python docs/generar_informe.py        (antes: python docs/generar_figuras.py)
"""
import os, re, subprocess, sys
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

AQUI = os.path.dirname(os.path.abspath(__file__))
IMG = lambda n: os.path.join(AQUI, "informe_img", n)
OUT = os.path.join(AQUI, "Informe_Proyecto_ISW623_G10.docx")

doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.59), Cm(27.94)
for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
    setattr(sec, m, Cm(2.54))
st = doc.styles["Normal"]
st.font.name = "Arial"; st.font.size = Pt(11)
st.element.rPr.rFonts.set(qn("w:eastAsia"), "Arial")
st.paragraph_format.line_spacing = 1.5; st.paragraph_format.space_after = Pt(0)
for name, size, align, ital in (("Heading 1", 12, WD_ALIGN_PARAGRAPH.CENTER, False), ("Heading 2", 11, WD_ALIGN_PARAGRAPH.LEFT, False),
                                ("Heading 3", 11, WD_ALIGN_PARAGRAPH.LEFT, True)):
    h = doc.styles[name]
    h.font.name = "Arial"; h.font.size = Pt(size); h.font.bold = True; h.font.italic = ital; h.font.color.rgb = RGBColor(0, 0, 0)
    rf = h.element.rPr.find(qn("w:rFonts"))
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if rf is not None and rf.get(qn(a)) is not None:
            del rf.attrib[qn(a)]
    rf.set(qn("w:ascii"), "Arial"); rf.set(qn("w:hAnsi"), "Arial")
    h.paragraph_format.alignment = align; h.paragraph_format.space_before = Pt(10); h.paragraph_format.space_after = Pt(4)
    h.paragraph_format.line_spacing = 1.5; h.paragraph_format.keep_with_next = True


def campo(par, instr):
    r = par.add_run()
    for t, extra in (("begin", None), (None, instr), ("separate", None), ("end", None)):
        e = OxmlElement("w:fldChar" if t else "w:instrText")
        if t:
            e.set(qn("w:fldCharType"), t)
        else:
            e.set(qn("xml:space"), "preserve"); e.text = extra
        r._r.append(e)


# APA 7: número de página arriba a la derecha
hp = sec.header.paragraphs[0]; hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT; campo(hp, "PAGE")


def _runs(par, texto, bold=False, italic=False, size=None):
    for frag in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|_[^_]+_)", texto):
        if not frag:
            continue
        if frag.startswith("**"):
            r = par.add_run(frag[2:-2]); r.bold = True
        elif frag.startswith("`"):
            r = par.add_run(frag[1:-1]); r.font.name = "Consolas"; r.font.size = Pt(9.5)
        elif frag.startswith("_") and frag.endswith("_") and len(frag) > 2:
            r = par.add_run(frag[1:-1]); r.italic = True
        else:
            r = par.add_run(frag); r.bold = bold
        if italic:
            r.italic = True
        if size and not frag.startswith("`"):
            r.font.size = Pt(size)


def p(texto="", sangria=True, align=WD_ALIGN_PARAGRAPH.LEFT, bold=False, italic=False, size=None, after=0, keep=False):
    par = doc.add_paragraph(); par.alignment = align
    if sangria:
        par.paragraph_format.first_line_indent = Cm(1.27)
    par.paragraph_format.space_after = Pt(after); par.paragraph_format.keep_with_next = keep
    _runs(par, texto, bold, italic, size)
    return par


def h1(t): doc.add_heading(t, level=1)
def h2(t): doc.add_heading(t, level=2)
def h3(t): doc.add_heading(t, level=3)


def vineta(texto, num=False):
    par = doc.add_paragraph(style="List Number" if num else "List Bullet"); _runs(par, texto); return par


def sombrear(celda, color):
    s = OxmlElement("w:shd"); s.set(qn("w:val"), "clear"); s.set(qn("w:color"), "auto"); s.set(qn("w:fill"), color)
    celda._tc.get_or_add_tcPr().append(s)


def codigo(texto):
    t = doc.add_table(rows=1, cols=1); t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER
    c = t.cell(0, 0); sombrear(c, "F5F5F5")
    for i, linea in enumerate(texto.strip("\n").split("\n")):
        par = c.paragraphs[0] if i == 0 else c.add_paragraph()
        par.paragraph_format.line_spacing = 1.0
        r = par.add_run(linea); r.font.name = "Consolas"; r.font.size = Pt(8.5)
    doc.add_paragraph().paragraph_format.line_spacing = 0.6


NT = {"t": 0, "f": 0}


def rotulo(tipo, titulo):
    """APA 7: 'Tabla N' en negrita y, en la línea siguiente, el título en cursiva, ambos sobre el objeto."""
    NT[tipo] += 1
    p(f"{'Tabla' if tipo == 't' else 'Figura'} {NT[tipo]}", sangria=False, bold=True, size=10, keep=True)
    p(titulo, sangria=False, italic=True, size=10, keep=True)
    return NT[tipo]


def nota(texto):
    p(f"_Nota._ {texto}", sangria=False, size=9.5, after=8)


def tabla(enc, filas, titulo, texto_nota, anchos=None, size=9):
    n = rotulo("t", titulo)
    t = doc.add_table(rows=1, cols=len(enc)); t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, e in enumerate(enc):
        c = t.rows[0].cells[i]; sombrear(c, "E7ECF3")
        par = c.paragraphs[0]; par.alignment = WD_ALIGN_PARAGRAPH.CENTER; par.paragraph_format.line_spacing = 1.0
        r = par.add_run(e); r.bold = True; r.font.size = Pt(size)
    for f in filas:
        cells = t.add_row().cells
        for i, v in enumerate(f):
            par = cells[i].paragraphs[0]; par.paragraph_format.line_spacing = 1.0
            _runs(par, str(v), size=size)
            for r in par.runs:
                if r.font.size is None:
                    r.font.size = Pt(size)
    if anchos:
        t.autofit = False
        for i, gc in enumerate(t._tbl.tblGrid.findall(qn("w:gridCol"))):
            gc.set(qn("w:w"), str(int(anchos[i] * 567)))
        for row in t.rows:
            for i, w in enumerate(anchos):
                row.cells[i].width = Cm(w)
    nota(texto_nota)
    return n


def figura(archivo, titulo, texto_nota, ancho=15.5):
    n = rotulo("f", titulo)
    par = doc.add_paragraph(); par.alignment = WD_ALIGN_PARAGRAPH.CENTER; par.paragraph_format.keep_with_next = True
    par.add_run().add_picture(IMG(archivo), width=Cm(ancho))
    nota(texto_nota)
    return n


NA = {"n": 0}


def figura_anexo(archivo, titulo, texto_nota, ancho=16):
    """APA 7: las figuras de un anexo se numeran con su letra (Figura A1, A2…). Las capturas viven en docs/capturas/."""
    NA["n"] += 1
    p(f"Figura A{NA['n']}", sangria=False, bold=True, size=10, keep=True)
    p(titulo, sangria=False, italic=True, size=10, keep=True)
    par = doc.add_paragraph(); par.alignment = WD_ALIGN_PARAGRAPH.CENTER; par.paragraph_format.keep_with_next = True
    par.add_run().add_picture(os.path.join(AQUI, "capturas", archivo), width=Cm(ancho))
    nota(texto_nota)


def salto():
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


# ============================================================ PORTADA (APA 7 estudiante)
for _ in range(4):
    doc.add_paragraph()
p("Plataforma de datos para una distribuidora eléctrica: del dato en bruto a la decisión", sangria=False, align=WD_ALIGN_PARAGRAPH.CENTER, bold=True)
p("Informe técnico del proyecto final", sangria=False, align=WD_ALIGN_PARAGRAPH.CENTER)
for _ in range(2):
    doc.add_paragraph()
for t in ("Javier Mendoza y Andrey Hernández", "Grupo 10", "Universidad Técnica Nacional, Sede San Carlos",
          "ISW-623 Base de Datos Avanzadas", "Diciembre de 2026"):
    p(t, sangria=False, align=WD_ALIGN_PARAGRAPH.CENTER)
salto()

# ============================================================ INTRODUCCIÓN
h1("Plataforma de datos para una distribuidora eléctrica: del dato en bruto a la decisión")
p("Una distribuidora eléctrica recibe cada quince minutos la lectura de cada medidor inteligente, y además factura, atiende averías y "
  "registra el clima. Esa información vive en sistemas distintos y casi nunca responde preguntas que cruzan fuentes. Este proyecto "
  "construye, de punta a punta, una plataforma que reúne cuatro fuentes (PostgreSQL, MongoDB, archivos CSV y un flujo de eventos en "
  "Kafka), las depura en un data lake, las organiza en un data warehouse dimensional, las sirve en un cubo OLAP y un dashboard, y "
  "las convierte en decisiones con su cifra, su acción y su límite.")
p("El caso se centra en tres preguntas: ¿cuándo se dispara la demanda?, ¿en qué zonas se pierde energía de forma anómala? y ¿qué "
  "clientes consumen de forma atípica? Todos los datos son sintéticos, generados con una semilla derivada de los carnés del grupo "
  "(417631076), de modo que cualquier persona puede reproducirlos byte a byte. El informe sigue la estructura que pide el enunciado: "
  "el caso, la arquitectura, las decisiones de diseño, la calidad, el modelo dimensional, la matriz de selección de sistemas "
  "gestores de bases de datos (SGBD), la seguridad y la normativa, el respaldo y las limitaciones. El trabajo se organizó con BMAD "
  "(BMad Code, s. f.) y los artefactos de cada rol están en la carpeta `docs/bmad/` del repositorio.")

# ============================================================ 1 CASO
h1("El caso")
p("La distribuidora atiende ocho zonas de San Carlos (Aguas Zarcas, Cutris, Florencia, La Fortuna, Pital, Pocosol, Quesada y Venecia). "
  "La escala simulada es de 500 clientes con un medidor cada uno, más ocho medidores de cabecera (uno por zona) que miden la energía "
  "que entra a cada zona, durante 30 días desde el 1 de octubre de 2026, con una lectura cada 15 minutos. Eso produce 1 470 240 "
  "eventos de lectura, 2 000 facturas, 240 averías y 242 filas de clima.")
tabla(["Fuente", "Motor o formato", "Contenido", "Volumen"],
      [["Operativa", "PostgreSQL 16", "Zonas, tarifas, clientes, medidores, facturas", "8 · 3 · 500 · 508 · 2 000 filas"],
       ["Semiestructurada", "MongoDB 7", "Averías e incidencias (con arreglos anidados)", "240 documentos"],
       ["Archivos", "CSV", "Clima diario y tarifas vigentes", "242 y 6 filas"],
       ["Streaming", "Apache Kafka 3.8", "Lecturas de medidores cada 15 minutos", "1 470 240 eventos"]],
      "Fuentes de datos del caso", "Elaboración propia. Los conteos corresponden a la escala completa y a la corrida de verificación del 24 de noviembre de 2026.",
      anchos=[2.8, 3.2, 5.8, 4.7])
p("Para que las preguntas tengan respuesta medible, el generador siembra patrones reconocibles: un pico diario entre las 18:00 y las "
  "21:00 que sube en una ola de calor (12 y 13 de octubre), dos zonas con pérdidas altas (Pocosol todo el mes y Pital desde el 15 de "
  "octubre), diez clientes con consumo atípico y averías concentradas por zona y causa. Un archivo de verdad de terreno guarda las "
  "respuestas correctas y sirve para comprobar que el dashboard no inventa hallazgos.")

# ============================================================ 2 ARQUITECTURA
h1("Arquitectura de la solución")
p("La Figura 1 resume la cadena. Apache NiFi lleva las cuatro fuentes a la zona _raw_ de MinIO; un proceso de calidad en DuckDB "
  "produce las zonas _curated_ y _rejected_; un DAG de Apache Airflow carga el almacén dimensional en PostgreSQL, valida su cuadre "
  "contra _curated_ y refresca el cubo; y Metabase presenta el resultado. Un consumidor de Kafka, que se ejecuta a demanda, mantiene en "
  "Redis la última lectura de cada medidor.")
figura("f01_arquitectura.png", "Arquitectura de la plataforma",
       "Elaboración propia. Versiones: PostgreSQL 16, MongoDB 7, Redis 7, Kafka 3.8.0 (KRaft), NiFi 2.0.0, Airflow 2.10.2, Metabase 0.50.26.")
p("Todo corre con `docker compose` en una sola máquina (AMD Ryzen 5 5500, 15.8 GB de RAM, 7.6 GB asignados a Docker). Cada servicio "
  "tiene un límite de memoria; la suma de los límites es de unos 9.3 GB, pero con los diez servicios en marcha el uso medido fue de "
  "unos 5.4 GB (Tabla 2).")
tabla(["Servicio", "Límite", "Uso medido"],
      [["NiFi", "3 GB", "1.58 GB"], ["Airflow", "2 GB", "1.45 GB"], ["Metabase", "1 GB", "759 MB"], ["Kafka", "768 MB", "637 MB"],
       ["MinIO", "512 MB", "398 MB"], ["PostgreSQL DW", "768 MB", "267 MB"], ["MongoDB", "512 MB", "220 MB"],
       ["PostgreSQL fuente", "512 MB", "55 MB"], ["Redis", "128 MB", "18 MB"]],
      "Presupuesto y uso de memoria por servicio", "Elaboración propia con `docker stats --no-stream`, con el entorno caliente tras el bootstrap.",
      anchos=[5, 3.5, 3.5])

# ============================================================ 3 DECISIONES
h1("Decisiones de diseño")
h2("Metodología BMAD")
p("Cada rol de BMAD dejó un documento verificable: el analista fijó el problema y el alcance, el gestor de producto los requisitos "
  "con su criterio de aceptación, el arquitecto las decisiones, el equipo de desarrollo las historias, y QA la matriz de pruebas con "
  "los defectos hallados (Tabla 3). Ninguna cifra de este informe se escribió sin una prueba ejecutable detrás.")
tabla(["Rol BMAD", "Artefacto", "Contenido"],
      [["Analista", "`01_project_brief.md`", "Problema, interesados, alcance, restricciones de memoria y riesgos"],
       ["Gestor de producto", "`02_prd.md`", "11 requisitos funcionales y 6 no funcionales con criterio de aceptación y evidencia"],
       ["Arquitecto", "`03_architecture.md`", "Flujo, presupuesto de memoria y 14 decisiones (ADR) con alternativas"],
       ["Scrum Master / Dev", "`04_stories.md`", "Historias por épica con su \"listo cuando\" y su evidencia"],
       ["QA", "`05_qa.md`", "Requisito → prueba → resultado, y 7 defectos hallados con su arreglo"],
       ["Revisión cruzada", "`06_walkthrough.md`", "Preguntas de cada carril con su respuesta de referencia, para que las estudie la otra persona"]],
      "Artefactos BMAD del proyecto", "Elaboración propia. Los documentos están en `docs/bmad/`.", anchos=[3.2, 3.8, 9.5])
h2("Decisiones principales")
p("Las decisiones con más efecto en el resto del diseño fueron las siguientes. Primera, la pérdida de energía se define como la "
  "energía entregada por el medidor de cabecera menos la suma de los clientes de la zona; sin ese medidor no habría contra qué "
  "comparar. Segunda, el almacén tiene cuatro hechos con granularidades distintas en lugar de un único hecho ancho, porque mezclar "
  "granularidades duplicaría los kilovatios hora al sumar (Kimball y Ross, 2013). Tercera, la demanda máxima en kilovatios se "
  "trata como medida no aditiva: se agrega con el máximo, o se suma solo entre clientes de la misma hora. Cuarta, la tarifa es una "
  "dimensión de cambio lento tipo 2 para que las facturas antiguas sigan ligadas a la tarifa que regía entonces. Quinta, los datos "
  "personales viven solo en la fuente y en _raw_, y el almacén usa un seudónimo del cliente.")
p("Otras tres decisiones protegen la reproducibilidad. Airflow se construye con sus dependencias dentro de la imagen, porque la "
  "opción de instalarlas al arrancar descarga paquetes cada vez y en la defensa puede no haber internet. Los flujos de NiFi y el "
  "dashboard se crean por API con scripts versionados y, además, los flujos se exportan a `nifi/` como pide el enunciado. Y Metabase "
  "se conecta con un usuario de solo lectura sobre vistas, no con el dueño del almacén.")

# ============================================================ 4 INGESTA Y CALIDAD
h1("Ingesta, calidad y zona curated")
h2("Ingesta con NiFi")
p("Se crearon ocho grupos de procesadores: uno por cada tabla de PostgreSQL (cinco), uno para MongoDB, uno para los dos CSV y uno "
  "para Kafka. Todos escriben en `s3://datalake/raw/<carpeta>/dt=AAAA-MM-DD/`. Las tablas usan extracción incremental por la "
  "columna `fecha_modificacion`: en la primera corrida se leyeron las 500 filas de clientes, en la segunda ninguna, y tras modificar "
  "100 filas en origen, la tercera trajo solo esas 100. Las lecturas de Kafka se agrupan en micro-lotes de 1 000 eventos o 30 "
  "segundos, y dejaron 1 471 objetos en `raw/kafka_lecturas`. Las Figuras A1 a A4 del Anexo muestran los ocho grupos en "
  "ejecución, el flujo de Kafka y el contenido de las tres zonas del lago.")
h2("Reglas de calidad")
p("Un script en DuckDB aplica nueve reglas y separa cada registro en tres destinos: se conserva (_curated_, en Parquet particionado "
  "por fecha), se corrige o marca, o se rechaza con su motivo (_rejected_). La Tabla 4 resume las reglas y la Figura 2 su peso "
  "relativo.")
tabla(["Regla", "Entidad", "Acción", "Afectados", "Descripción"],
      [["RC-01", "lecturas", "Rechaza", "2 880", "kWh nulo o negativo, o marca de tiempo inválida"],
       ["RC-02", "lecturas", "Rechaza", "7 200", "Duplicado por (medidor, instante)"],
       ["RC-03", "lecturas", "Rechaza", "720", "Medidor inexistente"],
       ["RC-04", "lecturas", "Marca", "5 040", "Voltaje fuera de 108–132 V o kWh mayor de 15"],
       ["RC-05", "clientes", "Corrige", "25", "Segmento normalizado"],
       ["RC-06", "facturas", "Rechaza", "16", "kWh negativo o vencimiento anterior a la emisión"],
       ["RC-07", "facturas", "Marca", "20", "Monto distinto de energía más cargo fijo"],
       ["RC-08", "averías", "Rechaza", "7", "Restablecida antes de reportada, o zona nula"],
       ["RC-09", "clima", "Rechaza", "4", "Temperatura fuera de 5–45 °C, o duplicado"]],
      "Reglas de calidad y registros afectados", "Elaboración propia a partir del reporte de calidad generado por el proceso. Cada conteo coincide con el esperado en la verdad de terreno del generador.",
      anchos=[1.5, 2.0, 1.9, 2.0, 9.1])
figura("f08_calidad.png", "Registros afectados por cada regla de calidad",
       "Elaboración propia. Escala logarítmica: la regla de duplicados toca miles de registros y la de clima solo cuatro.", 14.5)
p("Las lecturas pasaron de 1 470 240 en _raw_ a 1 459 440 en _curated_ más 10 800 rechazadas, y el reporte comprueba que raw es "
  "igual a curated más rechazadas para las nueve entidades. El proceso es idempotente: una segunda corrida sobre el mismo _raw_ "
  "produce exactamente los mismos conteos. Si además se vuelven a publicar los eventos en Kafka, _curated_ no cambia, porque los "
  "duplicados se eliminan por la clave de negocio (medidor, instante), pero _raw_ y _rejected_ sí crecen. La Tabla 4 corresponde a "
  "una sola ingesta.")

# ============================================================ 5 MODELO DIMENSIONAL
h1("Modelo dimensional, orquestación y cubo")
p("El almacén es una constelación de hechos (Figura 3). El hecho principal, `fact_consumo_hora`, tiene la granularidad de un "
  "cliente en una hora, de modo que 500 clientes por 30 días por 24 horas dan 360 000 filas. Los otros tres hechos tienen sus "
  "propias granularidades: energía por zona y hora (5 760 filas), factura (1 984) y avería (233). Las dimensiones son tiempo (2 232 "
  "horas), zona (8), cliente (500, con seudónimo) y tarifa (6 versiones). Todas las claves son sustitutas.")
figura("f02_estrella.png", "Modelo dimensional del almacén",
       "Elaboración propia. `kwh` es aditiva; `demanda_max_kw` no lo es y se agrega con el máximo.", 14.5)
h2("Carga orquestada y cuadre")
p("El DAG `dw_distribucion_electrica` encadena cuatro tareas: cargar dimensiones, cargar hechos, validar el cuadre y "
  "refrescar el cubo. Antes de ellas va `calidad_a_curated`, que reconstruye _curated_ solo si se define `CALIDAD_CMD` (si no, "
  "asume que la calidad ya corrió). La carga usa `INSERT … ON CONFLICT DO UPDATE` y elimina lo que ya no está en _curated_, de modo que repetirla "
  "deja el almacén idéntico: la huella md5 de cada tabla no cambió entre dos ejecuciones. La validación compara el almacén con "
  "_curated_ en seis controles y, si uno falla, el cubo no se refresca (Tabla 5; en Airflow, Figuras A5 y A6 del Anexo).")
tabla(["Control", "Almacén", "Curated"],
      [["Suma de kWh de clientes", "439 788.680", "439 788.680"], ["Lecturas de clientes", "1 436 400", "1 436 400"],
       ["kWh entregados (cabeceras)", "466 744.597", "466 744.597"], ["Monto facturado (₡)", "182 819 504.02", "182 819 504.02"],
       ["Averías", "233", "233"], ["Facturas", "1 984", "1 984"]],
      "Controles de cuadre entre el almacén y curated", "Elaboración propia con la salida de `validar_cuadre`: los seis controles dieron `[OK]`.", anchos=[7, 4, 4])
h2("Cubo OLAP")
p("La vista materializada `mv_cubo_consumo` guarda el cubo de zona por segmento por tarifa por franja horaria con `CUBE` y `GROUPING` "
  "(450 filas), y la vista `v_rollup_tiempo` ofrece los subtotales año, mes, día y hora con `ROLLUP`. El total general del cubo "
  "coincide con la suma del hecho (439 788.680 kWh), lo que comprueba que no se duplica ni se pierde energía al agregar.")

# ============================================================ 6 DASHBOARD
h1("Dashboard y hoja de decisiones")
p("El dashboard de Metabase tiene ocho tarjetas y tres filtros (zona, fecha desde y fecha hasta); en la tabla de atípicos aplican "
  "zona y hasta, porque su ventana es de 14 días. Una tarjeta muestra el monto facturado por zona y tarifa. Un script comprueba contra "
  "el almacén las conclusiones que anuncian los títulos (el dashboard completo y con el filtro de zona en uso está en las Figuras A7 "
  "y A8 del Anexo). Las tres preguntas del caso se responden así.")
h2("Hallazgo 1. La demanda se concentra de 18 a 21 horas")
p("Entre semana, la demanda coincidente media a las 19 horas es de 1 301 kW, 2.6 veces la de las 3 horas; las horas de 18 a 20 "
  "concentran el 18.6 % de la energía del día, frente al 12.5 % que sería con una demanda plana. En la ola de calor del 12 y 13 de "
  "octubre, la hora de las 19 llegó a 1 425 kW, un 10.6 % por encima de un día normal (Figura 4). **Acción:** dimensionar la "
  "cabecera para el pico de 18 a 21 horas más un margen del 11 % por calor y estudiar una tarifa por franja. **Limitación:** la "
  "demanda coincidente suma las demandas máximas de cada cliente, así que es una cota superior del pico simultáneo real, y el "
  "margen se apoya en un solo evento de calor.")
figura("f03_picos.png", "Consumo promedio por hora del día, entre semana",
       "Elaboración propia con el almacén. Se resaltan las horas de 18 a 20.", 13.5)
h2("Hallazgo 2. Pocosol y Pital pierden energía fuera de lo normal")
p("Seis zonas pierden entre 4.5 % y 5.7 % de lo que registran sus clientes. Pocosol pierde 12.3 % todo el mes y Pital pasó de 4.8 % "
  "a 16.3 % desde el 15 de octubre y no volvió a bajar (Figuras 5 y 6). Sobre un nivel normal del 5 %, el exceso es de unos 4 730 kWh "
  "al mes, cerca de ₡459 mil al precio medio de ₡96.97 por kWh. **Acción:** inspeccionar primero Pital, porque un salto en una fecha "
  "concreta apunta a un evento (conexión irregular o falla de equipo) y no a desgaste; en Pocosol revisar línea, transformadores y la "
  "calibración del medidor de cabecera. **Limitación:** la pérdida mezcla componentes técnicos y no técnicos que el dato no separa, "
  "y el ahorro en colones sale de una muestra de 500 clientes.")
figura("f04_perdida_zona.png", "Pérdida de energía sobre lo registrado, por zona",
       "Elaboración propia con el almacén. La línea punteada marca el umbral de 10 % usado para declarar una pérdida anómala.", 13.5)
figura("f05_perdida_dia.png", "Pérdida diaria de Pital y Pocosol frente al resto de las zonas",
       "Elaboración propia con el almacén. Pital cambia de nivel el 15 de octubre; Pocosol está por encima del umbral todo el periodo.", 14.5)
h2("Hallazgo 3. Diez clientes consumen de forma atípica")
p("En los últimos 14 días, siete clientes residenciales consumen entre 2.97 y 4.00 veces la mediana de su segmento y tres registran "
  "entre 0.03 y 0.07 veces; los tres de subregistro están en Pital (Figura 7). **Acción:** visitar primero a los tres de subregistro, "
  "porque un consumo casi nulo con servicio activo sugiere un medidor dañado o manipulado, y avisar a los siete de sobreconsumo. "
  "**Limitación:** que estén en Pital es una coincidencia geográfica, no prueba que expliquen la pérdida de la zona, y el umbral fijo "
  "puede marcar a un cliente que estuvo de vacaciones.")
figura("f06_atipicos.png", "Clientes con consumo atípico frente a la mediana de su segmento",
       "Elaboración propia con el almacén. Los clientes aparecen con su seudónimo; naranja es sobreconsumo y rojo es subregistro.", 14)
h2("Hallazgo 4. Lluvia y viento causan la mitad de las averías")
p("De 233 averías, que afectaron a 2 178 clientes con una duración media de 113 minutos, la lluvia causó el 30 % y el viento el 21 %. "
  "La Fortuna (57) y Quesada (52) concentran más averías, y las de causa desconocida duran más (132 minutos ponderados por clientes) "
  "que las de viento (84). **Acción:** prealistar cuadrillas en esas zonas con pronóstico de lluvia o viento y registrar mejor la "
  "causa. **Limitación:** la causa la reporta la cuadrilla y el dashboard no la cruza con el clima diario.")

# ============================================================ 7 MATRIZ
h1("Selección de SGBD")
p("La rúbrica pide justificar PostgreSQL, MongoDB y un almacén de eventos o caché (Redis) con mediciones propias. Se midieron tres "
  "componentes sobre los datos eléctricos del proyecto, con una corrida de calentamiento y la mediana de tres corridas, y se "
  "verificó que todos los motores devolvieran el mismo resultado en cada consulta (comparar la velocidad entre respuestas distintas "
  "no tendría sentido).")
h2("Componente A. Servir el cubo")
p("La misma consulta de kWh por zona y franja sobre 360 000 registros tardó 0.22 ms desde la vista materializada de PostgreSQL, "
  "19 ms en DuckDB sobre Parquet, 48 ms en PostgreSQL con la estrella y 256 ms en MongoDB (Figura 8). Con `pgbench` y 16 clientes "
  "concurrentes, la consulta directa rindió 49 transacciones por segundo y la vista materializada, 117 927. La conclusión es que "
  "lo que sirve el cubo es la precomputación, más que el motor.")
figura("f07_benchmark_cubo.png", "Tiempo de la consulta de kWh por zona y franja según el motor",
       "Elaboración propia con `benchmarks/resultados.csv`. Escala logarítmica; mediana de tres corridas.", 13)
h2("Componentes B y C")
p("Para las averías (200 000 documentos con arreglos anidados), PostgreSQL con JSONB fue más rápido que MongoDB en las consultas de "
  "lectura (por ejemplo, 7.6 ms frente a 33 ms para una zona y un rango de fechas), y MongoDB fue más rápido al insertar 20 000 "
  "documentos (434 ms frente a 1 028). Para la última lectura por medidor, Redis y una tabla de PostgreSQL empatan en un medidor "
  "(0.12 ms), PostgreSQL gana al leer los 508 a la vez (0.43 ms frente a 8.3 ms), y Redis gana al actualizar (0.14 ms frente a 1.1 ms).")
h2("Matriz ponderada")
p("La Tabla 6 combina las mediciones con criterios y pesos del grupo. Los puntajes son de 1 a 5 y la nota es la suma ponderada. Los "
  "pesos son una decisión del equipo, no un resultado medido.")
tabla(["Componente", "Criterio (peso)", "PostgreSQL", "MongoDB", "DuckDB / Redis"],
      [["A. Cubo", "Rendimiento de consulta (40 %)", "5", "1", "4 (DuckDB)"],
       ["", "Memoria (15 %)", "3", "4", "5 (DuckDB)"],
       ["", "Integración con el almacén (20 %)", "5", "2", "3 (DuckDB)"],
       ["", "Seguridad y roles (25 %)", "5", "3", "2 (DuckDB)"],
       ["", "**Nota ponderada**", "**4.70**", "**2.15**", "**3.45**"],
       ["B. Averías", "Flexibilidad de esquema (30 %)", "4", "5", "—"],
       ["", "Consulta (30 %)", "4", "2", "—"],
       ["", "Escritura (20 %)", "3", "5", "—"],
       ["", "Integración con el almacén (20 %)", "5", "2", "—"],
       ["", "**Nota ponderada**", "**4.00**", "**3.50**", "—"],
       ["C. Última lectura", "Lectura de un medidor (25 %)", "4", "—", "4 (Redis)"],
       ["", "Lectura de todos (25 %)", "5", "—", "2 (Redis)"],
       ["", "Escritura (30 %)", "3", "—", "5 (Redis)"],
       ["", "Simplicidad operativa (20 %)", "5", "—", "3 (Redis)"],
       ["", "**Nota ponderada**", "**4.15**", "—", "**3.60**"]],
      "Matriz de selección de SGBD", "Elaboración propia. Puntajes de 1 (peor) a 5 (mejor) según las mediciones de `benchmarks/resultados.csv`. La memoria de PostgreSQL y MongoDB es la del contenedor completo, no la de la consulta.",
      anchos=[2.8, 5.6, 2.4, 2.4, 3.2])
p("**Sensibilidad a los pesos.** La Tabla 6 pondera cada motor como pieza de la plataforma completa, donde pesan la consulta y la "
  "integración con el almacén. Con esos pesos, PostgreSQL supera a MongoDB en averías y a Redis en la última lectura. En este proyecto, "
  "sin embargo, esos dos motores cumplen una función más estrecha: MongoDB recibe documentos en origen y Redis recibe escrituras "
  "constantes. La Tabla 7 repite el cálculo con pesos según esa función y con los mismos puntajes. En general, MongoDB queda arriba "
  "cuando flexibilidad + 2 × escritura supera a 2 × consulta + 3 × integración, y Redis cuando 2 × escritura supera a 3 × lectura de "
  "todos + 2 × simplicidad.")
tabla(["Componente", "Pesos según la función (%)", "PostgreSQL", "Alternativa"],
      [["B. Averías", "Flexibilidad 35 · consulta 15 · escritura 35 · integración 15", "3.80", "**4.10** (MongoDB)"],
       ["C. Última lectura", "Leer uno 35 · leer todos 5 · escritura 50 · simplicidad 10", "3.65", "**4.30** (Redis)"]],
      "Análisis de sensibilidad de la matriz", "Elaboración propia con los puntajes de la Tabla 6. Estos pesos se definieron después de ver las mediciones, por lo que son un análisis de sensibilidad y no una confirmación independiente.",
      anchos=[3.2, 8.0, 2.3, 3.0])
p("**Decisión.** PostgreSQL sirve el cubo y guarda el almacén; en ese componente su ventaja es clara. MongoDB se usa como fuente de "
  "averías porque el caso exige una fuente semiestructurada en documentos y porque inserta más rápido; Redis se usa para la última "
  "lectura porque aísla una carga de escritura constante del almacén. Ambas elecciones dependen de ponderar la función de cada motor. "
  "A esta escala (240 documentos y 508 medidores), PostgreSQL bastaría para las dos tareas y ahorraría dos servicios.")

# ============================================================ 8 SEGURIDAD
h1("Seguridad, normativa y retención")
h2("Roles y mínimo privilegio")
p("El almacén define cinco roles: administrador, ETL, analista, BI y auditor. El analista y Metabase leen solo vistas y el cubo, no "
  "las tablas de hechos; el ETL escribe en las tablas y solo consulta el cubo para informar el refresco; el auditor lee todo. En la fuente existe `rol_soporte`, que "
  "ve a los clientes a través de una vista enmascarada. En MinIO, tres políticas separan al servicio de ingesta, al de calidad y al "
  "analista del lake, que no puede leer `raw/` (donde vive el dato personal). Las pruebas automáticas de roles y de políticas "
  "terminaron en TODO CUMPLE (12 pruebas en MinIO).")
p("El alcance real de estos controles es limitado: los roles y políticas están definidos y probados, pero el DAG se conecta con el "
  "superusuario de desarrollo, y NiFi y la calidad usan la cuenta raíz de MinIO. Asignar a cada servicio su propio usuario es el "
  "siguiente paso.")
h2("Clasificación de datos y Ley N.º 8968")
p("La Ley N.º 8968 define dato personal como cualquier dato relativo a una persona física identificada o identificable (Asamblea "
  "Legislativa de la República de Costa Rica, 2011, art. 3). Por eso el nombre, la dirección y el número de servicio de los "
  "clientes se tratan como datos personales: viven solo en la fuente y en _raw_, y el almacén los reemplaza por un seudónimo "
  "(un hash con sal del número de servicio). El consumo por cliente no es un dato sensible según la lista de la ley, pero un perfil "
  "de 15 minutos revela hábitos del hogar, así que se clasifica como confidencial por decisión de diseño del grupo. La ley "
  "exige medidas técnicas y de organización contra el acceso no autorizado (art. 10), que aquí son los roles, las vistas y "
  "el enmascarado. El documento `docs/clasificacion_datos.md` detalla cada dato, su zona del lake y su control.")
h2("Política de retención")
p("El artículo 6 de la ley pide eliminar los datos que dejaron de ser necesarios para su finalidad. La ley no fija plazos, así que "
  "los de la Tabla 8 son una propuesta del grupo, justificada por la finalidad de cada capa. El script `retencion.sql` los aplica: por "
  "defecto simula y muestra los conteos antes y después, y con un parámetro confirma la purga.")
tabla(["Dato", "Plazo", "Al vencer"],
      [["`raw/` con datos personales", "90 días", "Eliminar o anonimizar"],
       ["`curated/` y almacén (seudonimizados)", "24 meses", "Eliminar"],
       ["Lecturas de 15 minutos", "12 meses", "Conservar solo el agregado por hora"],
       ["`rejected/`", "90 días", "Eliminar"],
       ["Respaldos del almacén", "30 días (3 copias)", "Eliminar"]],
      "Política de retención propuesta", "Elaboración propia. Los plazos son decisión del grupo; el fundamento legal es el artículo 6 de la Ley N.º 8968.", anchos=[7, 3.5, 5])

# ============================================================ 9 RESPALDO
h1("Respaldo y restauración")
p("El respaldo del almacén se verificó en dos niveles: que el archivo no cambió y que lo restaurado tiene el mismo contenido. Se "
  "calculó la huella (conteo y md5 por tabla) antes del respaldo, se generó el archivo con `pg_dump -Fc` (3.3 MB, 0.9 segundos), "
  "se comprobó su suma SHA-256, se restauró en una base nueva (4.6 segundos) y se volvió a calcular la huella: las nueve relaciones "
  "salieron idénticas. Con MongoDB se hizo lo mismo con `mongodump` y `mongorestore`: 240 documentos antes y 240 después. Estos "
  "tiempos sirven de referencia para el objetivo de tiempo de recuperación del almacén en esta escala; el punto de recuperación "
  "depende de la frecuencia de respaldo que se adopte, que aquí no se programó.")

# ============================================================ 10 REPRODUCIBILIDAD
h1("Reproducibilidad")
p("El entorno se levanta con dos comandos: `docker compose up -d` (14 segundos) y `./scripts/bootstrap.sh`. El segundo genera los "
  "datos, carga las fuentes, crea los flujos de NiFi, publica las lecturas en Kafka, ejecuta la calidad, dispara el DAG y crea el "
  "dashboard. Se probó tres veces desde cero: 225 s y 280 s en el repositorio, y 302 s en una copia limpia del repositorio "
  "(`git clone`) con otro nombre de proyecto de Compose, sin tocar el entorno principal. Una cuarta corrida se hizo **sin internet**: "
  "todos los servicios en una red de Docker `internal`, sin DNS ni ruta al exterior (se comprobó que pypi.org, github.com, 1.1.1.1 y "
  "8.8.8.8 eran inalcanzables desde dentro), con un nginx como único puente hacia los puertos del host. El bootstrap terminó en 279 s "
  "con los seis controles del cuadre en `[OK]`. De las nueve huellas md5 del almacén, ocho son idénticas a las del respaldo del "
  "entorno principal (`respaldo/prueba_sin_internet.txt`). La excepción es `dim_cliente`: el entorno principal conservaba como "
  "suspendidos los 100 clientes modificados por la prueba de extracción incremental, mientras que el sandbox partió de datos "
  "limpios; los hechos y el cubo no cambian. Repetir el bootstrap sin borrar nada deja el almacén igual, aunque _raw_ y _rejected_ "
  "acumulan la nueva publicación. Además se ensayaron tres cambios que podría pedir el docente en la defensa (una regla de calidad, un cambio de "
  "granularidad y un rol nuevo); los tres tomaron 34 segundos en total y se revirtieron sin dejar rastro.")
tabla(["Etapa", "Tiempo"],
      [["`docker compose up -d`", "14 s"], ["Espera de servicios", "45 s"], ["Datos y carga de fuentes", "15 s"],
       ["Esquema, cubo, vistas y seguridad del almacén", "3 s"], ["NiFi, Kafka y raw", "176 s"], ["Calidad", "15 s"],
       ["DAG de Airflow", "22 s"], ["Dashboard", "3 s"], ["**Total del bootstrap**", "**280 s**"]],
      "Tiempos del bootstrap desde cero", "Elaboración propia, segunda corrida con las imágenes ya descargadas (`--pull never`).", anchos=[8, 4])

# ============================================================ 11 LIMITACIONES
h1("Limitaciones")
for t in ("Los datos son sintéticos: los hallazgos demuestran el método y no deben usarse para decidir sobre una red real.",
          "Solo hay 30 días y un evento de calor; el margen del 11 % se apoya en un único evento.",
          "La pérdida de energía mezcla componentes técnicos y no técnicos que el dato no separa, y el umbral del 10 % es una convención del grupo.",
          "Los benchmarks son de una sola máquina y un solo tamaño de datos; no se midió la variación entre corridas más allá de la mediana de tres. Con órdenes de magnitud más datos, el resultado entre DuckDB, PostgreSQL y MongoDB podría cambiar.",
          "Las 200 000 averías de la medición son réplicas de las 233 reales: sirven para medir el motor, no para sacar conclusiones del negocio.",
          "La prueba sin internet aisló la red de los contenedores, no la del equipo: las imágenes ya estaban descargadas y construidas antes de empezar.",
          "No se revisó el Reglamento de la Ley N.º 8968 ni el estado del proyecto de ley que propone sustituirla; la clasificación se basa en el texto de la ley vigente.",
          "No se programó una política de respaldo periódica ni se midió un punto de recuperación; solo el tiempo de respaldo y restauración.",
          "El respaldo probado cubre el almacén y las averías en MongoDB, no la fuente PostgreSQL ni el data lake; la fuente se puede regenerar con la semilla.",
          "Los servicios del pipeline usan credenciales de administrador de desarrollo; el mínimo privilegio se demuestra con los roles, pero no se aplica a los propios servicios.",
          "La sal del seudónimo tiene un valor por defecto en el código; con datos reales debería venir de un gestor de secretos."):
    vineta(t)

h1("Conclusiones")
p("La plataforma responde las tres preguntas del caso con datos que cuadran de punta a punta: la demanda se concentra de 18 a 21 horas, "
  "Pocosol y Pital pierden energía por encima del 10 %, y diez clientes consumen de forma atípica. Lo más valioso del proceso fue "
  "convertir cada afirmación en una prueba ejecutable (el cuadre del almacén, la comprobación de los títulos del dashboard, la "
  "verificación de que los motores devuelven lo mismo) y repetirla desde cero, incluso en un entorno aislado. La medición mostró "
  "además que una decisión de diseño, la vista materializada, pesa más que el motor elegido.")

# ============================================================ REFERENCIAS
salto()
h1("Referencias")
refs = [
    "American Psychological Association. (2020). _Publication manual of the American Psychological Association_ (7.ª ed.). https://doi.org/10.1037/0000165-000",
    "Apache Software Foundation. (s. f.-a). _Apache Airflow documentation_. https://airflow.apache.org/docs/",
    "Apache Software Foundation. (s. f.-b). _Apache Kafka documentation_. https://kafka.apache.org/documentation/",
    "Apache Software Foundation. (s. f.-c). _Apache NiFi documentation_. https://nifi.apache.org/docs.html",
    "Asamblea Legislativa de la República de Costa Rica. (2011). _Ley N.º 8968: Protección de la persona frente al tratamiento de sus datos personales_. La Gaceta N.º 170. https://www.sutel.go.cr/sites/default/files/normativas/ley_proteccion_de_la_persona_frente_al_tratamiento_de_sus_ley_8968.pdf",
    "BMad Code. (s. f.). _BMAD-METHOD_ [Software]. GitHub. https://github.com/bmad-code-org/BMAD-METHOD",
    "DuckDB Foundation. (s. f.). _DuckDB documentation_. https://duckdb.org/docs/",
    "Kimball, R., y Ross, M. (2013). _The data warehouse toolkit: The definitive guide to dimensional modeling_ (3.ª ed.). Wiley.",
    "Metabase. (s. f.). _Metabase documentation_. https://www.metabase.com/docs/latest/",
    "MongoDB, Inc. (s. f.). _MongoDB manual_. https://www.mongodb.com/docs/manual/",
    "PostgreSQL Global Development Group. (s. f.). _PostgreSQL 16 documentation_. https://www.postgresql.org/docs/16/",
    "Redis Ltd. (s. f.). _Redis documentation_. https://redis.io/docs/",
    "Universidad Técnica Nacional. (2026). _Material del curso ISW-623 Base de Datos Avanzadas: clases y laboratorios 4 a 10_ [Material de curso no publicado].",
]
for r in refs:
    par = doc.add_paragraph(); par.paragraph_format.left_indent = Cm(1.27); par.paragraph_format.first_line_indent = Cm(-1.27)
    _runs(par, r)

# ============================================================ ANEXO: CAPTURAS
salto()
h1("Anexo")
h1("Capturas de la plataforma en ejecución")
p("Las capturas se tomaron con `scripts/capturas_ui.py`, que abre cada interfaz en un navegador sin ventana y guarda la imagen en "
  "`docs/capturas/`. Las de NiFi y MinIO se tomaron en el sandbox sin internet justo después de su `bootstrap.sh` desde cero; las de "
  "Airflow y Metabase, en el entorno principal tras una corrida real del DAG disparada por el planificador.")
NOTA_SBX = "Captura propia en el sandbox sin internet (red de Docker `internal`), minutos después de la ingesta."
figura_anexo("nifi_1_process_groups.png", "NiFi: los ocho grupos de procesadores en ejecución",
             NOTA_SBX + " La barra superior indica 30 procesadores en ejecución, 0 detenidos y 0 inválidos.")
figura_anexo("nifi_2_flujo_kafka.png", "NiFi: flujo de lecturas desde Kafka hasta la zona raw en micro-lotes",
             NOTA_SBX + " ConsumeKafka → MergeContent (micro-lotes) → UpdateAttribute (clave) → PutS3Object; colas vacías.")
figura_anexo("minio_1_zonas_lake.png", "MinIO: contenido de las zonas raw, curated y rejected por fuente",
             NOTA_SBX + " Salida de `mc du`: la consola web de MinIO exige aceptar su aviso de licencia antes de mostrar el contenido, "
             "por eso se usa el cliente `mc`.", ancho=11)
figura_anexo("minio_2_curated_particionado.png", "MinIO: lecturas en curated, en Parquet particionado por fecha",
             NOTA_SBX + " Salida de `mc ls -r`; se omiten las particiones intermedias.", ancho=14)
figura_anexo("airflow_1_grafo_dag.png", "Airflow: grafo del DAG con las cinco tareas en éxito",
             "Captura propia en el entorno principal, corrida `entrega_final_capturas`.")
figura_anexo("airflow_2_log_validar_cuadre.png", "Airflow: registro de la tarea validar_cuadre con los seis controles en OK",
             "Captura propia en el entorno principal, corrida `entrega_final_capturas`.")
figura_anexo("metabase_1_dashboard.png", "Metabase: dashboard sin filtros",
             "Captura propia en el entorno principal.", ancho=15)
figura_anexo("metabase_2_filtro_zona_pital.png", "Metabase: el mismo dashboard con el filtro Zona = Pital",
             "Captura propia en el entorno principal. Todas las tarjetas se recalculan para la zona elegida.", ancho=15)

doc.save(OUT)
print("docx:", OUT)
soffice = next((x for x in (r"C:\Program Files\LibreOffice\program\soffice.exe", "soffice") if os.path.exists(x) or x == "soffice"), None)
try:
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", AQUI, OUT], check=True, capture_output=True, timeout=180)
    print("pdf:", OUT.replace(".docx", ".pdf"))
except Exception as e:
    print("no se pudo generar el PDF:", e)
