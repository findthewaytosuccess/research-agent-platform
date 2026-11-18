"""Measure an OpenAI-compatible local server with streaming and concurrent requests."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import statistics
import threading
import time
import urllib.request


def request(base, model, messages, maximum=128, barrier=None, json_mode=False):
    payload = {'model': model, 'messages': messages, 'temperature': 0,
               'max_tokens': maximum, 'stream': True, 'stream_options': {'include_usage': True},
               'chat_template_kwargs': {'enable_thinking': False}}
    if json_mode:
        payload['response_format'] = {'type': 'json_object'}
    if barrier:
        barrier.wait(timeout=30)
    started = time.perf_counter()
    first = None
    content, reasoning, usage, finish = '', '', None, None
    req = urllib.request.Request(base.rstrip('/') + '/chat/completions',
                                 data=json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=240) as response:
            for raw in response:
                line = raw.decode('utf-8').strip()
                if not line.startswith('data:'):
                    continue
                data = line[5:].strip()
                if data == '[DONE]':
                    break
                event = json.loads(data)
                if event.get('usage'):
                    usage = event['usage']
                for choice in event.get('choices', []):
                    delta = choice.get('delta', {})
                    text = delta.get('content') or ''
                    if text and first is None:
                        first = time.perf_counter()
                    content += text
                    reasoning += delta.get('reasoning_content') or delta.get('reasoning') or ''
                    finish = choice.get('finish_reason') or finish
        elapsed = time.perf_counter() - started
        tokens = (usage or {}).get('completion_tokens')
        return {'ok': bool(content) and usage is not None, 'content': content, 'reasoning': reasoning,
                'usage': usage, 'finish_reason': finish, 'elapsed_seconds': elapsed,
                'ttft_seconds': first - started if first else None,
                'output_tokens_per_second_including_prefill': tokens / elapsed if tokens else None,
                'messages': messages, 'max_tokens': maximum, 'json_mode': json_mode}
    except Exception as exc:
        return {'ok': False, 'error': str(exc), 'elapsed_seconds': time.perf_counter() - started}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8000/v1')
    parser.add_argument('--model', default='research-qwen27b')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    result = {'base_url': args.base_url, 'model': args.model, 'started_unix': time.time(),
              'scope': 'short-text serving benchmark; not a scientific quality evaluation', 'smoke': [], 'batches': []}

    def save():
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    warmup = request(args.base_url, args.model, [{'role': 'user', 'content': '你好，请回复准备就绪。'}], 32)
    result['warmup'] = warmup
    save()
    if not warmup['ok']:
        raise RuntimeError('Server warmup failed: ' + str(warmup))
    baseline_cases = [
        ([{'role': 'system', 'content': '你是严谨的科研助手。用简洁中文回答。'},
          {'role': 'user', 'content': '请用一句话解释：科研结论为什么需要独立核验？'}], 96),
        ([{'role': 'system', 'content': '你是科研工具调度助手。只输出一个合法 JSON 对象，禁止 Markdown 或其他文字。顶层键只能为 action 和 arguments。工具 inspect_case 的参数为 {"case_id":"候选编号"}；工具 report 的参数为 {"reason":"停止原因"}。'},
          {'role': 'user', 'content': '当前已阅读实验资料，实验数据存在，候选协议 C1 尚未预检。只有预检通过后才能执行实验。请选择下一步工具动作。'}], 128),
    ]
    for index, (messages, maximum) in enumerate(baseline_cases):
        row = request(args.base_url, args.model, messages, maximum)
        if index == 1:
            try:
                row['tool_choice_correct'] = json.loads(row['content']) == {'action': 'inspect_case', 'arguments': {'case_id': 'C1'}}
            except (ValueError, KeyError):
                row['tool_choice_correct'] = False
        result['smoke'].append(row)
        save()
        print('SMOKE', index, json.dumps(row, ensure_ascii=False), flush=True)
    # Explicit JSON mode is separately checked because the workbench sends it.
    result['json_mode'] = request(args.base_url, args.model, baseline_cases[1][0], 128, json_mode=True)
    try:
        result['json_mode']['tool_choice_correct'] = json.loads(result['json_mode']['content']) == {'action': 'inspect_case', 'arguments': {'case_id': 'C1'}}
    except (ValueError, KeyError):
        result['json_mode']['tool_choice_correct'] = False
    save()
    material = '\n'.join(
        f'资料{i}：材料样本有三次测量记录，但环境温度、仪器校准和样本独立性尚未完整报告。算术均值可以核算，因果结论需要匹配对照和独立重复。'
        for i in range(1, 81))
    result['long_prompt'] = request(args.base_url, args.model,
                                   [{'role': 'system', 'content': '你是科研助手。区分已知事实和证据缺口。'},
                                    {'role': 'user', 'content': material + '\n请用三句话总结这些资料能支持什么，以及还缺什么证据。'}], 128)
    save()
    print('LONG_PROMPT', json.dumps(result['long_prompt'], ensure_ascii=False), flush=True)
    for concurrency in (1, 4, 8):
        for repeat in range(2):
            barrier = threading.Barrier(concurrency)
            started = time.perf_counter()
            with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                jobs = [pool.submit(request, args.base_url, args.model,
                                    [{'role': 'system', 'content': '你是科研助手，用中文回答。'},
                                     {'role': 'user', 'content': f'任务编号 {concurrency}-{repeat}-{i}：请列出五条检查科研实验可复现性的方法，并各用一句话说明。'}],
                                    128, barrier) for i in range(concurrency)]
                rows = [job.result() for job in jobs]
            elapsed = time.perf_counter() - started
            total_tokens = sum((r.get('usage') or {}).get('completion_tokens', 0) for r in rows)
            batch = {'concurrency': concurrency, 'repeat': repeat,
                     'elapsed_seconds': elapsed, 'total_completion_tokens': total_tokens,
                     'aggregate_tokens_per_second': total_tokens / elapsed,
                     'ok_requests': sum(r['ok'] for r in rows),
                     'median_latency_seconds': statistics.median(r['elapsed_seconds'] for r in rows),
                     'requests': rows}
            result['batches'].append(batch)
            save()
            print('BATCH', json.dumps({k: v for k, v in batch.items() if k != 'requests'}), flush=True)
    result['finished_unix'] = time.time()
    result['all_requests_ok'] = (all(r['ok'] for b in result['batches'] for r in b['requests'])
                                 and all(r['ok'] for r in result['smoke'])
                                 and result['smoke'][1].get('tool_choice_correct', False)
                                 and result['json_mode']['ok'] and result['json_mode']['tool_choice_correct']
                                 and result['long_prompt']['ok'])
    save()
    print('COMPLETE', result['all_requests_ok'], flush=True)


if __name__ == '__main__':
    main()
