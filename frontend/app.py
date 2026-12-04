"""frontend: lo que ve el cliente de S-Patitas (catálogo, carrito, pedido y citas de estética).

El carrito vive en la sesión (cookie firmada con FLASK_SECRET_KEY), por eso el frontend
puede tener varias réplicas sin perder carritos.
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from flask import Flask, flash, redirect, render_template, request, session, url_for
from prometheus_client import Counter

import obs

# Para la Demo 1 (commit -> pipeline -> Argo CD) cambien VERSION o BANNER y hagan push.
VERSION = "v1.3.0"
BANNER = "¡Bienvenidos a S-Patitas v1.2! Despliegue automático con Tekton y Argo CD 🐾 GUF!"

PRODUCTOS_URL = os.getenv("PRODUCTOS_URL", "http://svc-productos:8080")
ORDENES_URL = os.getenv("ORDENES_URL", "http://svc-ordenes:8080")
CITAS_URL = os.getenv("CITAS_URL", "http://svc-citas:8080")
TZ = ZoneInfo(os.getenv("TZ_TIENDA", "America/Mexico_City"))

AGREGADOS = Counter("frontend_carrito_agregados_total", "Productos agregados al carrito")
PEDIDOS = Counter("frontend_pedidos_enviados_total", "Pedidos enviados desde la tienda", ["resultado"])
CITAS = Counter("frontend_citas_enviadas_total", "Citas solicitadas desde la tienda", ["resultado"])

EMOJIS = {"alimento": "🦴", "juguetes": "🧸", "accesorios": "🎀", "higiene": "🧴"}


def backend(metodo, url, **kw):
    r = requests.request(metodo, url, timeout=5, **kw)
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = {}
    return r.status_code, cuerpo


def create_app():
    app = Flask(__name__)
    app.secret_key = os.getenv("FLASK_SECRET_KEY", "solo-para-desarrollo")
    log = obs.setup(app)

    @app.context_processor
    def globales():
        carrito = session.get("carrito", {})
        return {"version": VERSION, "banner": BANNER, "emojis": EMOJIS,
                "en_carrito": sum(i["cantidad"] for i in carrito.values())}

    @app.get("/")
    def catalogo():
        categoria = request.args.get("categoria", "")
        try:
            codigo, productos = backend("GET", f"{PRODUCTOS_URL}/productos", params={"categoria": categoria} if categoria else None)
        except requests.RequestException as e:
            codigo, productos = 503, {"error": str(e)}
        if codigo != 200:
            # Falla del backend: se registra como ERROR (con trace_id) y el frontend responde 502,
            # así la falla se ve en Grafana, en la traza y en Loki (Demo 3).
            log.error("El catálogo respondió %s: %s", codigo, productos.get("error", "") if isinstance(productos, dict) else "")
            flash("El catálogo no está disponible en este momento 😿", "error")
            return render_template("catalogo.html", productos=[], categoria=categoria), 502
        return render_template("catalogo.html", productos=productos, categoria=categoria)

    @app.post("/carrito/agregar")
    def agregar():
        pid = request.form["producto_id"]
        carrito = session.get("carrito", {})
        item = carrito.get(pid, {"nombre": request.form["nombre"], "precio": float(request.form["precio"]), "cantidad": 0})
        item["cantidad"] += 1
        carrito[pid] = item
        session["carrito"] = carrito
        AGREGADOS.inc()
        flash(f"{item['nombre']} agregado al carrito", "ok")
        return redirect(request.referrer or url_for("catalogo"))

    @app.post("/carrito/quitar")
    def quitar():
        carrito = session.get("carrito", {})
        carrito.pop(request.form["producto_id"], None)
        session["carrito"] = carrito
        return redirect(url_for("ver_carrito"))

    @app.get("/carrito")
    def ver_carrito():
        carrito = session.get("carrito", {})
        total = sum(i["precio"] * i["cantidad"] for i in carrito.values())
        return render_template("carrito.html", carrito=carrito, total=total)

    @app.post("/pedido")
    def pedido():
        carrito = session.get("carrito", {})
        if not carrito:
            flash("Tu carrito está vacío", "error")
            return redirect(url_for("catalogo"))
        items = [{"producto_id": pid, "cantidad": i["cantidad"]} for pid, i in carrito.items()]
        try:
            codigo, cuerpo = backend("POST", f"{ORDENES_URL}/ordenes",
                                     json={"cliente": request.form.get("cliente", "Cliente"), "items": items})
        except requests.RequestException as e:
            log.error("Servicio de pedidos no disponible: %s", e)
            codigo, cuerpo = 503, {"error": "servicio de pedidos no disponible"}
        if codigo == 201:
            PEDIDOS.labels("ok").inc()
            session["carrito"] = {}
            return redirect(url_for("ver_pedido", oid=cuerpo["id"]))
        PEDIDOS.labels("error").inc()
        if codigo >= 500:
            log.error("Falló la creación del pedido (%s): %s", codigo, cuerpo)
        flash(f"No se pudo generar el pedido: {cuerpo.get('error', 'error desconocido')}", "error")
        return redirect(url_for("ver_carrito"))

    @app.get("/pedido/<oid>")
    def ver_pedido(oid):
        codigo, orden = backend("GET", f"{ORDENES_URL}/ordenes/{oid}")
        if codigo != 200:
            flash("Pedido no encontrado", "error")
            return redirect(url_for("catalogo"))
        return render_template("pedido.html", orden=orden)

    @app.get("/citas")
    def citas():
        fecha = request.args.get("fecha") or datetime.now(TZ).date().isoformat()
        try:
            _, disp = backend("GET", f"{CITAS_URL}/disponibilidad", params={"fecha": fecha})
            _, info = backend("GET", f"{CITAS_URL}/servicios")
            _, agenda = backend("GET", f"{CITAS_URL}/citas", params={"fecha": fecha})
        except requests.RequestException as e:
            log.error("Servicio de citas no disponible: %s", e)
            flash("La agenda no está disponible en este momento 😿", "error")
            disp, info, agenda = {"libres": [], "llena": True, "ocupadas": 0, "capacidad": 0}, {"servicios": {}}, []
        return render_template("citas.html", fecha=fecha, disp=disp, servicios=info.get("servicios", {}), agenda=agenda)

    @app.post("/citas")
    def agendar():
        datos = {k: request.form.get(k, "") for k in ("mascota", "especie", "dueno", "telefono", "servicio", "fecha", "hora")}
        try:
            codigo, cuerpo = backend("POST", f"{CITAS_URL}/citas", json=datos)
        except requests.RequestException as e:
            log.error("Servicio de citas no disponible: %s", e)
            codigo, cuerpo = 503, {"error": "servicio de citas no disponible"}
        if codigo == 201:
            CITAS.labels("ok").inc()
            flash(f"¡Cita agendada para {cuerpo['mascota']} el {cuerpo['fecha']} a las {cuerpo['hora']}! ✂️", "ok")
        else:
            CITAS.labels("error").inc()
            flash(f"No se pudo agendar: {cuerpo.get('error', 'error desconocido')}", "error")
        return redirect(url_for("citas", fecha=datos["fecha"]))

    return app
