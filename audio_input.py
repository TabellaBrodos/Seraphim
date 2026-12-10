"""Riceve lo stream UDP del microfono (ReSpeaker sul Raspberry) e lo trascrive con Whisper.

Lo sender sul Pi manda pacchetti audio grezzi: PCM int16, 48000 Hz, stereo, senza intestazioni.
Qui li raccolgo, li converto in 16 kHz mono (quello che vuole Whisper) e li trascrivo.

Quando una registrazione è finita:
  - lo stream si ferma (nessun pacchetto per `end_silence` secondi), oppure
  - dopo aver sentito parlare, c'è silenzio per `end_silence` secondi (sender sempre acceso), oppure
  - si superano `max_seconds`.
"""

import math
import socket
import threading
import time

import numpy as np

OUT_RATE = 16000

# Frasi inventate che Whisper tende a produrre sul rumore/silenzio
_ALLUCINAZIONI = ("amara.org", "sottotitoli creati dalla comunità")


class VoiceInput:
    def __init__(
        self,
        on_text,
        on_start=None,
        host="0.0.0.0",
        port=6000,
        model_size="small",
        device="cuda",
        compute_type="int8_float16",
        language="it",
        in_rate=48000,      # deve combaciare con SAMPLE_RATE dello sender
        channels=2,         # deve combaciare con CHANNELS dello sender
        end_silence=1.0,    # secondi di silenzio/assenza pacchetti che chiudono la frase
        speech_rms=0.015,   # sotto questa energia (0..1) il pacchetto è considerato silenzio
        max_seconds=30,
        min_seconds=0.4,
    ):
        self.on_text = on_text
        self.on_start = on_start
        self.host = host
        self.port = port
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.in_rate = in_rate
        self.channels = channels
        self.end_silence = end_silence
        self.speech_rms = speech_rms
        self.max_seconds = max_seconds
        self.min_samples = int(min_seconds * OUT_RATE)

        self._model = None
        self._model_lock = threading.Lock()
        self._closed = threading.Event()
        self._srv = None

        # Il modello si carica in background, come Kokoro: non ritarda l'avvio
        threading.Thread(target=self._load_model, daemon=True).start()
        threading.Thread(target=self._serve, daemon=True).start()

    # ---------- API pubblica ----------

    def close(self):
        self._closed.set()
        if self._srv:
            try:
                self._srv.close()
            except OSError:
                pass

    # ---------- modello ----------

    def _load_model(self):
        try:
            import scipy.signal  # noqa: F401  (lo carico ora: alla prima frase costerebbe ~1 s)
        except ImportError:
            pass
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            print("[Whisper]: manca faster-whisper (pip install faster-whisper). Voce in ingresso disattivata.")
            return

        silenzio = np.zeros(OUT_RATE, dtype=np.float32)
        try:
            model = WhisperModel(
                self.model_size, device=self.device, compute_type=self.compute_type
            )
            # Il warm-up forza il caricamento delle librerie CUDA: se mancano, l'errore esce qui
            list(model.transcribe(silenzio, language=self.language)[0])
            print(f"[Whisper]: '{self.model_size}' pronto su {self.device}.")
        except Exception as exc:
            print(f"[Whisper]: {self.device} non disponibile ({exc}). Passo alla CPU.")
            try:
                model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
                print(f"[Whisper]: '{self.model_size}' pronto su cpu.")
            except Exception as exc2:
                print(f"[Whisper]: impossibile caricare il modello ({exc2}).")
                return
        self._model = model

    # ---------- audio ----------

    def _to_mono_16k(self, pcm):
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if self.channels > 1:
            a = a.reshape(-1, self.channels).mean(axis=1)
        if self.in_rate != OUT_RATE:
            try:
                from scipy.signal import resample_poly

                g = math.gcd(OUT_RATE, self.in_rate)
                a = resample_poly(a, OUT_RATE // g, self.in_rate // g).astype(np.float32)
            except ImportError:
                if self.in_rate % OUT_RATE == 0:
                    r = self.in_rate // OUT_RATE
                    a = a[: len(a) // r * r].reshape(-1, r).mean(axis=1)
                else:
                    n = int(len(a) * OUT_RATE / self.in_rate)
                    a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
                a = a.astype(np.float32)
        # Il microfono del ReSpeaker è basso: porto il picco a un livello decente
        peak = float(np.abs(a).max()) if len(a) else 0.0
        if 0.005 < peak < 0.5:
            a = a * min(0.5 / peak, 10.0)
        return a

    def _transcribe(self, audio):
        if self._model is None:
            print("[Whisper]: modello non ancora pronto, registrazione scartata.")
            return ""
        if len(audio) < self.min_samples:
            return ""
        with self._model_lock:
            segments, _ = self._model.transcribe(
                audio,
                language=self.language,
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
        if any(a in text.lower() for a in _ALLUCINAZIONI):
            return ""
        return text

    def _process(self, pcm, had_speech):
        try:
            audio = self._to_mono_16k(pcm)
            text = self._transcribe(audio)
        except Exception as exc:
            print(f"[Whisper]: errore di trascrizione: {exc}")
            return
        if text:
            self.on_text(text)
        elif had_speech:
            print("[Voce]: non ho capito niente (silenzio o rumore).")

    # ---------- rete ----------

    def _serve(self):
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            srv.bind((self.host, self.port))
            srv.settimeout(0.2)
            self._srv = srv
        except OSError as exc:
            print(f"[Voce]: impossibile ascoltare sulla porta UDP {self.port} ({exc}).")
            return

        print(f"[Voce]: in ascolto sulla porta UDP {self.port}.")
        frame_bytes = 2 * self.channels
        chunks = []
        recording = False
        had_speech = False
        started = last_pkt = 0.0
        quiet_since = None

        while not self._closed.is_set():
            try:
                data, _ = srv.recvfrom(65535)
            except socket.timeout:
                data = None
            except OSError:
                break
            now = time.monotonic()

            if data:
                data = data[: len(data) // frame_bytes * frame_bytes]
            if data:
                if not recording:
                    recording, chunks = True, []
                    had_speech, quiet_since = False, None
                    started = now
                    if self.on_start:
                        try:
                            self.on_start()
                        except Exception as exc:
                            print(f"[Voce]: errore in on_start: {exc}")
                chunks.append(data)
                last_pkt = now
                samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
                if float(np.sqrt(np.mean(samples * samples))) >= self.speech_rms:
                    had_speech, quiet_since = True, None
                elif quiet_since is None:
                    quiet_since = now

            if recording:
                finita = (
                    now - last_pkt > self.end_silence  # lo stream si è fermato
                    or (had_speech and quiet_since is not None
                        and now - quiet_since >= self.end_silence)
                    or now - started > self.max_seconds
                )
                if finita:
                    pcm = b"".join(chunks)
                    chunks, recording = [], False
                    threading.Thread(
                        target=self._process, args=(pcm, had_speech), daemon=True
                    ).start()
