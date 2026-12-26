"""
Inserta una venta al azar en Northwind para ver el tablero actualizarse.
  Play                                -> inserta 1 venta
  python simular_ventas.py 5          -> inserta 5 ventas
  python simular_ventas.py --limpiar  -> borra todas las ventas de prueba
Escribe en tu base: las ventas quedan marcadas con ShipName = 'PRUEBA_ETL'.
"""
import random
import sys

import app

MARCA = "PRUEBA_ETL"


def vender(cur):
    cliente, pais = random.choice(cur.execute("SELECT CustomerID, Country FROM dbo.Customers").fetchall())
    empleado = random.choice(cur.execute("SELECT EmployeeID FROM dbo.Employees").fetchall())[0]
    transporte = random.choice(cur.execute("SELECT ShipperID FROM dbo.Shippers").fetchall())[0]
    productos = cur.execute("SELECT ProductID, ProductName, UnitPrice FROM dbo.Products WHERE Discontinued = 0").fetchall()
    fecha = cur.execute("SELECT MAX(OrderDate) FROM dbo.Orders").fetchone()[0]
    pedido = cur.execute(
        "SET NOCOUNT ON; "
        "INSERT INTO dbo.Orders (CustomerID, EmployeeID, OrderDate, RequiredDate, ShipVia, Freight, ShipName, ShipCountry) "
        "VALUES (?, ?, ?, DATEADD(day, 28, ?), ?, ?, ?, ?); "
        "SELECT CAST(SCOPE_IDENTITY() AS int);",
        cliente, empleado, fecha, fecha, transporte, random.randint(5, 80), MARCA, pais).fetchone()[0]
    total = 0
    for pid, nombre, precio in random.sample(productos, random.randint(1, 4)):
        cantidad, dcto = random.randint(5, 40), random.choice([0, 0, 0.05, 0.1])
        cur.execute("INSERT INTO dbo.[Order Details] (OrderID, ProductID, UnitPrice, Quantity, Discount) VALUES (?, ?, ?, ?, ?)",
                    pedido, pid, precio, cantidad, dcto)
        total += float(precio) * cantidad * (1 - dcto)
        print(f"   {cantidad} x {nombre} a {precio:.2f} (descuento {dcto:.0%})")
    print(f"Pedido {pedido} de {cliente.strip()}: {total:,.2f}")


def main():
    app.instalar_librerias()
    con = app.conectar(app.leer_config(), preguntar=True)
    con.autocommit = False          # la venta entra completa o no entra
    cur = con.cursor()
    try:
        if "--limpiar" in sys.argv:
            cur.execute("DELETE d FROM dbo.[Order Details] AS d JOIN dbo.Orders AS o ON o.OrderID = d.OrderID WHERE o.ShipName = ?", MARCA)
            print("Ventas de prueba borradas:", cur.execute("DELETE FROM dbo.Orders WHERE ShipName = ?", MARCA).rowcount)
        else:
            for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 1):
                vender(cur)
        con.commit()
        print("Listo. Ahora aprieta Actualizar en el tablero.")
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


if __name__ == "__main__":
    try:
        main()
    except app.ErrorETL as e:
        print("ERROR:", e)
