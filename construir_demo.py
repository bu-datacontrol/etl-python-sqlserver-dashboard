"""Genera index.html (demo de GitHub Pages) con los datos ya cargados en datos/northwind.db.
Uso: ejecuta app.py una vez, borra las ventas de prueba y luego: python construir_demo.py"""
import json

import app

d = app.datos_dashboard(app.leer_config())
if d.get("vacio"):
    raise SystemExit("No hay datos: ejecuta app.py primero.")
d["cargas"] = d["cargas"][:1]
html = (app.AQUI / "dashboard.html").read_text(encoding="utf-8")
datos = json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
marca = "<script>\n/* ===== FORMATO"
assert html.count(marca) == 1
html = html.replace(marca, f"<script>window.DEMO={datos};</script>\n{marca}")
html = html.replace("<title>", '<meta name="robots" content="noindex"><title>', 1)
(app.AQUI / "index.html").write_text(html, encoding="utf-8")
print(f"index.html listo: {len(d['pedidos'])} pedidos, venta neta {sum(v[5] for v in d['ventas']):,.2f}")
