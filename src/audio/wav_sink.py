# translates np array to wav file
import wave

import numpy as np

from src.config import SAMPLE_RATE


class WavSink:
    def __init__(self, path: str):
        self._wav = wave.open(path, "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(SAMPLE_RATE)
        self.frames_written = 0

    def write(self, frame: np.ndarray) -> None:
        pcm = np.asarray(frame)
        if pcm.dtype != np.int16:
            raise TypeError(f"frame must be int16, got {pcm.dtype}")
        self._wav.writeframes(pcm.astype("<i2").tobytes())
        self.frames_written += 1

    def close(self) -> None:
        self._wav.close()                 # the WAV header is only finalised here

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


if __name__ == "__main__":
    # writes one second of a 440 Hz tone, to check the output plays
    t = np.arange(SAMPLE_RATE) / SAMPLE_RATE
    tone = (8000 * np.sin(2 * np.pi * 440 * t)).astype(np.int16)
    with WavSink("tone_test.wav") as sink:
        for i in range(0, len(tone), 160):
            sink.write(tone[i:i + 160])
    print(f"wrote tone_test.wav ({sink.frames_written} frames)")