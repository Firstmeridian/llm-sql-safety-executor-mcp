import {readFile,writeFile,rename,access,readdir} from 'node:fs/promises';
import {createHash} from 'node:crypto';
const root=new URL('.',import.meta.url),assets=new URL('../src/sql_safety_executor/mcp/apps/assets/',root);
const built=new URL('index.html',assets),target=new URL('result_viewer.html',assets);
try{await access(built);await rename(built,target);}catch(error){if(error.code!=='ENOENT')throw error;}
const html=await readFile(target);
const pkg=JSON.parse(await readFile(new URL('package.json',root),'utf8'));
const manifest={schema_version:1,resource:'result_viewer.html',sha256:createHash('sha256').update(html).digest('hex'),bytes:html.length,dependencies:pkg.dependencies,build_dependencies:pkg.devDependencies};
await writeFile(new URL('manifest.json',assets),JSON.stringify(manifest,null,2)+'\n');
// The distributions include the applicable license files with the generated asset.
const licenseParts=[];
const lock=JSON.parse(await readFile(new URL('package-lock.json',root),'utf8'));
for(const [name,entry]of Object.entries(lock.packages).sort(([a],[b])=>a.localeCompare(b))){
  if(!name||entry.dev)continue;
  const directory=new URL(name+'/',root);
  const notices=(await readdir(directory)).filter(file=>/^(?:licen[cs]e|notice)(?:\.|$)/i.test(file)).sort();
  if(notices.length===0)throw new Error('Missing runtime license notice: '+name);
  licenseParts.push(name+' @ '+entry.version+' ('+entry.license+')\n'+(await Promise.all(notices.map(file=>readFile(new URL(file,directory),'utf8')))).join('\n'));
}
await writeFile(new URL('THIRD_PARTY_LICENSES.txt',assets),licenseParts.join('\n\n'+'='.repeat(72)+'\n\n')+'\n');
console.log(`Viewer: ${html.length} bytes, SHA256 ${manifest.sha256}`);
