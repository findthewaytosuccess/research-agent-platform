"""Local-only Qwen GPU inference smoke test; writes measured results, not benchmarks."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import time
import traceback


def save(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--memory-gib', type=int, default=20)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    status_path = out / 'result.json'
    result = {'phase': 'initializing', 'model_path': args.model,
              'started_unix': time.time(), 'cuda_visible_devices': os.getenv('CUDA_VISIBLE_DEVICES'),
              'cases': [], 'pid': os.getpid(), 'scope': 'short text and JSON inference smoke; not training or quality benchmark'}
    save(status_path, result)
    try:
        import torch
        import bitsandbytes
        from transformers import AutoTokenizer, Qwen3_5ForConditionalGeneration

        result['versions'] = {name: importlib.metadata.version(name) for name in
                              ('torch', 'transformers', 'bitsandbytes', 'accelerate', 'tokenizers')}
        result['devices'] = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
        if not result['devices']:
            raise RuntimeError('CUDA device unavailable')
        torch.set_num_threads(4)
        torch.manual_seed(42)
        tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True, trust_remote_code=False)
        result['phase'] = 'loading_model'
        save(status_path, result)
        print('LOADING_MODEL', flush=True)
        started = time.perf_counter()
        model = Qwen3_5ForConditionalGeneration.from_pretrained(
            args.model, local_files_only=True, trust_remote_code=False,
            dtype=torch.float16, attn_implementation='sdpa', device_map='balanced',
            max_memory={i: f'{args.memory_gib}GiB' for i in range(torch.cuda.device_count())},
        ).eval()
        for i in range(torch.cuda.device_count()):
            torch.cuda.synchronize(i)
        result['load_seconds'] = time.perf_counter() - started
        result['device_map'] = {k: str(v) for k, v in model.hf_device_map.items()}
        parameter_devices = sorted({str(p.device) for p in model.parameters()})
        result['parameter_devices'] = parameter_devices
        result['all_parameters_on_gpu'] = all(x.startswith('cuda:') for x in parameter_devices)
        if not result['all_parameters_on_gpu']:
            raise RuntimeError('Unexpected CPU/disk parameter offload')
        result['bnb_linear4bit_count'] = sum(isinstance(m, bitsandbytes.nn.Linear4bit) for m in model.modules())
        if result['bnb_linear4bit_count'] == 0:
            raise RuntimeError('4-bit layers were not loaded')
        result['phase'] = 'generating'
        save(status_path, result)
        print('MODEL_LOADED', result['load_seconds'], parameter_devices, flush=True)
        cases = [
            {'id': 'chinese_explanation', 'max_new_tokens': 96,
             'messages': [{'role': 'system', 'content': '你是严谨的科研助手。用简洁中文回答。'},
                          {'role': 'user', 'content': '请用一句话解释：科研结论为什么需要独立核验？'}]},
            {'id': 'json_tool_choice', 'max_new_tokens': 128,
             'messages': [{'role': 'system', 'content': '你是科研工具调度助手。只输出一个合法 JSON 对象，禁止 Markdown 或其他文字。顶层键只能为 action 和 arguments。工具 inspect_case 的参数为 {"case_id":"候选编号"}；工具 report 的参数为 {"reason":"停止原因"}。'},
                          {'role': 'user', 'content': '当前已阅读实验资料，实验数据存在，候选协议 C1 尚未预检。只有预检通过后才能执行实验。请选择下一步工具动作。'}]},
        ]
        input_device = model.get_input_embeddings().weight.device
        for case in cases:
            rendered = tokenizer.apply_chat_template(case['messages'], tokenize=False,
                                                     add_generation_prompt=True, enable_thinking=False)
            inputs = tokenizer(rendered, return_tensors='pt').to(input_device)
            for i in range(torch.cuda.device_count()):
                torch.cuda.reset_peak_memory_stats(i)
                torch.cuda.synchronize(i)
            started = time.perf_counter()
            with torch.inference_mode():
                output = model.generate(**inputs, max_new_tokens=case['max_new_tokens'],
                                        do_sample=False, use_cache=True)
            for i in range(torch.cuda.device_count()):
                torch.cuda.synchronize(i)
            elapsed = time.perf_counter() - started
            generated = output[0, inputs['input_ids'].shape[1]:]
            text = tokenizer.decode(generated, skip_special_tokens=True)
            row = {'id': case['id'], 'messages': case['messages'], 'output': text,
                   'input_tokens': int(inputs['input_ids'].shape[1]), 'generated_tokens': int(generated.shape[0]),
                   'max_new_tokens': case['max_new_tokens'], 'generation_seconds': elapsed,
                   'tokens_per_second_including_prefill': len(generated) / elapsed,
                   'hit_output_limit': len(generated) >= case['max_new_tokens'],
                   'peak_allocated_GiB': {str(i): torch.cuda.max_memory_allocated(i) / 1024**3 for i in range(torch.cuda.device_count())},
                   'peak_reserved_GiB': {str(i): torch.cuda.max_memory_reserved(i) / 1024**3 for i in range(torch.cuda.device_count())}}
            if case['id'] == 'json_tool_choice':
                try:
                    parsed = json.loads(text)
                    row['parsed_json'] = parsed
                    row['passed'] = (parsed == {'action': 'inspect_case', 'arguments': {'case_id': 'C1'}}
                                     and not row['hit_output_limit'])
                except ValueError:
                    row['passed'] = False
            else:
                row['passed'] = bool(text.strip()) and any('\u4e00' <= ch <= '\u9fff' for ch in text) and not row['hit_output_limit']
            result['cases'].append(row)
            save(status_path, result)
            print('CASE_RESULT', json.dumps(row, ensure_ascii=False), flush=True)
        result['phase'] = 'complete'
        result['passed'] = all(case['passed'] for case in result['cases'])
        result['finished_unix'] = time.time()
        save(status_path, result)
        print('COMPLETE', result['passed'], flush=True)
    except Exception as exc:
        result.update(phase='failed', error=type(exc).__name__ + ': ' + str(exc), traceback=traceback.format_exc())
        save(status_path, result)
        raise


if __name__ == '__main__':
    main()
