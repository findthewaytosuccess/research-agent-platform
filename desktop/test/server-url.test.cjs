'use strict';
const test=require('node:test');const assert=require('node:assert/strict');const {serverUrl}=require('../server-url.cjs');
test('accepts secure backend and loopback development addresses',()=>{
  assert.equal(serverUrl('https://research.example.com/'),'https://research.example.com');
  assert.equal(serverUrl('http://127.0.0.1:8765'),'http://127.0.0.1:8765');
});
test('rejects cleartext remote endpoints, URL credentials and alternate routes',()=>{
  for(const url of ['http://remote.example.com','file:///C:/secrets','https://key:secret@example.com','https://example.com/?key=secret','https://example.com/other','https://example.com/#fragment'])assert.throws(()=>serverUrl(url));
});
