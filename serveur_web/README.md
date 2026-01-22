# Serveur WebSocket + Dashboard

Ce projet propose un serveur WebSocket multi-clients, des clients CLI/GUI, et un dashboard web pour visualiser les connexions et les echanges (sans contenu).

## Fonctionnalites
- Serveur WS avec routage entre clients.
- Clients CLI (`WSClient.py`) et client GUI PyQt5 (`WSClientUI.py`).
- Dashboard web (Flask + Three.js) avec graphe interactif et journal des echanges.
- Notifications "admin" pour les echanges (le dashboard se connecte comme admin).

## Structure
- `serverWS/WSServer.py` : serveur WebSocket.
- `serverWS/WSClient.py` : client CLI.
- `serverWS/WSClientUI.py` : client GUI (PyQt5).
- `serverWS/dashboard_app.py` : serveur Flask du dashboard.
- `serverWS/templates/` + `serverWS/static/` : interface web.
- `serverWS/Context.py` : host/port par defaut.

## Prerequis
- Python 3.10+ recommande.
- Paquets Python:
  - `websocket-server`
  - `websocket-client`
  - `flask`
  - (optionnel) `PyQt5` pour `WSClientUI.py`
  - (optionnel) `python-vlc` + VLC pour la video dans le client GUI

Installation rapide:
```bash
python -m pip install websocket-server websocket-client flask
```

## Configuration rapide
Les host/port par defaut sont definis dans `serverWS/Context.py`:
- `Context.dev()` -> `127.0.0.1:8080`
- `Context.prod()` -> `192.168.4.230:9000`

Le serveur `serverWS/WSServer.py` lance **prod** par defaut.  
Si tu veux travailler en local, change le `__main__` pour utiliser `WSServer.dev()` ou modifie `Context.prod()`.

## Lancer le projet

### 1) Demarrer le serveur WS
```bash
python serverWS/WSServer.py
```

### 2) Demarrer des clients CLI
```bash
python serverWS/WSClient.py Client1
python serverWS/WSClient.py Client2
```

### 3) Demarrer le dashboard web
```bash
python serverWS/dashboard_app.py
```
Puis ouvrir: `http://localhost:5000`

Le dashboard se connecte en admin (nom par defaut `ADMIN_DASHBOARD`).  
Il recoit les events `ADMIN_*` pour afficher les echanges et la liste des clients.

### 4) (Optionnel) Client GUI
```bash
python serverWS/WSClientUI.py
```

## Depannage
- Si le dashboard affiche "erreur", verifier que `serverWS/WSServer.py` tourne bien sur le meme host/port que `Context.prod()`.
- Si tu changes l'IP/port serveur, mets a jour `serverWS/Context.py`.
- Le graphe Three.js est servi localement via `serverWS/static/three.module.min.js`.
