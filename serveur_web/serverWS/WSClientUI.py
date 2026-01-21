import base64
import json
import os
import sys
import threading
import time
import uuid

from PyQt5 import QtCore, QtGui, QtWidgets

try:
    from PyQt5 import QtMultimedia
    QT_MULTIMEDIA_AVAILABLE = True
except Exception:
    QtMultimedia = None
    QT_MULTIMEDIA_AVAILABLE = False

try:
    from PyQt5 import QtMultimediaWidgets
    QT_VIDEO_AVAILABLE = True
except Exception:
    QtMultimediaWidgets = None
    QT_VIDEO_AVAILABLE = False

try:
    import vlc
    VLC_AVAILABLE = True
    VLC_IMPORT_ERROR = None
except Exception as exc:
    vlc = None
    VLC_AVAILABLE = False
    VLC_IMPORT_ERROR = exc

from Context import Context
from Message import Message, MessageType
from WSClient import WSClient


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
VIDEO_WARN_BYTES = 20 * 1024 * 1024


def _guess_audio_ext(payload):
    if payload.startswith(b"RIFF") and payload[8:12] == b"WAVE":
        return "wav"
    if payload.startswith(b"ID3") or payload[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if payload.startswith(b"OggS"):
        return "ogg"
    if payload[4:8] == b"ftyp":
        return "m4a"
    return "bin"


def _guess_video_ext(payload):
    if payload[4:8] == b"ftyp":
        return "mp4"
    if payload.startswith(b"\x1a\x45\xdf\xa3"):
        return "mkv"
    if payload.startswith(b"RIFF") and payload[8:12] == b"AVI ":
        return "avi"
    return "mp4"


def _timestamp():
    return time.strftime("%H:%M:%S")


def _safe_file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _find_vlc_install():
    candidates = [
        os.environ.get("VLC_PATH"),
        os.path.join(os.environ.get("ProgramFiles", ""), "VideoLAN", "VLC"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "VideoLAN", "VLC"),
    ]
    for path in candidates:
        if path and os.path.isdir(path):
            return path
    return None


def _bootstrap_vlc():
    global VLC_AVAILABLE, VLC_IMPORT_ERROR, vlc
    def _try_instance():
        try:
            test_instance = vlc.Instance()
            try:
                test_instance.release()
            except Exception:
                pass
            return True, None
        except Exception as exc:
            return False, exc

    if VLC_AVAILABLE:
        ok, exc = _try_instance()
        if ok:
            return True
        VLC_AVAILABLE = False
        VLC_IMPORT_ERROR = exc
    vlc_path = _find_vlc_install()
    if vlc_path:
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(vlc_path)
            except OSError:
                pass
        os.environ["VLC_PLUGIN_PATH"] = os.path.join(vlc_path, "plugins")
        os.environ["PATH"] = vlc_path + os.pathsep + os.environ.get("PATH", "")
    try:
        import importlib
        if vlc is None:
            vlc = importlib.import_module("vlc")
        ok, exc = _try_instance()
        if ok:
            VLC_AVAILABLE = True
            VLC_IMPORT_ERROR = None
            return True
        VLC_AVAILABLE = False
        VLC_IMPORT_ERROR = exc
        return False
    except Exception as exc:
        VLC_AVAILABLE = False
        VLC_IMPORT_ERROR = exc
        return False


def _media_status_name(status):
    if not QT_MULTIMEDIA_AVAILABLE:
        return str(status)
    mapping = {
        QtMultimedia.QMediaPlayer.NoMedia: "NoMedia",
        QtMultimedia.QMediaPlayer.LoadingMedia: "LoadingMedia",
        QtMultimedia.QMediaPlayer.LoadedMedia: "LoadedMedia",
        QtMultimedia.QMediaPlayer.StalledMedia: "StalledMedia",
        QtMultimedia.QMediaPlayer.BufferingMedia: "BufferingMedia",
        QtMultimedia.QMediaPlayer.BufferedMedia: "BufferedMedia",
        QtMultimedia.QMediaPlayer.EndOfMedia: "EndOfMedia",
        QtMultimedia.QMediaPlayer.InvalidMedia: "InvalidMedia",
    }
    return mapping.get(status, str(status))


def _player_state_name(state):
    if not QT_MULTIMEDIA_AVAILABLE:
        return str(state)
    mapping = {
        QtMultimedia.QMediaPlayer.StoppedState: "Stopped",
        QtMultimedia.QMediaPlayer.PlayingState: "Playing",
        QtMultimedia.QMediaPlayer.PausedState: "Paused",
    }
    return mapping.get(state, str(state))


class WSClientQt(QtCore.QObject):
    log_signal = QtCore.pyqtSignal(str)
    message_signal = QtCore.pyqtSignal(object)
    image_signal = QtCore.pyqtSignal(bytes, str)
    audio_signal = QtCore.pyqtSignal(bytes, str)
    video_signal = QtCore.pyqtSignal(bytes, str)
    status_signal = QtCore.pyqtSignal(bool, str)
    error_signal = QtCore.pyqtSignal(str)

    def __init__(self, ctx, username="Client"):
        super().__init__()
        self._client = WSClient(ctx, username)
        self.ws = self._client.ws
        self.ws.on_open = self.on_open
        self.ws.on_message = self.on_message
        self.ws.on_error = self.on_error
        self.ws.on_close = self.on_close

    @property
    def connected(self):
        return self._client.connected

    def on_open(self, ws):
        self._client.connected = True
        message = Message(MessageType.DECLARATION, emitter=self._client.username, receiver="", value="")
        ws.send(message.to_json())
        self.status_signal.emit(True, "connected")
        self.log_signal.emit(f"[{_timestamp()}] connected as {self._client.username}")

    def on_close(self, ws, close_status_code, close_msg):
        self._client.connected = False
        self.status_signal.emit(False, "disconnected")
        self.log_signal.emit(f"[{_timestamp()}] disconnected")

    def on_error(self, ws, error):
        self.error_signal.emit(str(error))
        self.log_signal.emit(f"[{_timestamp()}] error: {error}")

    def on_message(self, ws, message):
        received_msg = Message.from_json(message)

        if received_msg.message_type == MessageType.SYS_MESSAGE and received_msg.value == "ping":
            pong_msg = Message(MessageType.SYS_MESSAGE, emitter=self._client.username, receiver="", value="pong")
            ws.send(pong_msg.to_json())
            return

        if received_msg.message_type in [
            MessageType.RECEPTION.TEXT,
            MessageType.RECEPTION.IMAGE,
            MessageType.RECEPTION.AUDIO,
            MessageType.RECEPTION.VIDEO,
        ]:
            ack_msg = Message(MessageType.SYS_MESSAGE, emitter=self._client.username, receiver="", value="MESSAGE OK")
            ws.send(ack_msg.to_json())

        payload = {
            "type": received_msg.message_type,
            "emitter": received_msg.emitter,
            "receiver": received_msg.receiver,
            "value": received_msg.value,
        }
        self.message_signal.emit(payload)

        if received_msg.message_type == MessageType.RECEPTION.IMAGE:
            raw = self._decode_media_payload(received_msg.value, "IMG:")
            if not raw:
                self.error_signal.emit(f"[{_timestamp()}] invalid image payload from {received_msg.emitter}")
            else:
                self.image_signal.emit(raw, received_msg.emitter)
        elif received_msg.message_type == MessageType.RECEPTION.AUDIO:
            raw = self._decode_media_payload(received_msg.value, "AUDIO:")
            if not raw:
                self.error_signal.emit(f"[{_timestamp()}] invalid audio payload from {received_msg.emitter}")
            else:
                self.audio_signal.emit(raw, received_msg.emitter)
        elif received_msg.message_type == MessageType.RECEPTION.VIDEO:
            raw = self._decode_media_payload(received_msg.value, "VIDEO:")
            if not raw:
                self.error_signal.emit(f"[{_timestamp()}] invalid video payload from {received_msg.emitter}")
            else:
                self.video_signal.emit(raw, received_msg.emitter)

    def disconnect(self):
        if self._client.connected:
            disconnect_msg = Message(MessageType.SYS_MESSAGE, emitter=self._client.username, receiver="", value="Disconnect")
            self._client.ws.send(disconnect_msg.to_json())
        self._client.ws.close()

    def connect(self):
        self._client.connect()

    def send(self, value, dest):
        try:
            self._client.send(value, dest)
            return True
        except Exception as exc:
            self.error_signal.emit(f"[{_timestamp()}] send failed: {exc}")
            return False

    def send_image(self, filepath, dest):
        try:
            self._client.send_image(filepath, dest)
            return True
        except Exception as exc:
            self.error_signal.emit(f"[{_timestamp()}] image send failed: {exc}")
            return False

    def send_audio(self, filepath, dest):
        try:
            self._client.send_audio(filepath, dest)
            return True
        except Exception as exc:
            self.error_signal.emit(f"[{_timestamp()}] audio send failed: {exc}")
            return False

    def send_video(self, filepath, dest):
        try:
            self._client.send_video(filepath, dest)
            return True
        except Exception as exc:
            self.error_signal.emit(f"[{_timestamp()}] video send failed: {exc}")
            return False

    @staticmethod
    def _decode_media_payload(value, prefix):
        if not isinstance(value, str):
            return None
        if value.startswith(prefix):
            value = value[len(prefix):]
        try:
            return base64.b64decode(value)
        except Exception:
            return None


class ImagePanel(QtWidgets.QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = None
        self.setAlignment(QtCore.Qt.AlignCenter)
        self.setObjectName("imagePanel")
        self.setText("No image received")
        self.setMinimumHeight(260)

    def set_image(self, pixmap):
        self._pixmap = pixmap
        if self._pixmap:
            self.setText("")
        self._refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self):
        if not self._pixmap:
            return
        scaled = self._pixmap.scaled(
            self.size(),
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation,
        )
        self.setPixmap(scaled)


class ChatWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        _bootstrap_vlc()
        self.client = None
        self.client_thread = None
        self.audio_index = 0
        self.video_index = 0
        self.client_list = []
        self.video_backend = "none"
        self.vlc_instance = None
        self.vlc_player = None
        self.media_dir = os.path.join(os.path.dirname(__file__), "received_media")
        self.video_dir = os.path.join(os.path.dirname(__file__), "received_video")

        self.setWindowTitle("Global Chat System")
        self.resize(1200, 760)

        self._build_ui()
        self._apply_style()

    def _build_ui(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)

        outer = QtWidgets.QVBoxLayout(central)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(12)

        header = QtWidgets.QFrame()
        header.setObjectName("panel")
        header_layout = QtWidgets.QHBoxLayout(header)
        header_layout.setContentsMargins(14, 10, 14, 10)
        header_layout.setSpacing(10)

        title = QtWidgets.QLabel("Global Chat System")
        title.setObjectName("title")
        header_layout.addWidget(title)
        header_layout.addStretch(1)

        self.name_input = QtWidgets.QLineEdit("Client")
        self.name_input.setPlaceholderText("Name")
        self.name_input.setFixedWidth(140)
        header_layout.addWidget(self.name_input)

        default_ctx = Context.prod()
        self.host_input = QtWidgets.QLineEdit(default_ctx.host)
        self.host_input.setPlaceholderText("Host")
        self.host_input.setFixedWidth(160)
        header_layout.addWidget(self.host_input)

        self.port_input = QtWidgets.QLineEdit(str(default_ctx.port))
        self.port_input.setPlaceholderText("Port")
        self.port_input.setFixedWidth(80)
        header_layout.addWidget(self.port_input)

        self.connect_button = QtWidgets.QPushButton("Connect")
        self.connect_button.setProperty("state", "disconnected")
        self.connect_button.clicked.connect(self._toggle_connection)
        header_layout.addWidget(self.connect_button)

        self.status_label = QtWidgets.QLabel("offline")
        self.status_label.setObjectName("status")
        header_layout.addWidget(self.status_label)

        outer.addWidget(header)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        outer.addWidget(splitter, 1)

        left_widget = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)

        self.log_box = QtWidgets.QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("Waiting for messages...")
        left_layout.addWidget(self.log_box, 1)

        input_card = QtWidgets.QFrame()
        input_card.setObjectName("panel")
        input_layout = QtWidgets.QGridLayout(input_card)
        input_layout.setContentsMargins(14, 10, 14, 10)
        input_layout.setSpacing(8)

        send_to_label = QtWidgets.QLabel("Send to")
        send_to_label.setObjectName("section")
        input_layout.addWidget(send_to_label, 0, 0)

        self.dest_combo = QtWidgets.QComboBox()
        self.dest_combo.addItems(["SERVER", "ALL"])
        input_layout.addWidget(self.dest_combo, 0, 1, 1, 3)

        message_label = QtWidgets.QLabel("Message")
        message_label.setObjectName("section")
        input_layout.addWidget(message_label, 1, 0)

        self.message_input = QtWidgets.QLineEdit()
        self.message_input.setPlaceholderText("Type your message...")
        self.message_input.returnPressed.connect(self._send_text)
        input_layout.addWidget(self.message_input, 1, 1, 1, 3)

        self.attach_button = QtWidgets.QToolButton()
        self.attach_button.setObjectName("attachButton")
        self.attach_button.setText("+")
        self.attach_button.setFixedSize(32, 32)
        self.attach_button.clicked.connect(self._attach_file)
        input_layout.addWidget(self.attach_button, 2, 1)

        self.send_button = QtWidgets.QPushButton("Send")
        self.send_button.clicked.connect(self._send_text)
        input_layout.addWidget(self.send_button, 2, 2, 1, 2)

        left_layout.addWidget(input_card)

        right_widget = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)

        image_card = QtWidgets.QFrame()
        image_card.setObjectName("panel")
        image_layout = QtWidgets.QVBoxLayout(image_card)
        image_layout.setContentsMargins(14, 10, 14, 10)
        image_layout.setSpacing(8)

        image_title = QtWidgets.QLabel("Images")
        image_title.setObjectName("section")
        image_layout.addWidget(image_title)

        self.image_panel = ImagePanel()
        image_layout.addWidget(self.image_panel, 1)

        right_layout.addWidget(image_card, 1)

        video_card = QtWidgets.QFrame()
        video_card.setObjectName("panel")
        video_layout = QtWidgets.QVBoxLayout(video_card)
        video_layout.setContentsMargins(14, 10, 14, 10)
        video_layout.setSpacing(8)

        video_title = QtWidgets.QLabel("Video")
        video_title.setObjectName("section")
        video_layout.addWidget(video_title)

        if VLC_AVAILABLE:
            self.video_backend = "vlc"
            self.video_widget = QtWidgets.QFrame()
            self.video_widget.setObjectName("videoSurface")
            self.video_widget.setAttribute(QtCore.Qt.WA_NativeWindow, True)
            self.video_widget.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors, True)
            self.video_widget.setMinimumHeight(180)
            video_layout.addWidget(self.video_widget, 1)
        elif QT_VIDEO_AVAILABLE:
            self.video_backend = "qt"
            self.video_widget = QtMultimediaWidgets.QVideoWidget()
            self.video_widget.setMinimumHeight(180)
            video_layout.addWidget(self.video_widget, 1)
        else:
            self.video_backend = "none"
            self.video_widget = None
            video_placeholder = QtWidgets.QLabel("Video playback requires VLC or PyQt5 QtMultimedia.")
            video_placeholder.setObjectName("imagePanel")
            video_placeholder.setAlignment(QtCore.Qt.AlignCenter)
            video_layout.addWidget(video_placeholder, 1)

        self.video_list = QtWidgets.QListWidget()
        video_layout.addWidget(self.video_list)
        self.video_list.itemDoubleClicked.connect(lambda _item: self._play_video())

        self.video_status = QtWidgets.QLabel("")
        video_layout.addWidget(self.video_status)

        video_controls = QtWidgets.QHBoxLayout()
        self.play_video_button = QtWidgets.QPushButton("Play")
        self.play_video_button.clicked.connect(self._play_video)
        self.stop_video_button = QtWidgets.QPushButton("Stop")
        self.stop_video_button.clicked.connect(self._stop_video)
        video_controls.addWidget(self.play_video_button)
        video_controls.addWidget(self.stop_video_button)
        self.open_video_button = QtWidgets.QPushButton("Open")
        self.open_video_button.clicked.connect(self._open_video_external)
        video_controls.addWidget(self.open_video_button)
        video_layout.addLayout(video_controls)

        right_layout.addWidget(video_card, 1)

        audio_card = QtWidgets.QFrame()
        audio_card.setObjectName("panel")
        audio_layout = QtWidgets.QVBoxLayout(audio_card)
        audio_layout.setContentsMargins(14, 10, 14, 10)
        audio_layout.setSpacing(8)

        audio_title = QtWidgets.QLabel("Audio")
        audio_title.setObjectName("section")
        audio_layout.addWidget(audio_title)

        self.audio_list = QtWidgets.QListWidget()
        audio_layout.addWidget(self.audio_list, 1)

        self.audio_status = QtWidgets.QLabel("")
        audio_layout.addWidget(self.audio_status)

        controls = QtWidgets.QHBoxLayout()
        self.play_button = QtWidgets.QPushButton("Play")
        self.play_button.clicked.connect(self._play_audio)
        self.stop_button = QtWidgets.QPushButton("Stop")
        self.stop_button.clicked.connect(self._stop_audio)
        controls.addWidget(self.play_button)
        controls.addWidget(self.stop_button)
        audio_layout.addLayout(controls)

        right_layout.addWidget(audio_card, 1)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)

        if not QT_MULTIMEDIA_AVAILABLE:
            self.play_button.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.audio_status.setText("Audio playback requires PyQt5 QtMultimedia.")
            if self.video_backend == "qt":
                self.play_video_button.setEnabled(False)
                self.stop_video_button.setEnabled(False)
                self.video_status.setText("Video playback requires PyQt5 QtMultimedia.")
        if self.video_backend == "none":
            self.play_video_button.setEnabled(False)
            self.stop_video_button.setEnabled(False)
            self.video_status.setText("Video playback requires VLC or PyQt5 QtMultimedia.")

    def _apply_style(self):
        font = QtGui.QFont("Trebuchet MS", 10)
        QtWidgets.QApplication.instance().setFont(font)

        self.setStyleSheet(
            """
            QMainWindow {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #eef2f7, stop:1 #f8fbff);
            }
            QFrame#panel {
                background: #ffffff;
                border: 1px solid #e1e5ee;
                border-radius: 12px;
            }
            QLabel#title {
                font-size: 18px;
                font-weight: 600;
                color: #1d2633;
            }
            QLabel#section {
                font-size: 12px;
                font-weight: 600;
                color: #5a6b85;
            }
            QLabel#status {
                color: #5a6b85;
            }
            QTextEdit, QLineEdit, QListWidget {
                background: #f6f8fc;
                border: 1px solid #dbe1ec;
                border-radius: 8px;
                padding: 6px;
            }
            QPushButton {
                background: #1f6feb;
                color: white;
                border: none;
                border-radius: 10px;
                padding: 6px 14px;
            }
            QPushButton:hover {
                background: #1b5fd4;
            }
            QPushButton[state="connected"] {
                background: #e74c3c;
            }
            QPushButton[state="connected"]:hover {
                background: #cf3b2f;
            }
            QToolButton#attachButton {
                background: #f0f3f8;
                border: 1px solid #dbe1ec;
                border-radius: 16px;
                font-size: 18px;
            }
            QToolButton#attachButton:hover {
                background: #e6ebf3;
            }
            QLabel#imagePanel {
                color: #8b98ad;
            }
            QFrame#videoSurface {
                background: #0b0f16;
                border: 1px solid #1b2230;
                border-radius: 8px;
            }
            QSplitter::handle {
                background: #dbe1ec;
            }
            """
        )

    def _toggle_connection(self):
        if self.client and self.client.connected:
            self._disconnect_client()
        else:
            self._connect_client()

    def _connect_client(self):
        username = self.name_input.text().strip() or "Client"
        host = self.host_input.text().strip()
        port_text = self.port_input.text().strip()
        if not host:
            self._append_log("Host is required.")
            return
        if not port_text.isdigit():
            self._append_log("Port must be a number.")
            return
        port = int(port_text)

        ctx = Context(host, port)
        self.client = WSClientQt(ctx, username=username)
        self.client.log_signal.connect(self._append_log)
        self.client.message_signal.connect(self._handle_message)
        self.client.image_signal.connect(self._handle_image)
        self.client.audio_signal.connect(self._handle_audio)
        self.client.video_signal.connect(self._handle_video)
        self.client.status_signal.connect(self._set_connected)
        self.client.error_signal.connect(self._append_log)

        self.client_thread = threading.Thread(target=self.client.connect, daemon=True)
        self.client_thread.start()
        self._append_log(f"[{_timestamp()}] connecting to {host}:{port}...")
        self._update_client_list([])

    def _disconnect_client(self):
        if not self.client:
            return
        try:
            self.client.disconnect()
        except Exception as exc:
            self._append_log(f"[{_timestamp()}] disconnect failed: {exc}")

    def _set_connected(self, connected, reason):
        if connected:
            self.connect_button.setText("Disconnect")
            self.connect_button.setProperty("state", "connected")
            self.status_label.setText("online")
            self.name_input.setEnabled(False)
            self.host_input.setEnabled(False)
            self.port_input.setEnabled(False)
        else:
            self.connect_button.setText("Connect")
            self.connect_button.setProperty("state", "disconnected")
            self.status_label.setText("offline")
            self.name_input.setEnabled(True)
            self.host_input.setEnabled(True)
            self.port_input.setEnabled(True)
            self._update_client_list([])
        self.connect_button.style().polish(self.connect_button)

    def _handle_message(self, payload):
        msg_type = payload.get("type", "")
        emitter = payload.get("emitter", "unknown")
        receiver = payload.get("receiver", "") or "-"
        value = payload.get("value", "")
        if msg_type in ("RECEPTION_CLIENT_LIST", "CLIENT_LIST"):
            self._update_client_list(value)
            self._append_log(f"[{_timestamp()}] client list updated")
            return
        if msg_type in (MessageType.RECEPTION.IMAGE, MessageType.ENVOI.IMAGE):
            content = "[image]"
        elif msg_type in (MessageType.RECEPTION.AUDIO, MessageType.ENVOI.AUDIO):
            content = "[audio]"
        elif msg_type in (MessageType.RECEPTION.VIDEO, MessageType.ENVOI.VIDEO):
            content = "[video]"
        else:
            content = value
        self._append_log(f"[{_timestamp()}] {emitter} -> {receiver}: {content}")

    def _normalize_client_list(self, value):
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
        clean = []
        for item in items:
            if not item:
                continue
            clean.append(str(item))
        return clean

    def _update_client_list(self, value):
        current = self.dest_combo.currentText() if hasattr(self, "dest_combo") else "SERVER"
        clients = self._normalize_client_list(value)
        me = (self.name_input.text() or "").strip()
        filtered = [c for c in clients if c and c != me and not str(c).upper().startswith("ADMIN")]
        unique = sorted(set(filtered), key=str.lower)
        self.client_list = unique

        self.dest_combo.blockSignals(True)
        self.dest_combo.clear()
        self.dest_combo.addItem("SERVER")
        self.dest_combo.addItem("ALL")
        for name in unique:
            if name not in ("SERVER", "ALL"):
                self.dest_combo.addItem(name)
        if current and self.dest_combo.findText(current) != -1:
            self.dest_combo.setCurrentText(current)
        else:
            self.dest_combo.setCurrentText("SERVER")
        self.dest_combo.blockSignals(False)

    def _handle_image(self, raw, emitter):
        pixmap = QtGui.QPixmap()
        if pixmap.loadFromData(raw):
            self.image_panel.set_image(pixmap)
            self._append_log(f"[{_timestamp()}] image received from {emitter}")
        else:
            self._append_log(f"[{_timestamp()}] image decode failed")

    def _handle_audio(self, raw, emitter):
        if not raw:
            self._append_log(f"[{_timestamp()}] audio payload empty from {emitter}")
            return
        os.makedirs(self.media_dir, exist_ok=True)
        ext = _guess_audio_ext(raw)
        name = f"audio_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.{ext}"
        path = os.path.join(self.media_dir, name)
        try:
            with open(path, "wb") as handle:
                handle.write(raw)
        except OSError as exc:
            self._append_log(f"[{_timestamp()}] audio save failed: {exc}")
            return

        self.audio_index += 1
        label = f"{self.audio_index}. {emitter} - audio"
        item = QtWidgets.QListWidgetItem(label)
        item.setData(QtCore.Qt.UserRole, path)
        self.audio_list.addItem(item)
        self._append_log(f"[{_timestamp()}] audio received from {emitter}")

    def _handle_video(self, raw, emitter):
        if not raw:
            self._append_log(f"[{_timestamp()}] video payload empty from {emitter}")
            return
        os.makedirs(self.video_dir, exist_ok=True)
        ext = _guess_video_ext(raw)
        name = f"video_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.{ext}"
        path = os.path.join(self.video_dir, name)
        try:
            with open(path, "wb") as handle:
                handle.write(raw)
        except OSError as exc:
            self._append_log(f"[{_timestamp()}] video save failed: {exc}")
            return

        self.video_index += 1
        size_mb = len(raw) / (1024 * 1024)
        label = f"{self.video_index}. {emitter} - video ({size_mb:.1f} MB)"
        item = QtWidgets.QListWidgetItem(label)
        item.setData(QtCore.Qt.UserRole, path)
        self.video_list.addItem(item)
        self.video_list.setCurrentItem(item)
        self._append_log(f"[{_timestamp()}] video received from {emitter} -> {path}")

    def _send_text(self):
        if not self.client or not self.client.connected:
            self._append_log(f"[{_timestamp()}] not connected")
            return
        dest = self.dest_combo.currentText().strip() or "SERVER"
        text = self.message_input.text().strip()
        if not text:
            return
        if self.client.send(text, dest):
            self._append_log(f"[{_timestamp()}] me -> {dest}: {text}")
            self.message_input.clear()

    def _safe_send_media(self, path, dest, kind):
        if not self.client or not self.client.connected:
            self._append_log(f"[{_timestamp()}] not connected")
            return
        if not os.path.isfile(path):
            self._append_log(f"[{_timestamp()}] file not found: {path}")
            return
        size = _safe_file_size(path)
        if size is None:
            self._append_log(f"[{_timestamp()}] file size unavailable: {path}")
            return
        if size == 0:
            self._append_log(f"[{_timestamp()}] empty file: {path}")
            return
        if kind == "video" and size > VIDEO_WARN_BYTES:
            mb = size / (1024 * 1024)
            self._append_log(f"[{_timestamp()}] warning: video size {mb:.1f} MB, may fail")

        senders = {
            "image": self.client.send_image,
            "audio": self.client.send_audio,
            "video": self.client.send_video,
        }
        sender = senders.get(kind)
        if not sender:
            self._append_log(f"[{_timestamp()}] unsupported media type: {kind}")
            return
        if sender(path, dest):
            self._append_log(f"[{_timestamp()}] {kind} sent to {dest}")

    def _attach_file(self):
        if not self.client or not self.client.connected:
            self._append_log(f"[{_timestamp()}] not connected")
            return
        dest = self.dest_combo.currentText().strip() or "SERVER"
        filters = (
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;"
            "Video (*.mp4 *.mov *.mkv *.avi *.webm);;"
            "Audio (*.mp3 *.wav *.ogg *.m4a);;"
            "All files (*.*)"
        )
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select media", "", filters)
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXTS:
            self._safe_send_media(path, dest, "image")
        elif ext in VIDEO_EXTS:
            self._safe_send_media(path, dest, "video")
        elif ext in AUDIO_EXTS:
            self._safe_send_media(path, dest, "audio")
        else:
            self._append_log(f"[{_timestamp()}] unsupported file type: {ext}")

    def _play_audio(self):
        if not QT_MULTIMEDIA_AVAILABLE:
            self._append_log(f"[{_timestamp()}] audio playback not available")
            return
        item = self.audio_list.currentItem()
        if not item:
            return
        path = item.data(QtCore.Qt.UserRole)
        if not path or not os.path.exists(path):
            self._append_log(f"[{_timestamp()}] audio file missing")
            return
        if not hasattr(self, "audio_player"):
            self.audio_player = QtMultimedia.QMediaPlayer()
            self._wire_audio_player()
        url = QtCore.QUrl.fromLocalFile(path)
        self.audio_player.setMedia(QtMultimedia.QMediaContent(url))
        self.audio_player.play()
        self.audio_status.setText(f"Playing: {os.path.basename(path)}")

    def _stop_audio(self):
        if hasattr(self, "audio_player"):
            self.audio_player.stop()
            self.audio_status.setText("")

    def _play_video(self):
        if self.video_backend == "none" or self.video_widget is None:
            self._append_log(f"[{_timestamp()}] video playback not available")
            return
        item = self.video_list.currentItem()
        if not item:
            self._append_log(f"[{_timestamp()}] no video selected")
            return
        path = item.data(QtCore.Qt.UserRole)
        if not path or not os.path.exists(path):
            self._append_log(f"[{_timestamp()}] video file missing")
            return
        if self.video_backend == "vlc":
            if not self._ensure_vlc_player():
                self._append_log(f"[{_timestamp()}] VLC backend not ready")
                return
            media = self.vlc_instance.media_new(path)
            self.vlc_player.set_media(media)
            result = self.vlc_player.play()
            if result == -1:
                self._append_log(f"[{_timestamp()}] VLC failed to play")
                self.video_status.setText("Video error: VLC failed to play")
                return
        else:
            if not QT_MULTIMEDIA_AVAILABLE or not QT_VIDEO_AVAILABLE:
                self._append_log(f"[{_timestamp()}] video playback not available")
                return
            if not hasattr(self, "video_player"):
                self.video_player = QtMultimedia.QMediaPlayer()
                self.video_player.setVideoOutput(self.video_widget)
                self._wire_video_player()
            url = QtCore.QUrl.fromLocalFile(path)
            self.video_player.setMedia(QtMultimedia.QMediaContent(url))
            self.video_player.play()
        size = _safe_file_size(path)
        if size is None:
            self.video_status.setText(f"Playing: {os.path.basename(path)}")
        else:
            self.video_status.setText(f"Playing: {os.path.basename(path)} ({size / (1024 * 1024):.1f} MB)")
        self._append_log(f"[{_timestamp()}] video play requested: {path} (backend={self.video_backend})")

    def _stop_video(self):
        if self.video_backend == "vlc":
            if self.vlc_player is not None:
                self.vlc_player.stop()
                self.video_status.setText("")
        elif hasattr(self, "video_player"):
            self.video_player.stop()
            self.video_status.setText("")

    def _open_video_external(self):
        item = self.video_list.currentItem()
        if not item:
            self._append_log(f"[{_timestamp()}] no video selected")
            return
        path = item.data(QtCore.Qt.UserRole)
        if not path or not os.path.exists(path):
            self._append_log(f"[{_timestamp()}] video file missing")
            return
        url = QtCore.QUrl.fromLocalFile(path)
        if not QtGui.QDesktopServices.openUrl(url):
            self._append_log(f"[{_timestamp()}] failed to open video externally")

    def _ensure_vlc_player(self):
        if not VLC_AVAILABLE:
            if not _bootstrap_vlc():
                hint = "install VLC and python-vlc"
                if VLC_IMPORT_ERROR:
                    hint = f"VLC not available ({VLC_IMPORT_ERROR}); install VLC and python-vlc"
                self._append_log(f"[{_timestamp()}] {hint}")
                return False
        if self.video_widget is None:
            self._append_log(f"[{_timestamp()}] VLC video widget missing")
            return False
        if self.vlc_instance is None:
            try:
                self.vlc_instance = vlc.Instance()
            except Exception as exc:
                self._append_log(f"[{_timestamp()}] VLC init failed: {exc}")
                return False
        if self.vlc_player is None:
            try:
                self.vlc_player = self.vlc_instance.media_player_new()
            except Exception as exc:
                self._append_log(f"[{_timestamp()}] VLC player failed: {exc}")
                return False
            win_id = int(self.video_widget.winId())
            if sys.platform.startswith("win"):
                self.vlc_player.set_hwnd(win_id)
            elif sys.platform.startswith("linux"):
                self.vlc_player.set_xwindow(win_id)
            elif sys.platform == "darwin":
                self.vlc_player.set_nsobject(win_id)
        return True

    def _wire_audio_player(self):
        player = getattr(self, "audio_player", None)
        if not player:
            return
        try:
            player.error.connect(self._on_audio_error)
        except Exception:
            pass
        try:
            player.errorOccurred.connect(self._on_audio_error)
        except Exception:
            pass
        try:
            player.mediaStatusChanged.connect(self._on_audio_status)
        except Exception:
            pass
        try:
            player.stateChanged.connect(self._on_audio_state)
        except Exception:
            pass

    def _wire_video_player(self):
        player = getattr(self, "video_player", None)
        if not player:
            return
        try:
            player.error.connect(self._on_video_error)
        except Exception:
            pass
        try:
            player.errorOccurred.connect(self._on_video_error)
        except Exception:
            pass
        try:
            player.mediaStatusChanged.connect(self._on_video_status)
        except Exception:
            pass
        try:
            player.stateChanged.connect(self._on_video_state)
        except Exception:
            pass

    def _on_audio_error(self, *args):
        if hasattr(self, "audio_player"):
            error = self.audio_player.errorString()
            if error:
                self._append_log(f"[{_timestamp()}] audio playback error: {error}")

    def _on_audio_status(self, status):
        name = _media_status_name(status)
        self._append_log(f"[{_timestamp()}] audio status: {name}")

    def _on_audio_state(self, state):
        name = _player_state_name(state)
        self._append_log(f"[{_timestamp()}] audio state: {name}")

    def _on_video_error(self, *args):
        if hasattr(self, "video_player"):
            error = self.video_player.errorString()
            if error:
                self._append_log(f"[{_timestamp()}] video playback error: {error}")
                self.video_status.setText(f"Video error: {error}")
                self._append_log(f"[{_timestamp()}] tip: try Open or install VLC (python-vlc)")

    def _on_video_status(self, status):
        name = _media_status_name(status)
        self._append_log(f"[{_timestamp()}] video status: {name}")

    def _on_video_state(self, state):
        name = _player_state_name(state)
        self._append_log(f"[{_timestamp()}] video state: {name}")

    def _append_log(self, text):
        self.log_box.append(text)

    def closeEvent(self, event):
        if self.client and self.client.connected:
            try:
                self.client.disconnect()
            except Exception:
                pass
        super().closeEvent(event)


def main():
    app = QtWidgets.QApplication(sys.argv)
    window = ChatWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
