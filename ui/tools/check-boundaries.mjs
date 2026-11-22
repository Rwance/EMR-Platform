/** UI目录依赖与样式边界检查。业务域只依赖本域/shared；平台只依赖公开入口。 */
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import postcss from 'postcss';

export const domains=['reconstruction','recognition','prediction'];
const sourceRoot=fileURLToPath(new URL('../src/',import.meta.url));
export function ownerOf(filename){
 const segments=filename.replaceAll('\\','/').split('/');
 return segments[0]==='modules'?segments[1]:segments[0]==='shared'?'shared':segments[0]==='app'?'app':'bootstrap';
}
export function boundaryViolation(source,target){
 const owner=ownerOf(source),dependency=ownerOf(target);
 if(domains.includes(owner))return dependency===owner||dependency==='shared'?null:'业务域禁止依赖其他业务域或平台内部实现';
 if(owner==='shared')return dependency==='shared'?null:'公共层不得反向依赖业务域/平台';
 if(owner==='app'&&domains.includes(dependency))return /^modules\/(reconstruction|recognition|prediction)\/(index|manifest)\.ts$/.test(target)?null:'平台只能使用业务域公开入口';
 if(owner==='bootstrap'&&domains.includes(dependency))return '根入口不得直接引用业务页面';
 return null;
}
function files(directory){return fs.readdirSync(directory,{withFileTypes:true}).flatMap(entry=>entry.isDirectory()?files(path.join(directory,entry.name)):[path.join(directory,entry.name)]);}
function resolveImport(filename,reference,domain){
 const base=reference==='@platform-modules'?path.join(sourceRoot,'app/registries',domain||'platform'):path.resolve(path.dirname(filename),reference);
 return [base,base+'.ts',base+'.vue',base+'.css',path.join(base,'index.ts')].find(candidate=>fs.existsSync(candidate)&&fs.statSync(candidate).isFile());
}
export function inspect(domain){
 const violations=[];
 for(const filename of files(sourceRoot)){
  if(!/\.(vue|ts|css)$/.test(filename))continue;
  const relative=path.relative(sourceRoot,filename).replaceAll('\\','/'),owner=ownerOf(relative);
  if(domain&&domains.includes(owner)&&owner!==domain)continue;
  if(domain&&relative.startsWith('app/registries/')&&relative!==`app/registries/${domain}.ts`)continue;
  if(owner==='bootstrap'&&!['App.vue','main.ts','build.d.ts'].includes(relative))violations.push(relative+'：业务文件不应散放在src根目录');
  const content=fs.readFileSync(filename,'utf8');
  const imports=[...content.matchAll(/(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)(['"])([^'"]+)\1/g)].map(match=>match[2]);
  for(const reference of imports){
   if(!reference.startsWith('.')&&reference!=='@platform-modules')continue;
   const resolved=resolveImport(filename,reference,domain);
   if(!resolved){violations.push(relative+'：依赖不存在 '+reference);continue;}
   const target=path.relative(sourceRoot,resolved).replaceAll('\\','/');
   const reason=boundaryViolation(relative,target);if(reason)violations.push(relative+' → '+target+'：'+reason);
  }
  if(domains.includes(owner)&&filename.endsWith('.css')){
   // 外置业务样式必须显式限定根节点，防止三个开发分支的同名类互相覆盖
   postcss.parse(content).walkRules(rule=>{
    if(rule.selectors.some(selector=>!selector.includes('.'+owner+'-workspace')))violations.push(relative+'：业务样式缺少本域前缀 '+rule.selector);
   });
  }
 }
 return violations;
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
 const domain=process.argv.includes('--domain')?process.argv[process.argv.indexOf('--domain')+1]:undefined;
 if(domain&&!domains.includes(domain))throw Error('未知UI业务域：'+domain);
 const violations=inspect(domain);
 if(violations.length){console.error(violations.join('\n'));process.exitCode=1;}
 else console.log('UI边界检查通过：'+(domain||'三个业务域及公共层'));
}
