import threading
import time
from pathlib import Path

from flask import Flask, jsonify

STATIC = Path(__file__).resolve().parent.parent / "static"


def create(engine, weather=None):
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    lock, cache = threading.Lock(), {"t": 0, "v": None}

    @app.get("/")
    def home():
        return app.send_static_file("index.html")

    @app.get("/api/state")
    def state():
        with lock:                       # many open phones still cost one calculation a second
            if time.monotonic() - cache["t"] > 1 or cache["v"] is None:
                cache["v"], cache["t"] = engine.view(), time.monotonic()
            r = jsonify(cache["v"])
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/details")
    def details_page():
        return app.send_static_file("details.html")

    @app.get("/api/details")
    def details():
        r = jsonify(engine.store.details())
        r.headers["Cache-Control"] = "no-store"
        return r

    if weather:
        @app.get("/weather")
        def weather_page():
            return app.send_static_file("weather.html")

        @app.get("/api/weather")
        def weather_state():
            r = jsonify(weather.view())
            r.headers["Cache-Control"] = "no-store"
            return r

    @app.get("/health")
    def health():
        age = engine.clock() - engine.last_tick
        return ({"ok": age < 120}, 200 if age < 120 or not engine.last_tick else 503)

    return app
