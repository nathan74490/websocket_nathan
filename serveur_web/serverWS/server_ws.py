"""Backward compatible entrypoint.

The project previously had a `server_ws.py` based on a simple echo server.
To match the Mermaid sequence diagrams in /dynamiques, the actual server
implementation is now in `WSServer.py`.
"""

from Context import Context
from WSServer import WSServer


if __name__ == "__main__":
    WSServer(Context.dev()).start()
