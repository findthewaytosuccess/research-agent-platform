"""Start/status/stop this project's loopback-only vLLM service on the GPU host."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['start', 'status', 'stop'])
    p.add_argument('--root', default='/data/researchagent')
    p.add_argument('--model', default='/data/researchagent/models/Qwen3.8-27B-INT8-W8A16-MTP')
    p.add_argument('--quantization', default='compressed-tensors')
    p.add_argument('--tp', type=int, default=2)
    p.add_argument('--pp', type=int, default=1)
    p.add_argument('--dp', type=int, default=2, help='Replicas with vLLM internal load balancing')
    p.add_argument('--gpus', default='0,1,2,3')
    p.add_argument('--context', type=int, default=16384)
    p.add_argument('--port', type=int, default=8000)
    p.add_argument('--max-seqs', type=int, default=32, help='Active sequences per DP engine')
    p.add_argument('--batch-tokens', type=int, default=4096)
    p.add_argument('--memory-utilization', type=float, default=0.88)
    p.add_argument('--dtype', choices=['half', 'bfloat16'], default='half')
    p.add_argument('--eager', action='store_true', help='Disable CUDA graphs for debugging')
    args = p.parse_args()
    if args.action == 'start':
        gpu_ids = args.gpus.split(',')
        if len(set(gpu_ids)) != len(gpu_ids) or any(not x.isdigit() for x in gpu_ids):
            p.error('gpus must be distinct comma-separated integer IDs')
        if args.tp * args.pp * args.dp != len(gpu_ids):
            p.error('tp * pp * dp must equal the visible GPU count')
        if min(args.tp, args.pp, args.dp, args.max_seqs, args.batch_tokens) < 1:
            p.error('Parallelism and scheduling limits must be positive')
        if not 0.1 <= args.memory_utilization <= 0.95:
            p.error('memory utilization must be in [0.1, 0.95]')
    root = Path(args.root)
    folder = root / 'logs/vllm-20261112'
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / 'service.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    pid = state.get('pid')
    try:
        cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().decode().split('\0') if pid else []
    except FileNotFoundError:
        cmdline = []
    owned = ('vllm.entrypoints.openai.api_server' in cmdline and 'research-qwen27b' in cmdline
             and str(root / 'venv-vllm/bin/python') in cmdline)
    if args.action == 'status':
        print(json.dumps({'process_running': owned, **state}, indent=2))
        return
    if args.action == 'stop':
        if owned:
            os.killpg(pid, signal.SIGTERM)
            print('Sent SIGTERM to project-owned service process group', pid)
            for _ in range(60):
                try:
                    current = Path(f'/proc/{pid}/cmdline').read_bytes()
                except FileNotFoundError:
                    current = b''
                if not current:
                    print('Service process exited')
                    break
                time.sleep(0.5)
            else:
                raise SystemExit('Shutdown is still in progress; wait before restarting')
        else:
            print('No matching project-owned running service')
        return
    if owned:
        raise RuntimeError('Project service is already running')
    with socket.socket() as check:
        if check.connect_ex(('127.0.0.1', args.port)) == 0:
            raise RuntimeError('Port already occupied; refusing to replace another service')
    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
    log_path = folder / f'server-{stamp}.log'
    command = [str(root / 'venv-vllm/bin/python'), '-m', 'vllm.entrypoints.openai.api_server',
               '--model', args.model, '--host', '127.0.0.1', '--port', str(args.port),
               '--served-model-name', 'research-qwen27b', '--dtype', args.dtype,
               '--quantization', args.quantization, '--tensor-parallel-size', str(args.tp),
               '--pipeline-parallel-size', str(args.pp), '--distributed-executor-backend', 'mp',
               '--disable-custom-all-reduce',
               '--max-model-len', str(args.context), '--max-num-seqs', str(args.max_seqs),
               '--max-num-batched-tokens', str(args.batch_tokens), '--gpu-memory-utilization', str(args.memory_utilization),
               '--language-model-only', '--no-enable-prefix-caching',
               '--default-chat-template-kwargs', '{"enable_thinking":false}']
    if args.eager:
        command.append('--enforce-eager')
    else:
        command.extend(['--compilation-config', '{"mode":0,"cudagraph_mode":"FULL_DECODE_ONLY"}'])
    if args.quantization == 'bitsandbytes':
        command.extend(['--load-format', 'bitsandbytes'])
    if args.dp > 1:
        command.extend(['--data-parallel-size', str(args.dp), '--data-parallel-backend', 'mp'])
    env = os.environ.copy()
    env['PATH'] = str(root / 'venv-vllm/bin') + os.pathsep + '/usr/local/cuda-12.9/bin' + os.pathsep + env.get('PATH', '')
    env['CUDA_HOME'] = '/usr/local/cuda-12.9'
    env.update(CUDA_VISIBLE_DEVICES=args.gpus, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               HF_HOME=str(root / 'cache/huggingface'), XDG_CACHE_HOME=str(root / 'cache'),
               VLLM_CACHE_ROOT=str(root / 'cache/vllm'), TMPDIR=str(root / 'tmp'),
               TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='4',
               NCCL_P2P_DISABLE='1', VLLM_NO_USAGE_STATS='1', DO_NOT_TRACK='1')
    with log_path.open('ab') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=log,
                                   stdin=subprocess.DEVNULL, start_new_session=True)
    state = {'pid': process.pid, 'command': command, 'log_path': str(log_path),
             'started_unix': time.time(), 'environment': {k:env[k] for k in
              ['CUDA_VISIBLE_DEVICES', 'HF_HUB_OFFLINE', 'OMP_NUM_THREADS', 'NCCL_P2P_DISABLE']}}
    state_path.write_text(json.dumps(state, indent=2) + '\n')
    print(json.dumps(state, indent=2))


if __name__ == '__main__':
    main()
