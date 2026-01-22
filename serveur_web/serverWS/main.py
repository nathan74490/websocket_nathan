"""Small demo script.

Run the server:
  python WSServer.py

Run two clients:
  python WSClient.py Client1
  python WSClient.py Client2

This file is kept as a minimal *blocking* example using `websocket-client`.
"""

import websocket

from Context import Context
from Message import Message, MessageType


URL = Context.dev().url()


if __name__ == "__main__":
    ws = websocket.create_connection(URL, timeout=5)
    print("Connecté")

    # Declaration
    ws.send(Message(MessageType.DECLARATION, emitter="Client1").to_json())
    print("Réponse:", ws.recv())

    # Send a message to Client2 (must be connected and declared)
    ws.send(Message(MessageType.ENVOI, emitter="Client1", receiver="Client2", value="Salut!").to_json())
    print("Réponse:", ws.recv())

    ws.close()
    print("Fermé")
