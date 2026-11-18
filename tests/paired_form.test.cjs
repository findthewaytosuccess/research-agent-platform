const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

function form() {
  const dir = path.join(__dirname, '../reproproof/static');
  const markup = readFileSync(path.join(dir,'index.html'),'utf8');
  const entries = new Map(Array.from(markup.matchAll(/id="(paired-[^"]+)"/g), match => [
    match[1], {value:'', defaultValue:'', addEventListener(){}, querySelectorAll(){return [];}}
  ]));
  const document = {getElementById:id => entries.get(id)};
  const window = {};
  vm.runInNewContext(readFileSync(path.join(dir,'paired_form.js'),'utf8'),{document,window});
  const set = (k,v) => {entries.get('paired-'+k).value = v;};
  return {read:window.pairedForm.read, reset:window.pairedForm.reset, set};
}

test('the normal column form builds the exact frozen design, including missing policy and ties threshold', () => {
  const f = form();
  const fields = {mode:'form', unit:'instance', method:'method', repeat:'repeat', value:'makespan',
    candidate:'DF', baselines:'Base，Other',direction:'lower',missing:'reject',rule:'best',
    threshold:'0.5','n-candidate':'1','n-baseline':'2'};
  for (const [key,value] of Object.entries(fields)) f.set(key,value);
  const spec = JSON.parse(JSON.stringify(f.read()));
  assert.deepEqual(spec,{parameters:{unit_column:'instance',method_column:'method',repeat_column:'repeat',
    value_column:'makespan',candidate:'DF',baselines:['Base','Other'],direction:'lower',missing:'reject',
    candidate_repeats:1,baseline_repeats:2},claim:{rule:'best',min_win_rate:0.5}});
  f.set('unit','makespan');
  assert.throws(f.read,/不同的 CSV 列名/);
  f.reset();
  assert.equal(f.read(),undefined);
});

test('user can paste only the parameters and claim from an existing JSON protocol', () => {
  const f=form();
  f.set('mode','json');
  f.set('spec','invalid');
  assert.throws(f.read,/有效的 JSON/);
  f.set('spec','{"parameters":{"direction":"lower"},"claim":{"rule":"mean"},"source":"not-reused.csv"}');
  assert.deepEqual(Object.keys(f.read()).sort(),['claim','parameters']);
});
