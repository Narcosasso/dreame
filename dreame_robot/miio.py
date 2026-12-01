"""Protocollo miIO: come si parla in locale (LAN) con i dispositivi Xiaomi/Dreame.

Il robot ascolta su UDP porta 54321. Ogni pacchetto e':

    +---------+---------+-----------+-----------+-----------+------------------+
    | magic   | length  | unknown   | device_id | stamp     | checksum (MD5)   |
    | 0x2131  | 2 byte  | 4 byte    | 4 byte    | 4 byte    | 16 byte          |
    +---------+---------+-----------+-----------+-----------+------------------+
    | payload JSON cifrato con AES-128-CBC                                     |
    +--------------------------------------------------------------------------+

- chiave AES  = md5(token)
- IV          = md5(chiave + token)
- checksum    = md5(header con checksum=token + payload cifrato)

Prima di tutto si manda un pacchetto "hello" (senza cifratura): il robot risponde
con il suo device_id e il suo timestamp, che servono per i pacchetti successivi.

Il token (32 caratteri esadecimali) e' la "password" del dispositivo: senza token
il robot ignora i comandi. Vedi README per come ottenerlo.
"""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import time
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = 0x2131
HEADER_LEN = 32
PORT = 54321
HELLO_PACKET = bytes.fromhex("21310020" + "ff" * 28)


class MiioError(Exception):
    """Errore di comunicazione o risposta di errore dal dispositivo."""


def _md5(data: bytes) -> bytes:
    return hashlib.md5(data).digest()


def parse_token(token: str | bytes) -> bytes:
    if isinstance(token, bytes):
        raw = token
    else:
        try:
            raw = bytes.fromhex(token.strip())
        except ValueError as exc:
            raise ValueError("Il token deve essere una stringa esadecimale di 32 caratteri") from exc
    if len(raw) != 16:
        raise ValueError("Il token deve essere di 16 byte (32 caratteri esadecimali)")
    return raw


def encrypt(plaintext: bytes, token: bytes) -> bytes:
    key = _md5(token)
    iv = _md5(key + token)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(padded) + enc.finalize()


def decrypt(ciphertext: bytes, token: bytes) -> bytes:
    key = _md5(token)
    iv = _md5(key + token)
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = dec.update(ciphertext) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def build_packet(payload: bytes, token: bytes, device_id: int, stamp: int) -> bytes:
    """Costruisce un pacchetto cifrato pronto da spedire."""
    encrypted = encrypt(payload, token)
    length = HEADER_LEN + len(encrypted)
    header = struct.pack(">HHIII", MAGIC, length, 0, device_id, stamp)
    checksum = _md5(header + token + encrypted)
    return header + checksum + encrypted


def parse_packet(packet: bytes, token: bytes | None) -> tuple[dict[str, int], bytes]:
    """Restituisce (header, payload in chiaro). Verifica il checksum se c'e' payload."""
    if len(packet) < HEADER_LEN:
        raise MiioError("Pacchetto troppo corto")
    magic, length, unknown, device_id, stamp = struct.unpack(">HHIII", packet[:16])
    if magic != MAGIC:
        raise MiioError(f"Magic number errato: {magic:#x}")
    header = {"length": length, "unknown": unknown, "device_id": device_id, "stamp": stamp}
    encrypted = packet[HEADER_LEN:length]
    if not encrypted:
        return header, b""
    if token is None:
        raise MiioError("Serve il token per decifrare la risposta")
    expected = _md5(packet[:16] + token + encrypted)
    if expected != packet[16:32]:
        raise MiioError("Checksum non valido: il token e' probabilmente sbagliato")
    return header, decrypt(encrypted, token)


class MiioConnection:
    """Connessione locale a un dispositivo miIO (un comando = una richiesta UDP)."""

    def __init__(self, ip: str, token: str | bytes, timeout: float = 5.0, port: int = PORT):
        self.ip = ip
        self.port = port
        self.token = parse_token(token)
        self.timeout = timeout
        self.device_id: int | None = None
        self._device_stamp = 0
        self._stamp_at = 0.0
        self._msg_id = int(time.time()) % 10000

    def _exchange(self, data: bytes) -> bytes:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(self.timeout)
            sock.sendto(data, (self.ip, self.port))
            try:
                reply, _ = sock.recvfrom(65535)
            except socket.timeout as exc:
                raise MiioError(
                    f"Nessuna risposta da {self.ip}:{self.port} (robot spento, IP sbagliato "
                    "o non sei sulla stessa rete?)"
                ) from exc
        return reply

    def handshake(self) -> None:
        reply = self._exchange(HELLO_PACKET)
        header, _ = parse_packet(reply, None)
        self.device_id = header["device_id"]
        self._device_stamp = header["stamp"]
        self._stamp_at = time.monotonic()

    def send(self, method: str, params: Any = None) -> Any:
        """Invia un comando JSON-RPC e restituisce il campo `result` della risposta."""
        if self.device_id is None:
            self.handshake()
        self._msg_id += 1
        request = {"id": self._msg_id, "method": method, "params": params if params is not None else []}
        stamp = self._device_stamp + int(time.monotonic() - self._stamp_at) + 1
        packet = build_packet(json.dumps(request).encode(), self.token, self.device_id, stamp)
        reply = self._exchange(packet)
        _, payload = parse_packet(reply, self.token)
        # Alcuni firmware aggiungono byte nulli in coda al JSON
        message = json.loads(payload.rstrip(b"\x00").decode())
        if "error" in message:
            raise MiioError(f"Il robot ha risposto con un errore: {message['error']}")
        return message.get("result")
