'use strict';

window.pairedForm = (() => {
  const byId = id => document.getElementById(id);
  const mode = byId('paired-mode');
  const text = id => byId('paired-' + id).value.trim();
  const sync = () => {
    byId('paired-fields').hidden = mode.value !== 'form';
    byId('paired-json-fields').hidden = mode.value !== 'json';
  };
  mode.addEventListener('change', sync);

  function integer(id, required) {
    const raw = text(id);
    if (!raw && !required) return undefined;
    const value = Number(raw);
    if (!raw || !Number.isInteger(value) || value < 1 || value > 100000) {
      throw new Error('重复次数须为 1 至 100000 之间的整数。');
    }
    return value;
  }

  function read() {
    if (mode.value === 'none') return undefined;
    if (mode.value === 'json') {
      let spec;
      try { spec = JSON.parse(text('spec')); } catch (_) { throw new Error('配对协议需要有效的 JSON。'); }
      if (!spec || !spec.parameters || !spec.claim) throw new Error('配对协议需要 parameters 和 claim。');
      return {parameters: spec.parameters, claim: spec.claim};
    }
    const columns = ['unit','method','repeat','value'].map(k => text(k));
    if (columns.some(v => !v) || new Set(columns).size !== 4) throw new Error('请填写四个不同的 CSV 列名。');
    const candidate = text('candidate');
    const baselines = text('baselines').split(/[,，\n]/).map(v => v.trim()).filter(Boolean);
    if (!candidate || !baselines.length || baselines.includes(candidate) || new Set(baselines).size !== baselines.length) {
      throw new Error('请填写一个候选方法和不同名的基线方法。');
    }
    const threshold = Number(text('threshold'));
    if (!text('threshold') || !Number.isFinite(threshold) || threshold < 0 || threshold > 1) {
      throw new Error('严格胜率阈值应为 0 到 1 的数值。');
    }
    const p = {
      unit_column: columns[0], method_column: columns[1], repeat_column: columns[2], value_column: columns[3],
      candidate, baselines, direction: text('direction'), missing: text('missing'),
      candidate_repeats: integer('n-candidate', true),
    };
    const repeats = integer('n-baseline', false);
    if (repeats !== undefined) p.baseline_repeats = repeats;
    return {parameters:p, claim:{rule:text('rule'), min_win_rate:threshold}};
  }

  function reset() {
    mode.value = 'none';
    byId('paired-spec').value = '';
    for (const input of byId('paired-fields').querySelectorAll('input, select')) {
      if (input.tagName === 'SELECT') input.selectedIndex = 0;
      else input.value = input.defaultValue;
    }
    sync();
  }
  sync();
  return {read, reset};
})();
