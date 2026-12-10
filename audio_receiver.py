#!/usr/bin/env python3
"""
stream_audio_receiver.py — LagmaBills
Riceve lo stream UDP generato da stream_audio_sender.py e lo riproduce
in tempo reale. Funziona su qualunque OS (Windows/Linux/Mac).

Da eseguire sulla macchina di destinazione (IP a cui punta il sender).

Dipendenze:
    pip install sounddevice numpy

Uso:
    python3 stream_audio_receiver.py [--port 6000]
"""

import argparse
import queue
import socket

import numpy as np
import sounddevice as sd

DEFAULT_PORT = 6000
SAMPLE_RATE  = 48000
CHANNELS     = 2
CHUNK_BYTES  = 1024  # deve combaciare con CHUNK_BYTES del sender

audio_q = queue.Queue(maxsize=200)


def callback(outdata, frames, time_info, status):
    try:
        data = audio_q.get_nowait()
    except queue.Empty:
        outdata.fill(0)  # nessun dato pronto: riproduci silenzio invece di bloccare
        return
    outdata[:] = data.reshape(outdata.shape)


def main():
    parser = argparse.ArgumentParser(description="Ricevi e riproduci stream audio UDP")
    parser.add_argument("--port", default=DEFAULT_PORT, type=int, help="Porta UDP di ascolto")
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.port))

    frames_per_chunk = CHUNK_BYTES // (2 * CHANNELS)  # 2 byte/campione (S16_LE)

    print(f"[*] In ascolto su UDP:{args.port}")
    print(f"[*] Riproduzione a {SAMPLE_RATE} Hz, {CHANNELS} canali")
    print("    Ctrl+C per fermare\n")

    stream = sd.OutputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="int16",
        blocksize=frames_per_chunk,
        callback=callback,
    )
    stream.start()

    try:
        while True:
            data, _ = sock.recvfrom(CHUNK_BYTES * 2)
            samples = np.frombuffer(data, dtype=np.int16)
            if len(samples) == frames_per_chunk * CHANNELS:
                audio_q.put(samples)
    except KeyboardInterrupt:
        print("\n[*] Interrotto dall'utente")
    finally:
        stream.stop()
        stream.close()
        sock.close()


if __name__ == "__main__":
    main()