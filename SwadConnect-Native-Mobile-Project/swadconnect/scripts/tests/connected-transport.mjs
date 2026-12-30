// Run: node scripts/tests/connected-transport.mjs
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { mkdtemp,rm } from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
const dir=await mkdtemp(join(tmpdir(),'swad-connectivity-'));
try{
 const out=join(dir,'client.mjs');
 await build({entryPoints:['packages/shared/src/api/connected.ts'],bundle:true,platform:'node',format:'esm',outfile:out});
 const data=new Map();
 Object.defineProperty(globalThis,'navigator',{configurable:true,value:{onLine:true}});
 const events=new EventTarget();
 globalThis.window=Object.assign(events,{location:{pathname:'/',href:'http://localhost/'},setTimeout,clearTimeout});
 globalThis.document=Object.assign(new EventTarget(),{visibilityState:'visible'});
 globalThis.sessionStorage={getItem:k=>data.get(k)??null,setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
 let fetches=0;
 globalThis.fetch=async()=>{fetches++;return new Response(JSON.stringify({ok:true}),{status:200});};
 const {ConnectedClient}=await import(pathToFileURL(out).href);
 const client=new ConnectedClient('customer',true,'http://localhost/api/v1');
 data.set('swad_connected_customer','test_session');
 navigator.onLine=false;
 await assert.rejects(()=>client.request('/customer/actions/test',{}),/not sent/);
 assert.equal(fetches,0,'offline mutation must not reach server');
 navigator.onLine=true;
 assert.deepEqual(await client.request('/test'),{ok:true});
 assert.equal(fetches,1);
 globalThis.fetch=async()=>{fetches++;throw new Error('network');};
 await assert.rejects(()=>client.request('/customer/actions/test',{}),/result unknown/);
 assert.equal(fetches,2,'ambiguous mutation must not be retried');
 const received=[];const unsub=client.subscribeEvents(e=>received.push(e));
 // avoid external websocket connection while exercising event lifecycle
 Object.defineProperty(globalThis,'WebSocket',{configurable:true,value:undefined});
 const dispose=client.startRealtime();
 window.dispatchEvent(new Event('offline'));
 window.dispatchEvent(new Event('online'));
 assert(received.includes('connection_offline'));assert(received.includes('connection_resume'));
 dispose();unsub();
 const pending=client.signOut();
 assert.equal(client.signedIn,false,'local sign-out must not wait for a server response');
 await pending;
 console.log('PASS: offline write guard, online request, ambiguous write, resume/offline events and immediate local sign-out');
}finally{await rm(dir,{recursive:true,force:true});}
