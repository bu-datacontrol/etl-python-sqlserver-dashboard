# ETL con Python · SQL Server → SQLite → Tablero gerencial

**ETL incremental hecho en Python, de punta a punta y con un solo clic.** Extrae los datos de SQL Server, detecta qué filas cambiaron con un hash, las carga en un modelo estrella, valida el resultado contra el origen y actualiza un tablero HTML con informe ejecutivo en PDF.

**[▶ Ver la aplicación en vivo](https://bu-datacontrol.github.io/etl-python-sqlserver-dashboard/)** · funciona en el navegador, sin instalar nada

En la demo puedes **insertar, modificar o anular una venta y ver cómo la carga detecta el cambio**. Ahí el origen está simulado en el navegador, porque GitHub Pages no ejecuta Python; en la versión real, el ETL lo ejecuta `app.py` contra SQL Server.

![Una venta entra al origen y el tablero se actualiza](docs/img/demo.gif)

> Datos: **Northwind**, la base de ejemplo pública de Microsoft (830 pedidos, 2.155 líneas de venta, 91 clientes y 77 productos, entre jul-1996 y may-1998).

---

## Arquitectura

```mermaid
flowchart LR
    A[(SQL Server<br/>Northwind)] -->|1 · Extraer<br/>solo lectura| B[Python<br/>app.py]
    B -->|2 · Transformar<br/>limpieza + SHA-256 por fila| B
    B -->|3 · Cargar<br/>solo las diferencias| C[(SQLite<br/>copia + modelo estrella)]
    C -->|4 · Validar<br/>venta neta vs origen| B
    C --> D[Tablero HTML<br/>7 pestañas + PDF]
    D -->|botón Actualizar<br/>o cada 30 s| B
```

## 1. El ETL en Python (`app.py`)

| Etapa | Función | Qué hace |
|---|---|---|
| **Extraer** | `extraer()` | Lee 7 tablas de SQL Server en modo solo lectura |
| **Transformar** | `limpiar()` · `huella()` | Normaliza fechas, montos y textos; calcula un hash SHA-256 por fila |
| **Cargar** | `cargar_incremental()` | Compara hashes y escribe solo las filas nuevas, modificadas o eliminadas |
| **Modelar** | `MODELO` | Construye 5 dimensiones y 2 tablas de hechos |
| **Validar** | `ejecutar_etl()` | Compara la venta neta de SQL Server con la de SQLite y registra cada carga |

**Decisiones de diseño**
- **Hash en vez del último `OrderID`.** El último número solo detecta ventas nuevas: una venta anulada o corregida dejaría el tablero inflado.
- **Dos tablas de hechos de grano distinto.** El flete vive en `hecho_pedidos`; en `hecho_ventas` se sumaría una vez por producto.
- **Los detalles se leen antes que los pedidos.** Si entra una venta durante la lectura, nunca queda una línea sin su pedido.
- **SQLite como capa intermedia.** El tablero no consulta la base operacional en cada clic.

**Salvaguardas**
- Toda la carga es una transacción: si algo falla, se conservan los últimos datos buenos.
- Si una tabla llega vacía, no borra lo que ya había.
- Repetir la carga no duplica nada.
- La clave de SQL Server se guarda en el Administrador de credenciales de Windows, nunca en un archivo.

![Pestaña ETL Python](docs/img/02_etl_python.png)

## 2. Tablero gerencial (`dashboard.html`)

- **Pestañas:** Resumen, Ventas, Clientes, Productos, Equipo, Logística y ETL Python.
- **Filtros:** año, mes, país, categoría y vendedor, con comparación contra el **año anterior** o el **mes anterior**. Si el período está incompleto, compara la misma cantidad de días.
- **Prioridades** ordenadas por monto y descomposición del cambio de la venta en cantidad de pedidos y ticket.
- **Informe ejecutivo en PDF** con conclusiones, insights y acciones sugeridas, calculados con reglas sobre los datos filtrados.
- Cada indicador trae su definición.

![Tablero](docs/img/01_tablero.png)

### Hallazgos (1998, hasta el 6 de mayo)

| Indicador | Valor |
|---|---:|
| Venta neta | $440.624 (**+119,4 %** vs mismo período de 1997) |
| Pedidos · ticket promedio | 270 · $1.632 |
| Origen del crecimiento | 91,5 % por más pedidos y 8,5 % por mayor ticket |
| Despacho a tiempo | 96,8 % |

- **Los mínimos de reposición quedan cortos.** Avisan por 2 productos, pero otros 17 tienen menos de 15 días de cobertura.
- **Dependencia de un producto.** *Côte de Blaye* aporta 15,3 % de la venta y su stock alcanza para 12 días.
- **Descuentos dispares.** Un vendedor descuenta 13,5 % de su venta bruta, contra 5,2 % del resto del equipo.
- **Riesgo de abandono.** 4 clientes llevan más del doble de su frecuencia habitual sin comprar.

## Pruebas

El ETL se prueba sin SQL Server, con una base equivalente en memoria: primera carga, repetición, venta nueva, modificación, anulación, tabla vacía, caída del origen y líneas sin pedido.

```bash
pip install pytest
pytest -q          # 9 pruebas
```

## Cómo reproducirlo

1. Ten **Northwind** en SQL Server ([script de Microsoft](https://github.com/microsoft/sql-server-samples/tree/master/samples/databases/northwind-pubs)) y un driver ODBC de SQL Server.
2. Ajusta el servidor en `config.ini`.
3. Ejecuta `python app.py`. Instala lo que falte, hace la primera carga y abre el tablero.
4. Ejecuta un bloque de `probar_ventas.sql` en SSMS y aprieta **Actualizar**.

Para regenerar la demo: `python construir_demo.py`.

## Estructura

```
├── app.py                 # ETL incremental y servidor local
├── dashboard.html         # tablero conectado al ETL
├── index.html             # demo publicada (GitHub Pages)
├── construir_demo.py      # genera index.html
├── config.ini             # servidor, base, puerto y supuestos
├── probar_ventas.sql      # insertar, modificar y borrar ventas de prueba
├── simular_ventas.py      # inserta ventas al azar
├── lib/                   # jsPDF (licencia MIT)
├── tests/                 # pruebas del ETL
└── docs/img/
```

## Límites

- **El margen es estimado:** Northwind no trae costos, así que se usa un supuesto editable (60 % del precio de lista).
- **Lee las tablas completas para comparar hashes.** Sirve para miles de filas; con millones usaría `rowversion` o CDC.
- **Carga periódica, no tiempo real,** y pensada para un solo equipo. Para muchos usuarios haría falta un servidor con control de acceso.

## Stack

Python (sqlite3, pyodbc, http.server) · SQL Server · SQLite · HTML/JavaScript · pytest

---

<sub>Proyecto de portafolio. Desarrollado con apoyo de herramientas de IA para la generación de código. La arquitectura, las decisiones de diseño y la validación de resultados son propias.</sub>
