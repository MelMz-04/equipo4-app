"""svc-productos: catálogo de la tienda S-Patitas (MongoDB, colección productos)."""
import os

from flask import Flask, abort, jsonify, request
from prometheus_client import Counter, Gauge
from pymongo import MongoClient

import obs

PRODUCTOS_TOTAL = Gauge("productos_catalogo_total", "Productos en el catálogo")
PRODUCTOS_BAJA = Gauge("productos_existencia_baja", "Productos con existencia menor a 3")
CONSULTAS = Counter("productos_consultas_total", "Consultas al catálogo")


def conectar():
    cliente = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=3000)
    return cliente[os.getenv("MONGO_DB", "spatitas")]


def limpiar(p):
    p = dict(p)
    p["id"] = str(p.pop("_id"))
    return p


def create_app(db=None):
    app = Flask(__name__)
    log = obs.setup(app)
    col = (db if db is not None else conectar())["productos"]

    def actualizar_gauges():
        PRODUCTOS_TOTAL.set(col.count_documents({}))
        PRODUCTOS_BAJA.set(col.count_documents({"existencia": {"$lt": 3}}))

    obs.al_hacer_scrape(app, actualizar_gauges)

    @app.get("/productos")
    def listar():
        CONSULTAS.inc()
        categoria = request.args.get("categoria")
        filtro = {"categoria": categoria} if categoria else {}
        return jsonify([limpiar(p) for p in col.find(filtro).sort("nombre", 1)])

    @app.get("/productos/<pid>")
    def obtener(pid):
        p = col.find_one({"_id": pid})
        if not p:
            abort(404, description="producto no encontrado")
        return limpiar(p)

    @app.post("/productos/<pid>/descontar")
    def descontar(pid):
        cantidad = int((request.get_json(silent=True) or {}).get("cantidad", 1))
        if cantidad < 1:
            abort(400, description="cantidad inválida")
        r = col.find_one_and_update(
            {"_id": pid, "existencia": {"$gte": cantidad}}, {"$inc": {"existencia": -cantidad}}
        )
        if not r:
            log.warning("Sin existencia suficiente para %s (pedidas %d)", pid, cantidad)
            return {"error": "sin existencia suficiente"}, 409
        log.info("Existencia de %s descontada en %d", pid, cantidad)
        return {"ok": True, "existencia": r["existencia"] - cantidad}

    return app
