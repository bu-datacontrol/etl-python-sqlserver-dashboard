"""Prueba el ETL sin SQL Server: el origen es una base SQLite adjunta como esquema 'dbo'."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


@pytest.fixture
def origen(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", tmp_path / "datos" / "prueba.db")
    con = sqlite3.connect(":memory:", isolation_level=None)
    con.execute("ATTACH ':memory:' AS dbo")
    for tabla, (_, _, cols) in app.TABLAS.items():
        con.execute(f"CREATE TABLE dbo.[{tabla}] ({', '.join(cols)})")
    con.execute("INSERT INTO dbo.Customers VALUES ('AAAAA', 'Cliente A', 'Santiago', 'Chile')")
    con.execute("INSERT INTO dbo.Categories VALUES (1, 'Bebidas')")
    con.execute("INSERT INTO dbo.Products VALUES (1, 'Te', 1, 10, 50, 0, 5, 0)")
    con.execute("INSERT INTO dbo.Employees VALUES (1, 'Ana', 'Perez', 'Ventas')")
    con.execute("INSERT INTO dbo.Shippers VALUES (1, 'Rapido')")
    vender(con, 100, 10)
    return con


def vender(con, pedido, cantidad, descuento=0):
    con.execute("INSERT INTO dbo.Orders VALUES (?, 'AAAAA', 1, '1998-05-01', '1998-05-29', NULL, 1, 5, 'Chile')", (pedido,))
    con.execute("INSERT INTO dbo.[Order Details] VALUES (?, 1, 10, ?, ?)", (pedido, cantidad, descuento))


def cargar(con):
    return app.ejecutar_etl(app.leer_config(), con)


def cambios(r):
    return r["nuevas"], r["modificadas"], r["eliminadas"]


def test_primera_carga_cuadra_con_el_origen(origen):
    r = cargar(origen)
    assert r["estado"] == "OK" and r["origen"] == r["destino"] == 100


def test_repetir_la_carga_no_duplica(origen):
    cargar(origen)
    assert cambios(cargar(origen)) == (0, 0, 0)


def test_detecta_venta_nueva_con_descuento(origen):
    cargar(origen)
    vender(origen, 101, 10, 0.15)
    r = cargar(origen)
    assert cambios(r) == (2, 0, 0) and r["delta_venta"] == 85


def test_detecta_modificacion(origen):
    cargar(origen)
    origen.execute("UPDATE dbo.[Order Details] SET Quantity = 20")
    r = cargar(origen)
    assert cambios(r) == (0, 1, 0) and r["destino"] == 200


def test_detecta_anulacion(origen):
    vender(origen, 101, 10)
    cargar(origen)
    origen.execute("DELETE FROM dbo.[Order Details] WHERE OrderID = 101")
    origen.execute("DELETE FROM dbo.Orders WHERE OrderID = 101")
    r = cargar(origen)
    assert cambios(r) == (0, 0, 2) and r["destino"] == 100


def test_tabla_vacia_no_borra_los_datos(origen):
    cargar(origen)
    origen.execute("DELETE FROM dbo.Customers")
    assert cargar(origen)["estado"] == "ERROR"
    assert len(app.datos_dashboard(app.leer_config())["clientes"]) == 1


def test_si_falla_el_origen_conserva_los_ultimos_datos(origen):
    cargar(origen)
    origen.execute("DROP TABLE dbo.Orders")
    assert cargar(origen)["estado"] == "ERROR"
    assert len(app.datos_dashboard(app.leer_config())["pedidos"]) == 1


def test_avisa_si_hay_lineas_sin_pedido(origen):
    origen.execute("INSERT INTO dbo.[Order Details] VALUES (999, 1, 10, 5, 0)")
    assert cargar(origen)["estado"] == "DIFERENCIA"


def test_limpieza_de_tipos():
    assert app.limpiar(0.15000000596046448) == 0.15
    assert app.limpiar("ALFKI ") == "ALFKI"
