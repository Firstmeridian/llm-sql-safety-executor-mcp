import {AppBridge,PostMessageTransport} from '@modelcontextprotocol/ext-apps/app-bridge';
import type {McpUiHostContext} from '@modelcontextprotocol/ext-apps';
import type {CallToolResult,Tool} from '@modelcontextprotocol/client';
declare global{interface Window{testCall:(request:unknown)=>Promise<string>;testInitial:CallToolResult;testTools:Tool[];testOptions:{tools?:boolean;download?:boolean;rejectInit?:boolean;holdResult?:boolean;hostContext?:McpUiHostContext};testDownloads:unknown[];testSizes:unknown[];testBridge:AppBridge;testReady:boolean}}
const options=window.testOptions??{};
const frame=document.createElement('iframe');frame.id='viewer';frame.setAttribute('sandbox','allow-scripts');frame.style.width='100%';frame.style.height='1000px';
document.body.style.margin='0';
frame.style.display='block';
frame.style.border='0';
document.body.append(frame);
const bridge=new AppBridge(null,{name:'Automated Host harness',version:'1.0.0'},{...(options.tools===false?{}:{serverTools:{}}),...(options.download?{downloadFile:{}}:{})},{hostContext:options.hostContext});
window.testBridge=bridge;window.testDownloads=[];window.testSizes=[];
bridge.onsizechange=size=>{window.testSizes.push(size);};
if(options.tools!==false)bridge.oncalltool=async params=>{
 const tool=window.testTools.find(tool=>tool.name===params.name),ui=tool?._meta?.ui as {visibility?:string[]}|undefined;
 if(!tool || (ui?.visibility&&!ui.visibility.includes('app')))throw new Error('Tool is not visible to this app.');
 return JSON.parse(await window.testCall(params));
};
if(options.download)bridge.ondownloadfile=async params=>{window.testDownloads.push(params);return {isError:true};};
bridge.oninitialized=async()=>{
 await bridge.sendToolInput({arguments:{skill_name:'browser-report',params:{minimum:0},connection_id:'browser'}});
 if(!options.holdResult)await bridge.sendToolResult(window.testInitial);
 window.testReady=true;
};
if(!options.rejectInit)await bridge.connect(new PostMessageTransport(frame.contentWindow!,frame.contentWindow!));
frame.src='/viewer.html';
