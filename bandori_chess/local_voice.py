"""Private Qwen runtime. The web process never imports torch."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'private/Qwen3-TTS-12Hz-0.6B-Base'
ENV = ROOT / '.runtime/qwen-env'
PYTHON = ENV / 'Scripts/python.exe'


def installed():
    return all(p.is_file() for p in (PYTHON, MODEL / 'model.safetensors',
               MODEL / 'speech_tokenizer/model.safetensors', ENV / 'Lib/site-packages/qwen_tts/__init__.py'))


class Superseded(RuntimeError):
    """A newer line or game superseded this synthesis request."""


class LocalVoice:
    """One worker process, one line at a time. Newest request cancels stale in-flight generation."""

    def __init__(self, cache_dir: Path | None = None):
        self.worker = None
        self.cache_dir = cache_dir
        self.lock = threading.Lock()
        self.io_lock = threading.Lock()
        self.seq = 0
        self._writes_since_prune = 0

    def prune_cache(self, *, max_files: int = 160, max_age_sec: int = 14 * 24 * 3600) -> None:
        if not self.cache_dir or not self.cache_dir.is_dir():
            return
        try:
            files = [p for p in self.cache_dir.iterdir() if p.suffix.lower() in ('.bin', '.wav') and p.is_file()]
        except OSError:
            return
        now = time.time()
        keep = []
        for p in files:
            try:
                mtime = p.stat().st_mtime
            except OSError:
                continue
            if now - mtime > max_age_sec:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            keep.append((mtime, p))
        keep.sort(reverse=True)
        for _mtime, p in keep[max_files:]:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    def close(self):
        with self.io_lock:
            self.seq += 1
            self._stop()

    def _stop(self):
        process, self.worker = self.worker, None
        if process:
            if os.name == 'nt':
                try:
                    subprocess.run(
                        ['taskkill', '/F', '/T', '/PID', str(process.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                        timeout=5,
                    )
                except Exception:
                    pass
            try:
                process.kill()
            except OSError:
                pass
            try:
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass
            for stream in (process.stdin, process.stdout):
                if stream:
                    try:
                        stream.close()
                    except OSError:
                        pass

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
        log_file = None
        stderr_target = subprocess.DEVNULL
        if self.cache_dir and self.cache_dir.parent.is_dir():
            try:
                log_file = open(self.cache_dir.parent / 'local_voice.log', 'wb')
                stderr_target = log_file
            except OSError:
                log_file = None
                stderr_target = subprocess.DEVNULL
        try:
            self.worker = subprocess.Popen(
                [str(PYTHON), '-I', '-B', '-u', __file__], cwd=ROOT,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr_target,
                env=dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                         HF_HOME=str(ROOT / '.runtime/qwen-cache')),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            if log_file is not None:
                log_file.close()
        return self.worker

    def warmup(self, reference: Path | None = None, transcript: str = "",
               language: str = "Japanese", *, timeout: int = 300) -> None:
        if not installed():
            raise ValueError('本地语音模型或运行环境尚未安装')
        with self.lock:
            with self.io_lock:
                proc = self._ensure_worker()
            timer = threading.Timer(timeout, proc.kill)
            timer.start()
            try:
                ref_path = str(reference.resolve()) if reference else ''
                lang = 'Chinese' if language == 'Chinese' else 'Japanese'
                data = json.dumps(['warmup', ref_path, str(transcript or ''), lang])
                with self.io_lock:
                    proc.stdin.write(data.encode() + b'\n')
                    proc.stdin.flush()
                line = proc.stdout.readline(32)
                if line != b'READY\n':
                    raise ValueError
            except (OSError, ValueError):
                with self.io_lock:
                    if self.worker is proc:
                        self._stop()
                raise RuntimeError('本地语音模型加载失败，请检查 CUDA 和显存') from None
            finally:
                timer.cancel()

    def _cache_path(self, text: str, language: str, reference: Path, transcript: str) -> Path | None:
        if not self.cache_dir:
            return None
        raw = f"qwen3-0.6b|{reference.name}|{language}|{transcript}|{text}"
        digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]
        return self.cache_dir / f"{digest}.wav"

    def synthesize(self, text, language, reference, transcript, *, timing: dict | None = None):
        if not installed() or not reference or not transcript or not 0 < len(text) <= 500:
            raise ValueError('请检查本地模型、角色参考录音和台词长度')
        cache_file = self._cache_path(text, language, reference, transcript)
        if cache_file and cache_file.is_file():
            try:
                cached = cache_file.read_bytes()
                if len(cached) > 44 and cached.startswith(b'RIFF'):
                    if timing is not None:
                        timing['source'] = 'cache'
                    return cached
            except OSError:
                pass
        with self.io_lock:
            self.seq += 1
            job = self.seq
            if self.lock.locked():
                self._send_cancel(job - 1)
        with self.lock:
            with self.io_lock:
                if job != self.seq:
                    raise Superseded('已有更新的台词')
                proc = self._ensure_worker()
            timer = threading.Timer(240, proc.kill)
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
                if cache_file:
                    try:
                        cache_file.parent.mkdir(parents=True, exist_ok=True)
                        tmp = cache_file.with_suffix('.tmp')
                        tmp.write_bytes(audio)
                        tmp.replace(cache_file)
                        self._writes_since_prune += 1
                        if self._writes_since_prune == 1 or self._writes_since_prune % 16 == 0:
                            self.prune_cache()
                    except OSError:
                        pass
                if timing is not None:
                    timing['source'] = 'local'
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


def _install_fast_kernels(model, torch):
    """Capture the fixed 15-step code_predictor into a single unpadded CUDA graph and
    trim unused 28-layer intermediate hidden-state tuples on talker decode (>2x speedup)."""
    from types import SimpleNamespace
    from transformers.cache_utils import Cache

    talker = model.model.talker
    cp = talker.code_predictor
    inner = cp.model
    proj = cp.small_to_mtp_projection
    embeds = inner.get_input_embeddings()
    heads = cp.lm_head
    cfg = cp.config
    n_steps = cfg.num_code_groups - 1
    head_dim = getattr(cfg, 'head_dim', cfg.hidden_size // cfg.num_attention_heads)
    dev = next(cp.parameters()).device
    dt = next(cp.parameters()).dtype

    class FixedStepCache(Cache):
        def __init__(self):
            super().__init__(layers=[])
            self.k = [torch.empty((1, cfg.num_key_value_heads, n_steps + 2, head_dim), device=dev, dtype=dt)
                      for _ in range(cfg.num_hidden_layers)]
            self.v = [torch.empty((1, cfg.num_key_value_heads, n_steps + 2, head_dim), device=dev, dtype=dt)
                      for _ in range(cfg.num_hidden_layers)]
            self.start = self.end = 0

        def set_step(self, start, end):
            self.start, self.end = start, end

        def get_seq_length(self, layer_idx=0):
            return self.start

        def update(self, key_states, value_states, layer_idx, cache_kwargs=None):
            self.k[layer_idx][:, :, self.start:self.end].copy_(key_states)
            self.v[layer_idx][:, :, self.start:self.end].copy_(value_states)
            return self.k[layer_idx][:, :, :self.end], self.v[layer_idx][:, :, :self.end]

    cache = FixedStepCache()
    no_mask = {'full_attention': None, 'sliding_attention': None}
    pos_prefill = torch.arange(0, 2, device=dev)
    pos_steps = [torch.tensor([i + 2], device=dev) for i in range(n_steps - 1)]
    graphs = {}

    def sample_tok(logits, do_sample, top_k, top_p, temperature):
        if not do_sample:
            return logits.argmax(dim=-1, keepdim=True)
        scores = logits.float()
        if temperature and temperature != 1.0:
            scores = scores / temperature
        if top_k and 0 < top_k < scores.shape[-1]:
            kth = torch.topk(scores, top_k, dim=-1).values[..., -1, None]
            scores = scores.masked_fill(scores < kth, float('-inf'))
        if top_p and 0.0 < top_p < 1.0:
            sl, si = torch.sort(scores, descending=True, dim=-1)
            ps = torch.softmax(sl, dim=-1)
            sl = sl.masked_fill(ps.cumsum(dim=-1) - ps >= top_p, float('-inf'))
            scores = torch.zeros_like(scores).scatter_(-1, si, sl)
        return torch.multinomial(torch.softmax(scores, dim=-1), num_samples=1)

    def run_once(inp, do_sample, top_k, top_p, temperature):
        cache.set_step(0, 2)
        out = inner(inputs_embeds=proj(inp), attention_mask=no_mask, past_key_values=cache,
                    use_cache=True, cache_position=pos_prefill)
        tok = sample_tok(heads[0](out.last_hidden_state[:, -1, :]), do_sample, top_k, top_p, temperature)
        tokens = [tok]
        for s in range(1, n_steps):
            cache.set_step(s + 1, s + 2)
            out = inner(inputs_embeds=proj(embeds[s - 1](tok)), attention_mask=no_mask, past_key_values=cache,
                        use_cache=True, cache_position=pos_steps[s - 1])
            tok = sample_tok(heads[s](out.last_hidden_state[:, -1, :]), do_sample, top_k, top_p, temperature)
            tokens.append(tok)
        return torch.cat(tokens, dim=-1)

    @torch.inference_mode()
    def fast_cp(inputs_embeds, max_new_tokens=None, do_sample=True, top_p=1.0, top_k=50, temperature=0.9, **kwargs):
        if inputs_embeds.shape[0] != 1 or (max_new_tokens is not None and max_new_tokens != n_steps):
            return SimpleNamespace(sequences=run_once(inputs_embeds, do_sample, top_k, top_p, temperature))
        key = (bool(do_sample), int(top_k or 0), float(top_p if top_p is not None else 1.0), float(temperature or 1.0))
        entry = graphs.get(key)
        if entry is None:
            s_in = inputs_embeds.clone()
            stream = torch.cuda.Stream()
            stream.wait_stream(torch.cuda.current_stream())
            with torch.cuda.stream(stream):
                for _ in range(2):
                    run_once(s_in, *key)
            torch.cuda.current_stream().wait_stream(stream)
            graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(graph):
                s_out = run_once(s_in, *key)
            entry = graphs[key] = (graph, s_in, s_out)
        graph, s_in, s_out = entry
        s_in.copy_(inputs_embeds)
        graph.replay()
        return SimpleNamespace(sequences=s_out.clone())

    orig_tm_fwd = talker.model.forward

    def slim_tm_fwd(*args, **kwargs):
        want_hs = kwargs.get('output_hidden_states', False)
        if want_hs:
            kwargs['output_hidden_states'] = False
        out = orig_tm_fwd(*args, **kwargs)
        if want_hs:
            out.hidden_states = (out.last_hidden_state,)
        return out

    cp.generate = fast_cp
    talker.model.forward = slim_tm_fwd


def run():
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    import io
    import queue
    import soundfile as sf
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList
    from qwen_tts import Qwen3TTSModel

    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True

    class _Abort(Exception):
        pass

    jobs = queue.Queue()
    cancel = {'upto': 0}

    def read_stdin():
        try:
            for line in sys.stdin.buffer:
                msg = json.loads(line)
                if msg[0] == 'cancel':
                    cancel['upto'] = max(cancel['upto'], int(msg[1]))
                else:
                    jobs.put(msg)
        finally:
            cancel['upto'] = 1 << 60
            jobs.put(None)

    threading.Thread(target=read_stdin, daemon=True).start()
    model = Qwen3TTSModel.from_pretrained(str(MODEL), device_map='cuda:0',
                                          dtype=torch.bfloat16, attn_implementation='sdpa')
    _install_fast_kernels(model, torch)
    current = {'job': 0}

    class Cancelled(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            job_id = current['job']
            if (job_id > 0 and job_id <= cancel['upto']) or (job_id == 0 and cancel['upto'] >= (1 << 59)):
                raise _Abort
            return torch.zeros((input_ids.shape[0],), dtype=torch.bool, device=input_ids.device)

    talker = model.model.talker
    talker_generate = talker.generate

    def generate(*args, **kwargs):
        kwargs['stopping_criteria'] = StoppingCriteriaList([Cancelled()])
        return talker_generate(*args, **kwargs)

    talker.generate = generate
    last_ref = None
    prompt = None
    while (msg := jobs.get()) is not None:
        if msg[0] == 'warmup':
            _, path, transcript, language = msg
            current['job'] = 0
            talker.rope_deltas = None
            t0 = time.monotonic()
            try:
                if path and transcript and Path(path).is_file():
                    if last_ref != (path, transcript):
                        samples, rate = sf.read(path, dtype='float32')
                        if samples.ndim == 2:
                            samples = samples.mean(axis=1)
                        prompt = model.create_voice_clone_prompt(ref_audio=(samples, rate), ref_text=transcript)
                        last_ref = (path, transcript)
                    lang = 'Chinese' if language == 'Chinese' else 'Japanese'
                    with torch.inference_mode():
                        model.generate_voice_clone(
                            text='嗯。' if lang == 'Chinese' else 'はい。',
                            language=lang,
                            voice_clone_prompt=prompt,
                            max_new_tokens=4,
                        )
                print(f'[local_voice] warmup ready in {time.monotonic() - t0:.2f}s', file=sys.stderr, flush=True)
            except Exception as exc:
                print(f'[local_voice] warmup error {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
            finally:
                talker.rope_deltas = None
            output.write(b'READY\n')
            output.flush()
            continue
        _, job, text, language, path, transcript = msg
        current['job'] = job
        t0 = time.monotonic()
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
            talker.rope_deltas = None
            max_tokens = min(480, max(96, len(text) * 5 + 60))
            with torch.inference_mode():
                waves, rate = model.generate_voice_clone(
                    text=text,
                    language=language,
                    voice_clone_prompt=prompt,
                    max_new_tokens=max_tokens,
                )
            if job <= cancel['upto']:
                raise _Abort
        except _Abort:
            talker.rope_deltas = None
            print(f'[local_voice] job={job} chars={len(text)} aborted time={time.monotonic() - t0:.2f}s', file=sys.stderr, flush=True)
            output.write(b'0\n')
            output.flush()
            continue
        finally:
            talker.rope_deltas = None
        wav_dur = (len(waves[0]) / rate) if rate else 0.0
        print(f'[local_voice] job={job} chars={len(text)} wav={wav_dur:.2f}s time={time.monotonic() - t0:.2f}s', file=sys.stderr, flush=True)
        buf = io.BytesIO()
        sf.write(buf, waves[0], rate, format='WAV', subtype='PCM_16')
        output.write(f'{buf.tell()}\n'.encode() + buf.getvalue())
        output.flush()


if __name__ == '__main__':
    run()
