"""
Northwind: SQL Server -> Python (ETL incremental) -> SQLite -> Dashboard HTML

Uso: abre este archivo en VS Code y presiona Play.
  1. Lee SQL Server y detecta filas nuevas, modificadas y eliminadas (hash por fila).
  2. Guarda la copia y el modelo estrella en datos/northwind.db (SQLite).
  3. Abre el dashboard. Su boton "Actualizar" vuelve a ejecutar los pasos 1 y 2.
Para detenerlo: Ctrl + C en la terminal.
"""
import configparser
import hashlib
import importlib
import json
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from datetime import date, datetime
from decimal import Decimal
from getpass import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DB = AQUI / "datos" / "northwind.db"
SERVICIO = "etl-northwind"
candado = threading.Lock()


class ErrorETL(Exception):
    """Error esperado, con un mensaje que el usuario puede entender."""


# ============================ CONFIGURACION ============================
def leer_config():
    c = configparser.ConfigParser(interpolation=None)
    if not c.read(AQUI / "config.ini", encoding="utf-8-sig"):
        raise ErrorETL("No encuentro config.ini junto a app.py")
    return c


def instalar_librerias():
    """La primera vez instala lo que falte en el mismo Python que ejecuta el Play."""
    faltan = []
    for lib in ("pyodbc", "keyring"):
        try:
            __import__(lib)
        except ImportError:
            faltan.append(lib)
    if faltan:
        print("Primera ejecucion: instalando", ", ".join(faltan), "...")
        if subprocess.call([sys.executable, "-m", "pip", "install", *faltan]):
            raise ErrorETL(f"No se pudo instalar. Ejecuta: pip install {' '.join(faltan)}")
        importlib.invalidate_caches()


# ============================ CONEXION ============================
def cadena(cfg, usuario=None, clave=None):
    import pyodbc

    drivers = pyodbc.drivers()
    nombre = next((d for d in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                               "ODBC Driver 13 for SQL Server", "SQL Server") if d in drivers), None)
    if not nombre:
        raise ErrorETL("Falta el driver ODBC de SQL Server. Instala 'ODBC Driver 18 for SQL Server' de Microsoft.")
    s = cfg["sqlserver"]
    partes = [f"DRIVER={{{nombre}}}", f"SERVER={s['servidor']}", f"DATABASE={s['base']}"]
    if nombre.startswith("ODBC"):
        partes.append("TrustServerCertificate=yes")
    if usuario:
        partes += [f"UID={usuario}", "PWD={" + clave.replace("}", "}}") + "}"]
    else:
        partes.append("Trusted_Connection=yes")
    return ";".join(partes)


def conectar(cfg, preguntar=False):
    """Prueba autenticacion de Windows; si no hay acceso, usa el usuario SQL.
    La clave se guarda en el Administrador de credenciales de Windows, nunca en un archivo."""
    import keyring
    import pyodbc

    s = cfg["sqlserver"]
    modo = s.get("autenticacion", "auto").strip().lower()
    if modo in ("auto", "windows"):
        try:
            return pyodbc.connect(cadena(cfg), timeout=5, autocommit=True)
        except pyodbc.Error as e:
            # 28000: login rechazado / 42000: sin acceso a la base. Otro codigo = servidor no disponible
            if modo == "windows" or e.args[0] not in ("28000", "42000"):
                raise ErrorETL(explicar(e, s))
    usuario, llave = s.get("usuario", "sa").strip(), f"{s['servidor']}/{s.get('usuario', 'sa')}"
    clave = keyring.get_password(SERVICIO, llave)
    for _ in range(3):
        nueva = clave is None
        if nueva:
            if not preguntar:
                raise ErrorETL("Falta la clave de SQL Server. Cierra con Ctrl+C y presiona Play para escribirla.")
            clave = getpass(f"Clave de SQL Server para '{usuario}' (no se ve al escribir): ")
        try:
            con = pyodbc.connect(cadena(cfg, usuario, clave), timeout=5, autocommit=True)
            if nueva:
                keyring.set_password(SERVICIO, llave, clave)
                print("Clave guardada en el Administrador de credenciales de Windows.")
            return con
        except pyodbc.Error as e:
            if e.args[0] != "28000":
                raise ErrorETL(explicar(e, s))
            print("SQL Server rechazo la clave.")
            clave = None
            if not preguntar:
                raise ErrorETL("SQL Server rechazo la clave guardada. Cierra con Ctrl+C y presiona Play para escribirla otra vez.")
    raise ErrorETL("Clave rechazada 3 veces. Revisa usuario y clave en SSMS.")


def explicar(e, s):
    cod = e.args[0] if e.args else ""
    if cod in ("08001", "HYT00", "08S01"):
        return f"SQL Server '{s['servidor']}' no responde. Revisa que el servicio este iniciado."
    if cod in ("28000", "42000"):
        return f"Sin acceso a la base '{s['base']}' en '{s['servidor']}'."
    return f"Error de SQL Server ({cod}): {e.args[-1] if e.args else e}"


# ============================ EXTRACCION ============================
# tabla de origen -> (nombre en SQLite, clave, columnas). Los detalles se leen ANTES que los pedidos:
# si entra una venta a mitad de la lectura, nunca queda un detalle sin su pedido.
TABLAS = {
    "Order Details": ("detalle", ["OrderID", "ProductID"], ["OrderID", "ProductID", "UnitPrice", "Quantity", "Discount"]),
    "Orders": ("pedidos", ["OrderID"], ["OrderID", "CustomerID", "EmployeeID", "OrderDate", "RequiredDate", "ShippedDate", "ShipVia", "Freight", "ShipCountry"]),
    "Customers": ("clientes", ["CustomerID"], ["CustomerID", "CompanyName", "City", "Country"]),
    "Products": ("productos", ["ProductID"], ["ProductID", "ProductName", "CategoryID", "UnitPrice", "UnitsInStock", "UnitsOnOrder", "ReorderLevel", "Discontinued"]),
    "Categories": ("categorias", ["CategoryID"], ["CategoryID", "CategoryName"]),
    "Employees": ("empleados", ["EmployeeID"], ["EmployeeID", "FirstName", "LastName", "Title"]),
    "Shippers": ("transportistas", ["ShipperID"], ["ShipperID", "CompanyName"]),
}


def limpiar(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()[:10]
    if isinstance(v, Decimal):
        return round(float(v), 4)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        return round(v, 4)          # Discount es 'real': 0.15 llega como 0.15000000596
    if isinstance(v, str):
        return v.strip()
    return v


def huella(fila):
    return hashlib.sha256(json.dumps(fila, ensure_ascii=False).encode("utf-8")).hexdigest()


def extraer(con):
    cur, datos = con.cursor(), {}
    for tabla, (destino, _, cols) in TABLAS.items():
        lista = ", ".join(f"[{c}]" for c in cols)
        cur.execute(f"SELECT {lista} FROM dbo.[{tabla}]")
        datos[destino] = [[limpiar(v) for v in f] for f in cur.fetchall()]
    cur.execute("SELECT COUNT(*), SUM(CAST(UnitPrice AS float) * Quantity * (1 - CAST(Discount AS float))) FROM dbo.[Order Details]")
    n, venta = cur.fetchone()
    return datos, int(n), float(venta or 0)


# ============================ CARGA INCREMENTAL ============================
def abrir_db():
    DB.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB, timeout=20, isolation_level=None)
    for destino, claves, cols in TABLAS.values():
        db.execute(f"CREATE TABLE IF NOT EXISTS raw_{destino} ({', '.join(cols)}, _hash TEXT, _cargado TEXT, PRIMARY KEY ({', '.join(claves)}))")
    db.execute("""CREATE TABLE IF NOT EXISTS etl_cargas (id INTEGER PRIMARY KEY, inicio TEXT, segundos REAL, estado TEXT,
                  nuevas INT, modificadas INT, eliminadas INT, venta_origen REAL, venta_destino REAL, mensaje TEXT, detalle TEXT)""")
    return db


def cargar_incremental(db, datos, ahora):
    """Compara la huella de cada fila contra SQLite y escribe solo las diferencias."""
    cambios = {}
    for destino, claves, cols in TABLAS.values():
        k = [cols.index(c) for c in claves]
        origen = {tuple(f[i] for i in k): (f, huella(f)) for f in datos[destino]}
        actual = {tuple(r[:-1]): r[-1] for r in db.execute(f"SELECT {', '.join(claves)}, _hash FROM raw_{destino}")}
        if actual and not origen:
            raise ErrorETL(f"La tabla {destino} llego vacia desde SQL Server. No se borro nada.")
        nuevas = [c for c in origen if c not in actual]
        modif = [c for c in origen if c in actual and origen[c][1] != actual[c]]
        elim = [c for c in actual if c not in origen]
        marcas = ", ".join("?" * (len(cols) + 2))
        db.executemany(f"INSERT OR REPLACE INTO raw_{destino} VALUES ({marcas})", [(*origen[c][0], origen[c][1], ahora) for c in nuevas + modif])
        db.executemany(f"DELETE FROM raw_{destino} WHERE {' AND '.join(c + ' = ?' for c in claves)}", elim)
        cambios[destino] = {"nuevas": len(nuevas), "modificadas": len(modif), "eliminadas": len(elim),
                            "claves": {"nuevas": nuevas[:20], "modificadas": modif[:20], "eliminadas": elim[:20]}}
    return cambios


# ============================ MODELO ESTRELLA ============================
MODELO = """
DROP TABLE IF EXISTS dim_cliente; DROP TABLE IF EXISTS dim_producto; DROP TABLE IF EXISTS dim_empleado;
DROP TABLE IF EXISTS dim_transportista; DROP TABLE IF EXISTS dim_fecha; DROP TABLE IF EXISTS hecho_pedidos; DROP TABLE IF EXISTS hecho_ventas;

CREATE TABLE dim_cliente AS SELECT CustomerID AS cliente_id, CompanyName AS cliente, City AS ciudad, Country AS pais FROM raw_clientes;
CREATE TABLE dim_producto AS SELECT p.ProductID AS producto_id, p.ProductName AS producto, COALESCE(c.CategoryName, 'Sin categoria') AS categoria,
       p.UnitPrice AS precio_lista, p.UnitsInStock AS stock, p.UnitsOnOrder AS en_camino, p.ReorderLevel AS punto_reorden, p.Discontinued AS descontinuado
  FROM raw_productos p LEFT JOIN raw_categorias c ON c.CategoryID = p.CategoryID;
CREATE TABLE dim_empleado AS SELECT EmployeeID AS empleado_id, FirstName || ' ' || LastName AS empleado, Title AS cargo FROM raw_empleados;
CREATE TABLE dim_transportista AS SELECT ShipperID AS transportista_id, CompanyName AS transportista FROM raw_transportistas;
CREATE TABLE dim_fecha AS WITH RECURSIVE f(d) AS (SELECT MIN(OrderDate) FROM raw_pedidos UNION ALL SELECT date(d, '+1 day') FROM f WHERE d < (SELECT MAX(OrderDate) FROM raw_pedidos))
  SELECT d AS fecha, CAST(strftime('%Y', d) AS INT) AS anio, CAST(strftime('%m', d) AS INT) AS mes, (CAST(strftime('%m', d) AS INT) + 2) / 3 AS trimestre FROM f WHERE d IS NOT NULL;

-- Grano: un pedido (flete y fechas de despacho viven aqui para no duplicarlos por linea)
CREATE TABLE hecho_pedidos AS SELECT OrderID AS pedido_id, CustomerID AS cliente_id, EmployeeID AS empleado_id, ShipVia AS transportista_id,
       OrderDate AS fecha, RequiredDate AS fecha_requerida, ShippedDate AS fecha_despacho, COALESCE(Freight, 0) AS flete
  FROM raw_pedidos WHERE OrderDate IS NOT NULL;
-- Grano: una linea de pedido
CREATE TABLE hecho_ventas AS SELECT d.OrderID AS pedido_id, d.ProductID AS producto_id, d.Quantity AS cantidad, d.UnitPrice AS precio, d.Discount AS descuento,
       d.UnitPrice * d.Quantity AS venta_bruta, d.UnitPrice * d.Quantity * (1 - d.Discount) AS venta_neta
  FROM raw_detalle d JOIN hecho_pedidos p ON p.pedido_id = d.OrderID;
CREATE UNIQUE INDEX ix_ped ON hecho_pedidos(pedido_id);
CREATE INDEX ix_ven ON hecho_ventas(pedido_id);
"""


def ejecutar_etl(cfg, con=None, preguntar=False):
    """Devuelve el resumen de la carga. Si algo falla, SQLite conserva los ultimos datos buenos."""
    with candado:
        t0, ahora = time.time(), datetime.now().isoformat(sep=" ", timespec="seconds")
        db = abrir_db()
        r = {"inicio": ahora, "estado": "ERROR", "nuevas": 0, "modificadas": 0, "eliminadas": 0, "origen": None, "destino": None, "mensaje": "", "cambios": {}}
        propia = con is None
        try:
            con = con or conectar(cfg, preguntar)
            for _ in range(3):      # si entra una venta justo durante la lectura, relee
                datos, n, venta = extraer(con)
                if n == len(datos["detalle"]):
                    break
            antes = dict(db.execute("SELECT OrderID, SUM(UnitPrice * Quantity * (1 - Discount)) FROM raw_detalle GROUP BY OrderID"))
            db.execute("BEGIN")
            r["cambios"] = cargar_incremental(db, datos, ahora)
            for k in ("nuevas", "modificadas", "eliminadas"):
                r[k] = sum(c[k] for c in r["cambios"].values())
            if r["nuevas"] or r["modificadas"] or r["eliminadas"] or not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'hecho_ventas'").fetchone():
                for orden in MODELO.split(";"):
                    db.execute(orden)
            destino = db.execute("SELECT COALESCE(SUM(venta_neta), 0) FROM hecho_ventas").fetchone()[0]
            r["origen"], r["destino"] = round(venta, 2), round(destino, 2)
            r["estado"] = "OK" if abs(venta - destino) <= 1 else "DIFERENCIA"
            if r["estado"] != "OK":
                r["mensaje"] = f"La venta de SQL Server y SQLite difiere en {venta - destino:,.2f}. Hay lineas sin pedido o pedidos sin fecha."
            db.execute("COMMIT")
            r["primera"] = not antes
            r["delta_venta"] = round(destino - sum(antes.values()), 2)
        except Exception as e:
            if db.in_transaction:
                db.execute("ROLLBACK")
            r.update(nuevas=0, modificadas=0, eliminadas=0, cambios={}, estado="ERROR",
                     mensaje=str(e) if isinstance(e, ErrorETL) else explicar_general(e, cfg))
        finally:
            if propia and con is not None:
                con.close()
        r["segundos"] = round(time.time() - t0, 2)
        db.execute("INSERT INTO etl_cargas (inicio, segundos, estado, nuevas, modificadas, eliminadas, venta_origen, venta_destino, mensaje, detalle) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (ahora, r["segundos"], r["estado"], r["nuevas"], r["modificadas"], r["eliminadas"], r["origen"], r["destino"], r["mensaje"], json.dumps(r["cambios"])))
        db.execute("DELETE FROM etl_cargas WHERE id <= (SELECT MAX(id) FROM etl_cargas) - 500")
        db.close()
        print(f"[{ahora[11:]}] {r['estado']}: {r['nuevas']} nuevas, {r['modificadas']} modificadas, {r['eliminadas']} eliminadas ({r['segundos']} s) {r['mensaje']}")
        return r


def explicar_general(e, cfg):
    if type(e).__module__ == "pyodbc":
        if e.args and e.args[0] in ("42S02", "42S22"):
            return "La base no tiene las tablas o columnas esperadas de Northwind: " + str(e.args[-1])
        return explicar(e, cfg["sqlserver"])
    return f"{type(e).__name__}: {e}"


# ============================ DATOS PARA EL DASHBOARD ============================
def datos_dashboard(cfg):
    db = abrir_db()
    try:
        db.execute("BEGIN")
        q = lambda s: [list(f) for f in db.execute(s)]
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'hecho_ventas'").fetchone():
            return {"vacio": True, "cargas": q("SELECT inicio, segundos, estado, nuevas, modificadas, eliminadas, venta_origen, venta_destino, mensaje FROM etl_cargas ORDER BY id DESC LIMIT 20")}
        return {
            "corte": db.execute("SELECT MAX(fecha) FROM hecho_pedidos").fetchone()[0],
            "costo": cfg.getfloat("dashboard", "costo_supuesto", fallback=60),
            "segundos": cfg.getint("dashboard", "segundos_auto", fallback=30),
            "clientes": q("SELECT cliente_id, cliente, ciudad, pais FROM dim_cliente"),
            "productos": q("SELECT producto_id, producto, categoria, precio_lista, stock, en_camino, punto_reorden, descontinuado FROM dim_producto"),
            "empleados": q("SELECT empleado_id, empleado, cargo FROM dim_empleado"),
            "transportistas": q("SELECT transportista_id, transportista FROM dim_transportista"),
            "pedidos": q("SELECT pedido_id, cliente_id, empleado_id, transportista_id, fecha, fecha_requerida, fecha_despacho, flete FROM hecho_pedidos ORDER BY pedido_id"),
            "ventas": q("SELECT pedido_id, producto_id, cantidad, precio, descuento, venta_neta FROM hecho_ventas"),
            "cargas": q("SELECT inicio, segundos, estado, nuevas, modificadas, eliminadas, venta_origen, venta_destino, mensaje FROM etl_cargas ORDER BY id DESC LIMIT 20"),
            "filas": {d: db.execute(f"SELECT COUNT(*) FROM raw_{d}").fetchone()[0] for d, _, _ in TABLAS.values()},
        }
    finally:
        db.close()


# ============================ SERVIDOR LOCAL ============================
def crear_servidor(cfg, puerto, con=None):
    class Web(BaseHTTPRequestHandler):
        def enviar(self, cuerpo, tipo="application/json", codigo=200):
            b = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
            self.send_response(codigo)
            self.send_header("Content-Type", tipo + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def permitido(self):        # solo este computador: ningun otro sitio web puede leer los datos
            return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")

        def responder(self, fn):
            try:
                self.enviar(fn())
            except Exception as e:
                self.enviar({"error": f"{type(e).__name__}: {e}"}, codigo=500)

        def do_GET(self):
            if not self.permitido():
                return self.enviar({"error": "No permitido"}, codigo=403)
            if self.path == "/":
                return self.enviar((AQUI / "dashboard.html").read_bytes(), "text/html")
            if self.path == "/lib/jspdf.umd.min.js":      # genera el informe PDF sin internet
                return self.enviar((AQUI / "lib" / "jspdf.umd.min.js").read_bytes(), "text/javascript")
            if self.path == "/api/estado":
                return self.enviar({"app": SERVICIO})
            if self.path == "/api/datos":
                return self.responder(lambda: datos_dashboard(cfg))
            self.enviar({"error": "No existe"}, codigo=404)

        def do_POST(self):
            if not self.permitido() or self.headers.get("X-ETL") != "1":
                return self.enviar({"error": "No permitido"}, codigo=403)
            if self.path == "/api/actualizar":
                return self.responder(lambda: {"carga": ejecutar_etl(cfg, con), "datos": datos_dashboard(cfg)})
            self.enviar({"error": "No existe"}, codigo=404)

        def log_message(self, *a):
            pass

    ThreadingHTTPServer.allow_reuse_address = sys.platform != "win32"
    return ThreadingHTTPServer(("127.0.0.1", puerto), Web)


def ya_corre(puerto):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/api/estado", timeout=1) as r:
            return json.load(r).get("app") == SERVICIO
    except Exception:
        return False


def main():
    cfg = leer_config()
    puerto = cfg.getint("dashboard", "puerto", fallback=8765)
    if ya_corre(puerto):
        print("La app ya estaba corriendo: actualizo y abro el dashboard.")
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{puerto}/api/actualizar", method="POST", headers={"X-ETL": "1"}, data=b""), timeout=120).read()
        webbrowser.open(f"http://127.0.0.1:{puerto}/")
        return
    instalar_librerias()
    ejecutar_etl(cfg, preguntar=True)
    try:
        web = crear_servidor(cfg, puerto)
    except OSError:
        raise ErrorETL(f"El puerto {puerto} esta ocupado por otro programa. Cambia 'puerto' en config.ini.")
    url = f"http://127.0.0.1:{puerto}/"
    print(f"\nDashboard abierto en {url}\nDeja esta terminal abierta y usa el boton Actualizar. Para detener: Ctrl + C\n")
    webbrowser.open(url)
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        print("\nDetenido. Los datos quedaron guardados en", DB)


if __name__ == "__main__":
    try:
        main()
    except ErrorETL as e:
        print("\nERROR:", e)
        sys.exit(1)
