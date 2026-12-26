/* PRUEBAS PARA EL TABLERO NORTHWIND
   Ejecuta UN bloque a la vez en SSMS (selecciona el bloque y presiona F5) y luego
   aprieta "Actualizar" en el tablero.
   Los pedidos de prueba llevan ShipName = 'PRUEBA_ETL'. El bloque 5 los borra todos.
   Usan la última fecha de venta de Northwind (mayo de 1998) para que entren en el
   período que muestra el tablero. */

USE Northwind;
GO

/* ---------- BLOQUE 0: valor actual. Anótalo para comparar ---------- */
SELECT COUNT(DISTINCT OrderID) AS pedidos,
       CAST(SUM(CAST(UnitPrice AS float) * Quantity * (1 - CAST(Discount AS float))) AS decimal(18, 2)) AS venta_neta
FROM dbo.[Order Details];
GO

/* ---------- BLOQUE 1: venta grande de Alfreds Futterkiste ----------
   100 unidades de Côte de Blaye. Con precio de lista 263,50: +$26.350 y +1 pedido */
SET XACT_ABORT ON;
BEGIN TRANSACTION;
    DECLARE @id int, @fecha datetime;
    SELECT @fecha = MAX(OrderDate) FROM dbo.Orders;

    INSERT INTO dbo.Orders (CustomerID, EmployeeID, OrderDate, RequiredDate, ShipVia, Freight, ShipName, ShipCountry)
    VALUES (N'ALFKI', 1, @fecha, DATEADD(day, 28, @fecha), 1, 50, N'PRUEBA_ETL', N'Germany');
    SET @id = SCOPE_IDENTITY();

    INSERT INTO dbo.[Order Details] (OrderID, ProductID, UnitPrice, Quantity, Discount)
    SELECT @id, ProductID, UnitPrice, 100, 0 FROM dbo.Products WHERE ProductID = 38;
COMMIT TRANSACTION;
SELECT @id AS pedido_nuevo;
GO

/* ---------- BLOQUE 2: cliente que nunca había comprado (Paris spécialités) ----------
   Dos productos, uno con 10% de descuento: +$1.800, +1 pedido, +1 cliente activo */
SET XACT_ABORT ON;
BEGIN TRANSACTION;
    DECLARE @id int, @fecha datetime;
    SELECT @fecha = MAX(OrderDate) FROM dbo.Orders;

    INSERT INTO dbo.Orders (CustomerID, EmployeeID, OrderDate, RequiredDate, ShipVia, Freight, ShipName, ShipCountry)
    VALUES (N'PARIS', 4, @fecha, DATEADD(day, 28, @fecha), 2, 30, N'PRUEBA_ETL', N'France');
    SET @id = SCOPE_IDENTITY();

    INSERT INTO dbo.[Order Details] (OrderID, ProductID, UnitPrice, Quantity, Discount)
    SELECT @id, ProductID, UnitPrice,
           CASE ProductID WHEN 59 THEN 20 ELSE 10 END,
           CASE ProductID WHEN 59 THEN 0.10 ELSE 0 END
    FROM dbo.Products WHERE ProductID IN (59, 20);
COMMIT TRANSACTION;
SELECT @id AS pedido_nuevo;
GO

/* ---------- BLOQUE 3: modificar una venta ----------
   Duplica la cantidad del pedido del bloque 1: +$26.350, sin pedidos nuevos */
UPDATE d SET d.Quantity = d.Quantity * 2
FROM dbo.[Order Details] AS d
JOIN dbo.Orders AS o ON o.OrderID = d.OrderID
WHERE o.ShipName = N'PRUEBA_ETL' AND o.CustomerID = N'ALFKI';
GO

/* ---------- BLOQUE 4: despachar los pedidos de prueba ----------
   No cambia la venta: bajan los "Pendientes" en la pestaña Logística */
UPDATE dbo.Orders SET ShippedDate = OrderDate
WHERE ShipName = N'PRUEBA_ETL' AND ShippedDate IS NULL;
GO

/* ---------- BLOQUE 5: borrar las pruebas ----------
   El tablero debe volver al valor del bloque 0 */
SET XACT_ABORT ON;
BEGIN TRANSACTION;
    DELETE d FROM dbo.[Order Details] AS d
    JOIN dbo.Orders AS o ON o.OrderID = d.OrderID
    WHERE o.ShipName = N'PRUEBA_ETL';
    DELETE FROM dbo.Orders WHERE ShipName = N'PRUEBA_ETL';
COMMIT TRANSACTION;
GO
