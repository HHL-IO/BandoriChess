"""Private Qwen runtime. The web process never imports torch."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'private/Qwen3-TTS-12Hz-0.6B-Base'
ENV = ROOT / '.runtime/qwen-env'
PYTHON = ENV / 'Scripts/python.exe'


def installed():
    return all(p.is_file() for p in (PYTHON, MODEL / 'model.safetensors',
               MODEL / 'speech_tokenizer/model.safetensors', ENV / 'Lib/site-packages/qwen_tts/__init__.py'))


def on_battery():
    if os.name != 'nt':
        return False
    status = (ctypes.c_ubyte * 12)()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(status) and status[0] == 0)


class LocalVoice:
    def __init__(self):
        self.worker = None
        self.lock = threading.Lock()

    def close(self):
        with self.lock:
            self._stop()

    def _stop(self):
        process, self.worker = self.worker, None
        if process:
            process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def synthesize(self, text, language, reference, transcript):
        if not installed() or not reference or not transcript or not 0 < len(text) <= 500:
            raise ValueError('请检查本地模型、角色参考录音和台词长度')
        with self.lock:
            if on_battery():
                self._stop()
                raise RuntimeError('请接通电源后再启用本地语音')
            if not self.worker or self.worker.poll() is not None:
                self._stop()
                self.worker = subprocess.Popen(
                    [str(PYTHON), '-I', '-B', '-u', __file__], cwd=ROOT,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                             HF_HOME=str(ROOT / '.runtime/qwen-cache')),
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            proc = self.worker
            timer = threading.Timer(180, proc.kill)
            timer.start()
            try:
                data = json.dumps([text, language, str(reference.resolve()), transcript])
                proc.stdin.write(data.encode() + b'\n')
                proc.stdin.flush()
                size = int(proc.stdout.readline(16))
                if not 44 < size <= 32000000:
                    raise ValueError
                audio = proc.stdout.read(size)
                if len(audio) != size or not audio.startswith(b'RIFF'):
                    raise ValueError
                return audio
            except (OSError, ValueError):
                self._stop()
                raise RuntimeError('本地语音合成失败，请检查 CUDA 和显存') from None
            finally:
                timer.cancel()


def run():
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import io
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    model = Qwen3TTSModel.from_pretrained(str(MODEL), device_map='cuda:0',
                                          dtype=torch.bfloat16, attn_implementation='sdpa')
    last_ref = None
    for line in sys.stdin.buffer:
        text, language, path, transcript = json.loads(line)
        if last_ref != (path, transcript):
            samples, rate = sf.read(path, dtype='float32')
            if samples.ndim == 2:
                samples = samples.mean(axis=1)
            prompt = model.create_voice_clone_prompt(ref_audio=(samples, rate), ref_text=transcript)
            last_ref = (path, transcript)
        waves, rate = model.generate_voice_clone(text=text, language=language, voice_clone_prompt=prompt)
        buf = io.BytesIO()
        sf.write(buf, waves[0], rate, format='WAV', subtype='PCM_16')
        output.write(f'{buf.tell()}\n'.encode() + buf.getvalue())
        output.flush()


if __name__ == '__main__':
    run()
