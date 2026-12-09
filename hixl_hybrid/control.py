# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import json
import socket
import struct
import time

MAX_MESSAGE_BYTES = 64 * 1024
PHASES = (
    ("appliance", "WRITE", 0x11),
    ("appliance", "READ", 0x22),
    ("server", "WRITE", 0x33),
    ("server", "READ", 0x44),
)


def recv_exact(sock: socket.socket, length: int) -> bytes:
    chunks = []
    remaining = length
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("control peer closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def send_message(sock: socket.socket, message: dict) -> None:
    body = json.dumps(message, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_MESSAGE_BYTES:
        raise ValueError("control message is too large")
    sock.sendall(struct.pack("!I", len(body)) + body)


def recv_message(sock: socket.socket) -> dict:
    length = struct.unpack("!I", recv_exact(sock, 4))[0]
    if not 0 < length <= MAX_MESSAGE_BYTES:
        raise ValueError(f"invalid control message length: {length}")
    message = json.loads(recv_exact(sock, length).decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("control message must be a JSON object")
    if message.get("type") == "error":
        raise RuntimeError(f"remote failure at {message.get('stage', 'unknown')}: "
                           f"{message.get('error', 'unknown error')}")
    return message


def expect_message(sock: socket.socket, event: str) -> dict:
    message = recv_message(sock)
    if message.get("event") != event:
        raise RuntimeError(f"expected control event {event}, received {message}")
    return message


def synchronize(sock: socket.socket, event: str, **fields) -> dict:
    send_message(sock, {"event": event, **fields})
    return expect_message(sock, event)


def open_control(role: str, local_ip: str, peer_ip: str, port: int,
                 timeout_s: float) -> socket.socket:
    connection = None
    try:
        if role == "appliance":
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.settimeout(timeout_s)
                listener.bind((local_ip, port))
                listener.listen(1)
                connection, _ = listener.accept()
            finally:
                listener.close()
        else:
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    connection = socket.create_connection((peer_ip, port), timeout=5.0)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
        connection.settimeout(timeout_s)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connection
    except BaseException:
        if connection is not None:
            connection.close()
        raise


def report_error(sock: socket.socket, stage: str, error: BaseException) -> None:
    try:
        send_message(sock, {
            "type": "error",
            "stage": stage,
            "error": str(error)[:4096],
        })
    except (OSError, ValueError):
        pass
