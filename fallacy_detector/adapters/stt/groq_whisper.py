import io
import wave
import numpy as np
from groq import Groq
from fallacy_detector.adapters.stt.base import STTAdapter


def _to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    pcm = (audio * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class GroqWhisperAdapter(STTAdapter):
    def __init__(self, api_key: str, model: str = "whisper-large-v3-turbo", sample_rate: int = 16000):
        self._client = Groq(api_key=api_key)
        self._model = model
        self._sample_rate = sample_rate

    def transcribe(self, audio_chunk: np.ndarray) -> str:
        wav = _to_wav_bytes(audio_chunk, self._sample_rate)
        result = self._client.audio.transcriptions.create(
            file=("chunk.wav", wav, "audio/wav"),
            model=self._model,
            response_format="text",
        )
        return result.strip() if isinstance(result, str) else result.text.strip()
