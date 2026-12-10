#!/usr/bin/env python3
"""
stream_audio_sender.py — LagmaBills
Streamma in diretta l'audio catturato dal ReSpeaker 2-Mic HAT via UDP.

Da eseguire sul Raspberry Pi.

Uso:
    python3 stream_audio_sender.py [--ip 100.120.32.86] [--port 6000]

Richiede 'arecord' (pacchetto alsa-utils, già presente su Raspberry Pi OS).
Il ReSpeaker richiede esattamente 48000 Hz stereo S16_LE.
"""

import argparse
import socket
import subprocess

DEFAULT_IP   = "100.111.169.44"
DEFAULT_PORT = 6000
AUDIO_DEVICE = "plughw:CARD=seeed2micvoicec,DEV=0"
SAMPLE_RATE  = 48000
CHANNELS     = 2
CHUNK_BYTES  = 1024  # piccolo per bassa latenza, resta sotto l'MTU (niente frammentazione IP)


def main():
    parser = argparse.ArgumentParser(description="Stream audio ReSpeaker via UDP")
    parser.add_argument("--ip",   default=DEFAULT_IP,   help="IP di destinazione")
    parser.add_argument("--port", default=DEFAULT_PORT, type=int, help="Porta UDP")
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dest = (args.ip, args.port)

    cmd = [
        "arecord",
        "-D", AUDIO_DEVICE,
        "-f", "S16_LE",
        "-r", str(SAMPLE_RATE),
        "-c", str(CHANNELS),
        "-t", "raw",
    ]

    print(f"[*] Cattura da {AUDIO_DEVICE} ({SAMPLE_RATE} Hz, {CHANNELS} ch)")
    print(f"[*] Streaming UDP verso {args.ip}:{args.port}")
    print("    Ctrl+C per fermare\n")

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    try:
        while True:
            data = proc.stdout.read(CHUNK_BYTES)
            if not data:
                print("[!] arecord si è fermato inaspettatamente")
                break
            sock.sendto(data, dest)
    except KeyboardInterrupt:
        print("\n[*] Interrotto dall'utente")
    finally:
        proc.terminate()
        sock.close()


if __name__ == "__main__":
    main()