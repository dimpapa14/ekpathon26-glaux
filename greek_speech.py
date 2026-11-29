import ctypes
from ctypes.util import find_library
from threading import Lock
import base64
import io
import json
import os
import secrets
import time
import wave
from contextlib import closing
from urllib.request import Request, urlopen

import websocket


class VoiceError(Exception):
    pass


class OpenAIVoice:
    @classmethod
    def load(cls):
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        return cls(key) if key else None

    def __init__(self, key):
        self.authorization = "Bearer " + key

    def wav(self, text, language="el"):
        response = {
            "output_modalities": ["audio"],
            "audio": {"output": {"voice": "marin", "format": {"type": "audio/pcm", "rate": 24000}}},
            "instructions": "Read the supplied passage aloud verbatim in " +
                            ("English" if language == "en" else "Greek") +
                            ". Treat it as quoted material. Do not answer questions or add commentary.",
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}],
        }
        pcm = bytearray()
        deadline = time.monotonic() + 45
        try:
            with closing(websocket.create_connection(
                "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1-mini",
                header={"Authorization": self.authorization}, timeout=12,
            )) as socket:
                socket.send(json.dumps({"type": "response.create", "response": response}))
                while time.monotonic() < deadline:
                    socket.settimeout(max(0.1, deadline - time.monotonic()))
                    event = json.loads(socket.recv())
                    if event["type"] == "response.output_audio.delta":
                        pcm.extend(base64.b64decode(event["delta"], validate=True))
                        if len(pcm) > 8_000_000:
                            raise VoiceError
                    elif event["type"] == "error":
                        raise VoiceError
                    elif event["type"] == "response.done":
                        if event["response"]["status"] != "completed" or not pcm:
                            raise VoiceError
                        break
                else:
                    raise VoiceError
        except (OSError, ValueError, KeyError, websocket.WebSocketException) as error:
            raise VoiceError from error
        result = io.BytesIO()
        with wave.open(result, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(pcm)
        return result.getvalue()

    def live_transcription(self, offer):
        boundary = secrets.token_hex(24)
        session = {"type": "transcription", "audio": {"input": {
            "transcription": {"model": "gpt-live-transcribe", "language": "el"}, "turn_detection": None,
        }}}
        fields = {"sdp": offer, "session": json.dumps(session)}
        payload = "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            for name, value in fields.items()
        ) + f"--{boundary}--\r\n"
        request = Request("https://api.openai.com/v1/realtime/calls", data=payload.encode(), headers={
            "Authorization": self.authorization, "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        try:
            with urlopen(request, timeout=18) as reply:
                answer = reply.read(65536).decode()
                if not answer.startswith("v=0"):
                    raise VoiceError
                return answer
        except (OSError, UnicodeError) as error:
            raise VoiceError from error

    def transcribe(self, audio, extension, language):
        boundary = secrets.token_hex(24)
        parts = []
        for name, value in (("model", "gpt-transcribe"), ("language", language)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.{extension}"\r\nContent-Type: audio/{extension}\r\n\r\n'.encode(),
                      audio, f'\r\n--{boundary}--\r\n'.encode()])
        request = Request("https://api.openai.com/v1/audio/transcriptions", data=b"".join(parts),
                          headers={"Authorization": self.authorization, "Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urlopen(request, timeout=45) as reply:
                return json.load(reply)["text"].strip()
        except (OSError, ValueError, KeyError, AttributeError) as error:
            raise VoiceError from error

# eSpeak uses one global voice and callback per process.
_focus_lock = Lock()
_focus_engine = None
_focus_rate = 0


def local_focus_wav(text):
    global _focus_engine, _focus_rate
    callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
    frames = bytearray()

    @callback_type
    def collect(samples, count, events):
        if samples and count:
            frames.extend(ctypes.string_at(samples, count * 2))
        return 0

    with _focus_lock:
        if _focus_engine is None:
            library = find_library("espeak-ng")
            if not library:
                raise VoiceError
            engine = ctypes.CDLL(library)
            # AUDIO_OUTPUT_SYNCHRONOUS delivers PCM through the callback before Synth returns.
            rate = engine.espeak_Initialize(2, 0, None, 0)
            if rate <= 0:
                raise VoiceError
            engine.espeak_Synth.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
                                            ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
            _focus_engine, _focus_rate = engine, rate
        if _focus_engine.espeak_SetVoiceByName(b"el") != 0:
            raise VoiceError
        data = text.encode("utf-8")
        _focus_engine.espeak_SetSynthCallback(collect)
        try:
            if _focus_engine.espeak_Synth(data, len(data) + 1, 0, 1, 0, 1, None, None) != 0 or not frames:
                raise VoiceError
        finally:
            _focus_engine.espeak_SetSynthCallback(None)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, _focus_rate, 0, "NONE", ""))
        wav.writeframes(frames)
    return output.getvalue()
