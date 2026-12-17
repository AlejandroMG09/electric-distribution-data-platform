"""Capturas de las interfaces (NiFi, MinIO, Airflow y Metabase) para el informe y el Plan B de la defensa.
Uso (en el host, con el entorno levantado y el bootstrap corrido):
    python scripts/capturas_ui.py [carpeta_salida]          (por defecto docs/capturas)
Necesita Playwright con Chrome (pip install playwright). La clave de Airflow la lee del contenedor.
Para que NiFi muestre tráfico, deja corriendo antes el productor en vivo:
    docker compose run --rm tools python generadores/productor_kafka.py --modo vivo --cada 5
"""
import html, json, os, subprocess, sys
from playwright.sync_api import sync_playwright

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(RAIZ, "docs", "capturas")
os.makedirs(OUT, exist_ok=True)
DAG = "dw_distribucion_electrica"
RUN = os.environ.get("RUN_ID", "entrega_final_capturas")   # airflow dags trigger dw_distribucion_electrica -r entrega_final_capturas
MB_USER, MB_PASS = "admin@isw623.local", "Isw623-grupo10"
IDS = json.load(open(os.path.join(RAIZ, "metabase", "metabase_ids.json"), encoding="utf-8"))
AF_PASS = subprocess.run(["docker", "compose", "exec", "-T", "airflow", "cat", "/opt/airflow/standalone_admin_password.txt"],
                         cwd=RAIZ, capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"}).stdout.strip()


def ajustar_nifi(pg):
    """Ajusta el lienzo a la pantalla (botón 'fit' del panel Navigation) y pliega los paneles Navigation y Operation."""
    nav = pg.locator("text=Navigation").first.bounding_box()
    pg.mouse.click(nav["x"] + 77, nav["y"] + 43)          # fit
    pg.wait_for_timeout(1500)
    for t in ("Navigation", "Operation"):
        caja = pg.locator(f"text={t}").first.bounding_box()
        pg.mouse.click(caja["x"] + 237, caja["y"] + caja["height"] / 2)
        pg.wait_for_timeout(800)
    pg.mouse.move(1550, 900)


def mc(*args):
    r = subprocess.run(["docker", "compose", "run", "--rm", "-T", "--entrypoint", "mc", "minio-init", *args], cwd=RAIZ,
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    return r.stdout


def consola(pg, nombre, bloques):
    """Salida REAL de comandos como imagen de terminal. La consola web de MinIO exige aceptar su aviso de licencia
    antes de mostrar nada, así que el lake se muestra con mc (el mismo cliente que usa bootstrap.sh)."""
    cuerpo = "".join(f'<span style="color:#6a9955">$</span> <span style="color:#dcdcaa">{html.escape(c)}</span>\n{html.escape(t)}\n'
                     for c, t in bloques)
    pg.set_content('<html><body style="margin:0;background:#1e1e1e"><div id="t" style="display:inline-block;padding:14px 18px;'
                   'font:14px Consolas,monospace;color:#d4d4d4;background:#1e1e1e;white-space:pre">' + cuerpo + '</div></body></html>')
    pg.locator("#t").screenshot(path=os.path.join(OUT, nombre))
    print("ok", nombre)


def foto(pg, nombre, espera=1500, alto=None):
    pg.wait_for_timeout(espera)
    clip = {"x": 0, "y": 0, "width": pg.viewport_size["width"], "height": alto} if alto else None
    pg.screenshot(path=os.path.join(OUT, nombre), clip=clip)
    print("ok", nombre)


with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True, args=["--ignore-certificate-errors"])
    ctx = b.new_context(viewport={"width": 1600, "height": 950}, ignore_https_errors=True)
    pg = ctx.new_page()

    # ---------- NiFi: lienzo con los 8 process groups y el flujo de Kafka (cada uno en un contexto nuevo: NiFi recuerda los paneles plegados) ----------
    def nifi(ruta, nombre):
        c = b.new_context(viewport={"width": 1600, "height": 950}, ignore_https_errors=True)
        n = c.new_page()
        n.goto("https://localhost:8443/nifi/" + ruta)
        n.wait_for_timeout(5000)
        if n.locator("input[formcontrolname='username'], #username").count():
            n.fill("input[formcontrolname='username'], #username", "admin")
            n.fill("input[formcontrolname='password'], #password", "nifiPass12345")
            n.keyboard.press("Enter")
        n.wait_for_timeout(9000)
        if ruta:
            n.goto("https://localhost:8443/nifi/" + ruta); n.wait_for_timeout(6000)
        ajustar_nifi(n)
        foto(n, nombre, 2000, alto=540 if not ruta else None)
        grupos = n.evaluate("""async () => {
            const r = await fetch('/nifi-api/flow/process-groups/root', {credentials: 'include'});
            return r.ok ? (await r.json()).processGroupFlow.flow.processGroups.map(g => [g.component.name, g.id]) : []; }""")
        c.close()
        return dict(grupos)

    grupos = nifi("", "nifi_1_process_groups.png")
    kafka = next((i for nom, i in grupos.items() if "Kafka" in nom), None)
    if kafka:
        nifi(f"#/process-groups/{kafka}", "nifi_2_flujo_kafka.png")

    # ---------- MinIO: zonas del lake (raw por fuente, curated particionado, rejected) ----------
    zonas = [(f"mc du --depth 2 lake/datalake/{z}", mc("du", "--depth", "2", f"lake/datalake/{z}")) for z in ("raw", "curated", "rejected")]
    consola(pg, "minio_1_zonas_lake.png", zonas)
    part = mc("ls", "-r", "lake/datalake/curated/lecturas/").splitlines()
    consola(pg, "minio_2_curated_particionado.png",
            [("mc ls -r lake/datalake/curated/lecturas/   # Parquet particionado por fecha (30 días)", "\n".join(part[:8] + ["..."] + part[-3:]))])

    # ---------- Airflow: grafo y grilla del DAG ----------
    pg.goto("http://localhost:8080/login/")
    pg.wait_for_timeout(2000)
    pg.fill("#username", "admin"); pg.fill("#password", AF_PASS); pg.keyboard.press("Enter")
    pg.wait_for_timeout(4000)
    pg.goto(f"http://localhost:8080/dags/{DAG}/grid?dag_run_id={RUN}&tab=graph")
    foto(pg, "airflow_1_grafo_dag.png", 7000)
    pg.goto(f"http://localhost:8080/dags/{DAG}/grid?dag_run_id={RUN}&task_id=validar_cuadre&tab=logs")
    foto(pg, "airflow_2_log_validar_cuadre.png", 7000, alto=600)

    # ---------- Metabase: dashboard sin filtro y con Zona = Pital ----------
    pg.goto("http://localhost:3000/auth/login")
    pg.wait_for_timeout(4000)
    pg.fill("input[name='username']", MB_USER); pg.fill("input[name='password']", MB_PASS); pg.keyboard.press("Enter")
    pg.wait_for_timeout(5000)
    dash = IDS["dashboard"]
    pg.set_viewport_size({"width": 1600, "height": 1900})
    pg.goto(f"http://localhost:3000/dashboard/{dash}?zona=&desde=&hasta=")   # vacíos: Metabase recuerda el último filtro usado
    foto(pg, "metabase_1_dashboard.png", 12000)
    pg.goto(f"http://localhost:3000/dashboard/{dash}?zona=Pital")
    foto(pg, "metabase_2_filtro_zona_pital.png", 12000)
    pg.goto(f"http://localhost:3000/dashboard/{dash}?zona=&desde=&hasta=")   # que la próxima visita no abra con Pital
    pg.wait_for_timeout(5000)
    b.close()
