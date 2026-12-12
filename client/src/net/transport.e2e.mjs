// End-to-end check of transport.js against the real router. Start server/transport/tests/e2e_server.py first.
import { Transport } from './transport.js';
const base = 'http://127.0.0.1:8123';
const wait = (ms) => new Promise(r => setTimeout(r, ms));
async function run(protocol) {
  const got = { sara: [], ali: [] };
  const mk = (name, tok) => { const t = new Transport({ protocol, base, getToken: () => tok, getLastSeq: () => 5, pingMs: 200 });
    t.on('message', f => got[name].push(f)); t.connect(); return t; };
  const a = mk('sara', 'tok-sara'), b = mk('ali', 'tok-ali');
  await wait(400);
  if (!a.isOpen || !b.isOpen) throw new Error(protocol + ': not open');
  a.send({ t: 'msg', cid: 'c-' + protocol, chat: 'dm:ali|sara', body: 'hi', enc: false, ts: 1 });
  await wait(400);
  const ack = got.sara.find(f => f.t === 'ack'), msg = got.ali.find(f => f.t === 'msg');
  console.log(protocol, 'ack', JSON.stringify(ack), 'msg', msg && msg.body);
  if (!ack || ack.cid !== 'c-' + protocol || !msg || msg.body !== 'hi') throw new Error(protocol + ': failed');
  // reconnect: kill the server side? simulate by closing and reconnecting
  a.close(); b.close();
}
await run('ws'); await run('sse'); console.log('OK'); process.exit(0);
