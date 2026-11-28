import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {build} from 'vite';
import {fileURLToPath} from 'node:url';
const root=new URL('../',import.meta.url);
const result=await build({configFile:false,build:{write:false,minify:false,lib:{entry:fileURLToPath(new URL('tests/host.ts',root)),formats:['es'],fileName:'host'}}});
const outputs=Array.isArray(result)?result.flatMap(value=>value.output):result.output;
const bundle=outputs.find(file=>file.type==='chunk').code;
createServer(async(req,res)=>{
 try{
  if(req.url==='/host.js'){res.setHeader('Content-Type','text/javascript');res.end(bundle);return;}
  if(req.url==='/viewer.html'){res.setHeader('Content-Type','text/html');res.setHeader('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'");res.end(await readFile(new URL('../src/sql_safety_executor/mcp/apps/assets/result_viewer.html',root)));return;}
  res.setHeader('Content-Type','text/html');res.end('<!doctype html><html><body><script type="module" src="/host.js"></script></body></html>');
 }catch(error){res.statusCode=500;res.end(String(error));}
}).listen(4173,'127.0.0.1');
