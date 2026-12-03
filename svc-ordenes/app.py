"""svc-ordenes: genera y guarda pedidos (MongoDB, colección ordenes).

Al crear un pedido consulta a svc-productos (precio y existencia) y descuenta inventario,
así la traza de un pedido muestra frontend -> ordenes -> productos -> MongoDB.
"""
import os
from datetime import datetime, timezone

import requests
from bson import ObjectId
from bson.errors import InvalidId
from flask import Flask, abort, jsonify, request
from prometheus_client import Counter
from pymongo import MongoClient

import obs

PRODUCTOS_URL = os.getenv("PRODUCTOS_URL", "http://svc-productos:8080")

ORDENES_CREADAS = Counter("ordenes_creadas_total", "Pedidos creados")
ORDENES_RECHAZADAS = Counter("ordenes_rechazadas_total", "Pedidos rechazados", ["motivo"])
MONTO = Counter("ordenes_monto_pesos_total", "Monto vendido en pesos")
ARTICULOS = Counter("ordenes_articulos_total", "Artículos vendidos")


def conectar():
    cliente = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=3000)
    return cliente[os.getenv("MONGO_DB", "spatitas")]


def obtener_producto(pid):
    r = requests.get(f"{PRODUCTOS_URL}/productos/{pid}", timeout=3)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def descontar_existencia(pid, cantidad):
    r = requests.post(f"{PRODUCTOS_URL}/productos/{pid}/descontar", json={"cantidad": cantidad}, timeout=3)
    if r.status_code == 409:
        return False
    r.raise_for_status()
    return True


def limpiar(o):
    o = dict(o)
    o["id"] = str(o.pop("_id"))
    if isinstance(o.get("creada"), datetime):
        o["creada"] = o["creada"].isoformat()
    return o


def create_app(db=None):
    app = Flask(__name__)
    log = obs.setup(app)
    col = (db if db is not None else conectar())["ordenes"]

    def rechazar(motivo, mensaje, codigo):
        ORDENES_RECHAZADAS.labels(motivo).inc()
        log.warning("Pedido rechazado (%s): %s", motivo, mensaje)
        return {"error": mensaje}, codigo

    @app.post("/ordenes")
    def crear():
        datos = request.get_json(silent=True) or {}
        cliente = str(datos.get("cliente", "")).strip()
        items = datos.get("items") or []
        if not cliente or not items:
            return rechazar("datos", "se requiere cliente e items", 400)

        detalle, total = [], 0.0
        for item in items:
            pid, cantidad = str(item.get("producto_id")), int(item.get("cantidad", 1))
            producto = obtener_producto(pid)
            if producto is None:
                return rechazar("producto", f"producto {pid} no existe", 400)
            if producto["existencia"] < cantidad:
                return rechazar("existencia", f"no hay suficiente {producto['nombre']}", 409)
            subtotal = round(producto["precio"] * cantidad, 2)
            detalle.append({"producto_id": pid, "nombre": producto["nombre"],
                            "precio": producto["precio"], "cantidad": cantidad, "subtotal": subtotal})
            total += subtotal

        for d in detalle:
            if not descontar_existencia(d["producto_id"], d["cantidad"]):
                return rechazar("existencia", f"se agotó {d['nombre']}", 409)

        orden = {"cliente": cliente, "items": detalle, "total": round(total, 2),
                 "estado": "creada", "creada": datetime.now(timezone.utc)}
        orden_id = col.insert_one(orden).inserted_id
        ORDENES_CREADAS.inc()
        MONTO.inc(total)
        ARTICULOS.inc(sum(d["cantidad"] for d in detalle))
        log.info("Pedido %s creado para %s por $%.2f", orden_id, cliente, total)
        orden["_id"] = orden_id
        return limpiar(orden), 201

    @app.get("/ordenes")
    def listar():
        return jsonify([limpiar(o) for o in col.find().sort("creada", -1).limit(50)])

    @app.get("/ordenes/<oid>")
    def obtener(oid):
        try:
            o = col.find_one({"_id": ObjectId(oid)})
        except InvalidId:
            o = None
        if not o:
            abort(404, description="pedido no encontrado")
        return limpiar(o)

    return app
