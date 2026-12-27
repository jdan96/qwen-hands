"""python3 qh_bridge.py SOCKET: stdin and stdout, connected to a server that
runs already. Claude Code wants to start its MCP server itself; the one of
qh_voice.py has been listening to the user since before Claude was there."""
import os
import socket
import sys
import threading

s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])


def back():
    while data := s.recv(65536):
        while data:
            data = data[os.write(1, data):]
    os._exit(0)  # the server has ended


threading.Thread(target=back, daemon=True).start()
while data := os.read(0, 65536):
    s.sendall(data)
s.shutdown(socket.SHUT_WR)
