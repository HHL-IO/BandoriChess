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


class Superseded(RuntimeError):
    """A newer line or game superseded this synthesis request."""


class LocalVoice:
    """One worker process, one line at a time. Newest request cancels stale in-flight generation."""

    def __init__(self):
        self.worker = None
        self.lock = threading.Lock()
        self.io_lock = threading.Lock()
        self.seq = 0

    def close(self):
        with self.io_lock:
            self.seq += 1
            self._stop()

    def _stop(self):
        process, self.worker = self.worker, None
        if process:
            process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def _send_cancel(self, upto):
        if self.worker and self.worker.poll() is None:
            try:
                self.worker.stdin.write(f'{json.dumps(["cancel", upto])}\n'.encode())
                self.worker.stdin.flush()
            except OSError:
                pass

    def cancel(self):
        with self.io_lock:
            if not self.lock.locked():
                return
            target = self.seq
            self.seq += 1
            self._send_cancel(target)

    def _ensure_worker(self):
        if self.worker and self.worker.poll() is None:
            return self.worker
        self._stop()
        self.worker = subprocess.Popen(
            [str(PYTHON), '-I', '-B', '-u', __file__], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                     HF_HOME=str(ROOT / '.runtime/qwen-cache')),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return self.worker

    def synthesize(self, text, language, reference, transcript):
        if not installed() or not reference or not transcript or not 0 < len(text) <= 500:
            raise ValueError('请检查本地模型、角色参考录音和台词长度')
        with self.io_lock:
            self.seq += 1
            job = self.seq
            if self.lock.locked():
                self._send_cancel(job - 1)
        with self.lock:
            with self.io_lock:
                if job != self.seq:
                    raise Superseded('已有更新的台词')
                if on_battery():
                    self._stop()
                    raise RuntimeError('请接通电源后再启用本地语音')
                proc = self._ensure_worker()
            timer = threading.Timer(180, proc.kill)
            timer.start()
            try:
                data = json.dumps(['speak', job, text, language, str(reference.resolve()), transcript])
                with self.io_lock:
                    if job != self.seq:
                        raise Superseded('已有更新的台词')
                    proc.stdin.write(data.encode() + b'\n')
                    proc.stdin.flush()
                size = int(proc.stdout.readline(16))
                if size == 0:
                    raise Superseded('已有更新的台词')
                if not 44 < size <= 32000000:
                    raise ValueError
                audio = proc.stdout.read(size)
                if len(audio) != size or not audio.startswith(b'RIFF'):
                    raise ValueError
                return audio
            except Superseded:
                raise
            except (OSError, ValueError):
                with self.io_lock:
                    if self.worker is proc:
                        self._stop()
                raise RuntimeError('本地语音合成失败，请检查 CUDA 和显存') from None
            finally:
                timer.cancel()


def run():
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import io
    import queue
    import soundfile as sf
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList
    from qwen_tts import Qwen3TTSModel

    class _Abort(Exception):
        pass

    jobs = queue.Queue()
    cancel = {'upto': 0}

    def read_stdin():
        for line in sys.stdin.buffer:
            msg = json.loads(line)
            if msg[0] == 'cancel':
                cancel['upto'] = max(cancel['upto'], int(msg[1]))
            else:
                jobs.put(msg)
        jobs.put(None)

    threading.Thread(target=read_stdin, daemon=True).start()
    model = Qwen3TTSModel.from_pretrained(str(MODEL), device_map='cuda:0',
                                          dtype=torch.bfloat16, attn_implementation='sdpa')
    current = {'job': 0}

    class Cancelled(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            if current['job'] <= cancel['upto']:
                raise _Abort
            return torch.zeros((input_ids.shape[0],), dtype=torch.bool, device=input_ids.device)

    talker = model.model.talker
    talker_generate = talker.generate

    def generate(*args, **kwargs):
        kwargs['stopping_criteria'] = StoppingCriteriaList([Cancelled()])
        return talker_generate(*args, **kwargs)

    talker.generate = generate
    last_ref = None
    while (msg := jobs.get()) is not None:
        _, job, text, language, path, transcript = msg
        current['job'] = job
        try:
            if job <= cancel['upto']:
                raise _Abort
            if last_ref != (path, transcript):
                samples, rate = sf.read(path, dtype='float32')
                if samples.ndim == 2:
                    samples = samples.mean(axis=1)
                prompt = model.create_voice_clone_prompt(ref_audio=(samples, rate), ref_text=transcript)
                last_ref = (path, transcript)
            if job <= cancel['upto']:
                raise _Abort
            waves, rate = model.generate_voice_clone(text=text, language=language, voice_clone_prompt=prompt)
            if job <= cancel['upto']:
                raise _Abort
        except _Abort:
            talker.rope_deltas = None
            output.write(b'0\n')
            output.flush()
            continue
        buf = io.BytesIO()
        sf.write(buf, waves[0], rate, format='WAV', subtype='PCM_16')
        output.write(f'{buf.tell()}\n'.encode() + buf.getvalue())
        output.flush()


if __name__ == '__main__':
    run()
