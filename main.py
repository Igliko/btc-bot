"""python main.py          real odds, fake money
python main.py --demo   made-up market, to see how the screens work"""
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path

from waitress import serve

from bot.engine import Engine
from bot.store import Store
from bot.web import create


def data_dir():
    """Returns (folder, will_it_be_wiped)."""
    chosen = os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
    folder = Path(chosen or Path(__file__).parent / "data")
    folder.mkdir(parents=True, exist_ok=True)
    return folder, bool(os.environ.get("RAILWAY_ENVIRONMENT_NAME")) and not chosen


def build(demo):
    if not demo:
        from bot.sources import Polymarket, PriceFeed
        folder, temporary = data_dir()
        return Engine(PriceFeed(), Polymarket(), Store(str(folder / "btc5m.db")), temporary=temporary), 1.0
    from bot.demo import World
    w = World(seed=7, lag=3)
    e = Engine(w, w, Store(tempfile.mkstemp(suffix=".db")[1]), clock=w.clock, pause=lambda: None, demo=True)
    for _ in range(60 * 150 + 80):       # an hour or so of history to look at
        w.now += 2
        e.tick()
    real_tick = e.tick

    def tick():
        w.now += 1
        real_tick()
    e.tick = tick
    return e, 1.0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    engine, every = build("--demo" in sys.argv)
    threading.Thread(target=engine.run, args=(every,), daemon=True).start()
    weather = None
    if "--demo" not in sys.argv:
        from bot.weather import Weather
        weather = Weather(str(data_dir()[0] / "weather.db"))
        threading.Thread(target=weather.run, daemon=True).start()
    port = int(os.environ.get("PORT", 5000))
    print(f"\n  Open http://localhost:{port}\n", flush=True)
    serve(create(engine, weather), host="0.0.0.0", port=port, threads=6)
