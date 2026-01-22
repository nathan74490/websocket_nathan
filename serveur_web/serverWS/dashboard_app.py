import json
import os
import queue
import threading
import time
from datetime import datetime

from flask import Flask, Response, render_template, stream_with_context

from Context import Context
from Message import Message, MessageType
from WSClient import WSClient


DEFAULT_NAME = os.environ.get("DASHBOARD_NAME", "ADMIN_DASHBOARD")


def _load_context():
    return Context.dev()


def _normalize_client_list(value):
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
            items = parsed if isinstance(parsed, list) else []
        except Exception:
            items = [v.strip() for v in value.split(",")]
    else:
        items = []
    names = []
    for item in items:
        if not item:
            continue
        if isinstance(item, dict):
            name = item.get("username") or item.get("name") or item.get("emitter")
        else:
            name = item
        if name:
            names.append(str(name))
    return _filter_client_names(names)


def _normalize_event_payload(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _filter_client_names(names):
    filtered = []
    for name in names:
        if not name:
            continue
        if str(name).upper().startswith("ADMIN"):
            continue
        filtered.append(str(name))
    return filtered


def _normalize_admin_name(name):
    raw = (name or "").strip() or "ADMIN_DASHBOARD"
    if raw.upper().startswith("ADMIN"):
        return raw
    return f"ADMIN_{raw}"


def _to_epoch_seconds(value):
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value).timestamp()
        except Exception:
            return time.time()
    return time.time()


class EventHub:
    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers = set()
        self._snapshots = {}

    def publish(self, event_type, data):
        payload = json.dumps(data, ensure_ascii=True)
        with self._lock:
            self._snapshots[event_type] = payload
            for subscriber in list(self._subscribers):
                subscriber.put((event_type, payload))

    def subscribe(self):
        subscriber = queue.Queue()
        with self._lock:
            self._subscribers.add(subscriber)
            snapshots = list(self._snapshots.items())
        return subscriber, snapshots

    def unsubscribe(self, subscriber):
        with self._lock:
            self._subscribers.discard(subscriber)


class DashboardClient(WSClient):
    def __init__(self, ctx, username, hub):
        self.hub = hub
        self._clients = []
        super().__init__(ctx, username=username)

    def on_open(self, ws):
        self.connected = True
        declaration = Message(
            MessageType.DECLARATION,
            emitter=self.username,
            receiver="",
            value="",
        )
        ws.send(declaration.to_json())
        self.hub.publish("status", {"state": "connected", "name": self.username})
        request = Message(
            MessageType.ENVOI.CLIENT_LIST,
            emitter=self.username,
            receiver=self.username,
            value="",
        )
        ws.send(request.to_json())

    def on_close(self, ws, close_status_code, close_msg):
        self.connected = False
        self.hub.publish(
            "status",
            {"state": "disconnected", "code": close_status_code, "reason": close_msg},
        )

    def on_error(self, ws, error):
        self.hub.publish("status", {"state": "error", "detail": str(error)})

    def _set_clients(self, clients):
        unique = sorted(set(_filter_client_names(clients)), key=str.lower)
        self._clients = unique
        self.hub.publish("client_list", {"clients": unique})

    def _add_client(self, username):
        if not username or str(username).upper().startswith("ADMIN"):
            return
        if username not in self._clients:
            self._clients.append(username)
            self._clients = sorted(set(self._clients), key=str.lower)
            self.hub.publish("client_list", {"clients": self._clients})

    def _remove_client(self, username):
        if not username:
            return
        if username in self._clients:
            self._clients = [name for name in self._clients if name != username]
            self.hub.publish("client_list", {"clients": self._clients})

    def on_message(self, ws, message):
        try:
            received_msg = Message.from_json(message)
        except Exception as exc:
            self.hub.publish("status", {"state": "error", "detail": f"message invalide: {exc}"})
            return

        if received_msg.message_type == MessageType.SYS_MESSAGE and received_msg.value == "ping":
            pong_msg = Message(MessageType.SYS_MESSAGE, emitter=self.username, receiver="", value="pong")
            ws.send(pong_msg.to_json())
            return

        if received_msg.message_type == MessageType.RECEPTION.CLIENT_LIST:
            clients = _normalize_client_list(received_msg.value)
            self._set_clients(clients)
            return

        if received_msg.message_type == MessageType.ADMIN.CLIENT_LIST_FULL:
            clients = _normalize_client_list(received_msg.value)
            self._set_clients(clients)
            return

        if received_msg.message_type == MessageType.ADMIN.CLIENT_CONNECTED:
            payload = _normalize_event_payload(received_msg.value)
            self._add_client(payload.get("username"))
            return

        if received_msg.message_type == MessageType.ADMIN.CLIENT_DISCONNECTED:
            payload = _normalize_event_payload(received_msg.value)
            self._remove_client(payload.get("username"))
            return

        if received_msg.message_type == MessageType.ADMIN.ROUTING_LOG:
            payload = _normalize_event_payload(received_msg.value)
            emitter = payload.get("emitter", "")
            receiver = payload.get("receiver", "")
            kind = payload.get("message_type", "")
            ts = _to_epoch_seconds(payload.get("timestamp"))
            self.hub.publish(
                "exchange",
                {
                    "from": emitter,
                    "to": receiver,
                    "kind": kind,
                    "ts": ts,
                },
            )

    def connect(self):
        self.ws.run_forever(ping_interval=30, ping_timeout=10)


class DashboardBridge:
    def __init__(self, ctx, hub, name):
        self.ctx = ctx
        self.hub = hub
        self.name = _normalize_admin_name(name)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        if not self._thread.is_alive():
            self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            self.hub.publish("status", {"state": "connecting", "url": self.ctx.url()})
            client = DashboardClient(self.ctx, self.name, self.hub)
            try:
                client.connect()
            except Exception as exc:
                self.hub.publish("status", {"state": "error", "detail": str(exc)})
            if self._stop.wait(3):
                break


app = Flask(__name__, template_folder="templates", static_folder="static")
hub = EventHub()
ctx = _load_context()
bridge = DashboardBridge(ctx, hub, DEFAULT_NAME)
bridge.start()


@app.route("/")
def index():
    return render_template("index.html", ws_host=ctx.host, ws_port=ctx.port)


@app.route("/events")
def events():
    subscriber, snapshots = hub.subscribe()

    def stream():
        try:
            for event_type, payload in snapshots:
                yield f"event: {event_type}\ndata: {payload}\n\n"
            while True:
                try:
                    event_type, payload = subscriber.get(timeout=15)
                    yield f"event: {event_type}\ndata: {payload}\n\n"
                except queue.Empty:
                    yield "event: ping\ndata: {}\n\n"
        finally:
            hub.unsubscribe(subscriber)

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    return Response(stream_with_context(stream()), mimetype="text/event-stream", headers=headers)


@app.route("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    debug = os.environ.get("FLASK_DEBUG") == "1"
    app.run(host="0.0.0.0", port=5000, debug=debug, use_reloader=False)
