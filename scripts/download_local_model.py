"""Download a pinned model snapshot and verify it against an official manifest.

Run on the GPU host with --root and --manifest. Contains no credentials.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import time
import concurrent.futures
import threading
import urllib.request


def ranged_download(url, target, expected_size, progress_path):
    """Resumable six-worker transfer. The caller verifies the official full hash."""
    part = target.with_suffix(target.suffix + '.parts')
    chunk_size = 64 * 1024**2
    count = (expected_size + chunk_size - 1) // chunk_size
    journal = {'url': url, 'size': expected_size, 'chunk_size': chunk_size, 'done': []}
    if part.exists() and progress_path.exists():
        previous = json.loads(progress_path.read_text())
        if all(previous.get(k) == journal[k] for k in ('url', 'size', 'chunk_size')):
            journal = previous
    fd = os.open(part, os.O_CREAT | os.O_RDWR, 0o640)
    os.ftruncate(fd, expected_size)
    lock = threading.Lock()
    done = set(journal['done'])

    def fetch(index):
        start = index * chunk_size
        end = min(expected_size, start + chunk_size) - 1
        for attempt in range(5):
            try:
                attempt_started = time.monotonic()
                req = urllib.request.Request(url, headers={'Range': f'bytes={start}-{end}',
                                                           'Accept-Encoding': 'identity'})
                with urllib.request.urlopen(req, timeout=90) as response:
                    if response.status != 206 or response.headers.get('Content-Range') != f'bytes {start}-{end}/{expected_size}':
                        raise ValueError('Server did not return the exact requested byte range')
                    offset = start
                    while offset <= end:
                        if time.monotonic() - attempt_started > 120:
                            raise TimeoutError('Byte range exceeded its wall-clock deadline')
                        data = response.read1(min(1024**2, end - offset + 1))
                        if not data:
                            raise IOError('Truncated range response')
                        view = memoryview(data)
                        while view:
                            written = os.pwrite(fd, view, offset)
                            if written <= 0:
                                raise IOError('Short disk write')
                            offset += written
                            view = view[written:]
                with lock:
                    os.fsync(fd)
                    done.add(index)
                    journal['done'] = sorted(done)
                    journal['completed_bytes'] = sum(min(chunk_size, expected_size - i * chunk_size) for i in done)
                    journal['updated_unix'] = time.time()
                    write_json(progress_path, journal)
                    print('TRANSFER', len(done), '/', count, journal['completed_bytes'], flush=True)
                return
            except Exception as exc:
                if attempt == 4:
                    raise
                print('RANGE_RETRY', index, attempt + 1, type(exc).__name__, flush=True)
                time.sleep(3 * (attempt + 1))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(fetch, [i for i in range(count) if i not in done]))
        os.fsync(fd)
    finally:
        os.close(fd)
    part.replace(target)


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--endpoint', default='https://hf-mirror.com')
    parser.add_argument('--label', default='model')
    args = parser.parse_args()
    root = Path(args.root).resolve()
    manifest = json.loads(Path(args.manifest).read_text(encoding='utf-8'))
    model_dir = root / 'models' / manifest['id'].split('/')[-1]
    model_dir.mkdir(parents=True, exist_ok=True)
    (root / 'logs').mkdir(exist_ok=True)
    if not args.label.replace('_', '').isalnum():
        raise ValueError('label must contain only letters, digits or underscores')
    status_path = root / 'logs' / (args.label + '_download_status.json')
    os.environ.update(HF_ENDPOINT=args.endpoint, HF_HOME=str(root / 'cache' / 'huggingface'),
                      HF_HUB_DISABLE_XET='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1',
                      HF_HUB_DOWNLOAD_TIMEOUT='120', HF_HUB_ETAG_TIMEOUT='30')
    from huggingface_hub import hf_hub_download
    state = {'repo_id': manifest['id'], 'revision': manifest['sha'],
             'endpoint': args.endpoint, 'model_dir': str(model_dir),
             'started_unix': time.time(), 'pid': os.getpid(), 'phase': 'starting',
             'verified_files': []}
    try:
        total = sum(f['size'] for f in manifest['siblings'])
        if shutil.disk_usage(root).free < total + 30 * 1024**3:
            raise RuntimeError('Insufficient disk reserve for model plus 30 GiB headroom')
        for item in sorted(manifest['siblings'], key=lambda f: f['size']):
            name = item['rfilename']
            target = (model_dir / name).resolve()
            if not target.is_relative_to(model_dir.resolve()):
                raise ValueError('Invalid manifest path')
            state.update(phase='downloading', current_file=name, expected_bytes=item['size'])
            write_json(status_path, state)
            print('DOWNLOAD', name, item['size'], flush=True)
            for attempt in range(1, 5):
                try:
                    # The full official hash is still checked below. Avoid slow
                    # HEAD requests for previously downloaded/resumed files.
                    if target.is_file() and target.stat().st_size == item['size']:
                        break
                    override = manifest.get('download_urls', {}).get(name)
                    if not override and name == 'model.safetensors':
                        override = manifest.get('weights_url')
                    if override:
                        if not target.exists():
                            ranged_download(override, target, item['size'],
                                            root / 'logs' / (args.label + '_' + Path(name).name + '_transfer.json'))
                    else:
                        hf_hub_download(repo_id=manifest['id'], filename=name,
                                        revision=manifest['sha'], local_dir=str(model_dir),
                                        endpoint=args.endpoint, token=False)
                    break
                except Exception as exc:
                    print('RETRY', name, attempt, type(exc).__name__, str(exc)[:500], flush=True)
                    if attempt == 4:
                        raise
                    time.sleep(10 * attempt)
            state['phase'] = 'verifying'
            write_json(status_path, state)
            if target.stat().st_size != item['size']:
                raise ValueError('Size mismatch: ' + name)
            sha256 = hashlib.sha256()
            git_hash = hashlib.sha1(('blob ' + str(item['size']) + '\0').encode())
            with target.open('rb') as stream:
                while chunk := stream.read(16 * 1024**2):
                    sha256.update(chunk)
                    git_hash.update(chunk)
            lfs = item.get('lfs')
            actual = sha256.hexdigest() if lfs else git_hash.hexdigest()
            expected = lfs['sha256'] if lfs else item['blobId']
            if actual != expected:
                raise ValueError('Official hash mismatch: ' + name)
            state['verified_files'].append({'name': name, 'bytes': item['size'],
                                            'sha256': sha256.hexdigest(),
                                            'official_hash_verified': True})
            print('VERIFIED', name, sha256.hexdigest(), flush=True)
        tensor_count = 0
        for weight in model_dir.glob('*.safetensors'):
            with weight.open('rb') as stream:
                size = struct.unpack('<Q', stream.read(8))[0]
                if size > 100 * 1024**2:
                    raise ValueError('Invalid safetensors header length')
                header = json.loads(stream.read(size))
            tensors = [v for k, v in header.items() if k != '__metadata__']
            data_size = weight.stat().st_size - 8 - size
            if not tensors or any(not (0 <= v['data_offsets'][0] <= v['data_offsets'][1] <= data_size)
                                  for v in tensors):
                raise ValueError('Invalid tensor data offsets')
            tensor_count += len(tensors)
        if not tensor_count:
            raise ValueError('No safetensors weights found')
        for path in model_dir.glob('*.json'):
            json.loads(path.read_text(encoding='utf-8'))
        state.update(phase='complete', finished_unix=time.time(), total_bytes=total,
                     tensor_count=tensor_count, disk_free_bytes=shutil.disk_usage(root).free)
        write_json(model_dir / 'DOWNLOAD_VERIFICATION.json', state)
        write_json(status_path, state)
        print('COMPLETE', str(model_dir), total, flush=True)
    except Exception as exc:
        state.update(phase='failed', error=type(exc).__name__ + ': ' + str(exc)[:1000])
        write_json(status_path, state)
        raise


if __name__ == '__main__':
    main()
