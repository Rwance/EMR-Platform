/** 使用真实Vue/TypeScript依赖图确认三个独立检查不加载另外两个业务域。 */
import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));
const domains=['reconstruction','recognition','prediction'];
const results={};
for(const domain of domains){
 const output=execFileSync(process.execPath,[path.join(root,'node_modules/vue-tsc/bin/vue-tsc.js'),'--noEmit','--listFilesOnly','-p',`tsconfig.${domain}.json`],{cwd:root,encoding:'utf8'});
 const business=output.split(/\r?\n/).map(line=>line.replaceAll('\\','/')).filter(line=>line.includes('/ui/src/modules/'));
 const unexpected=business.filter(line=>!line.includes(`/ui/src/modules/${domain}/`));
 if(unexpected.length)throw Error(domain+'检查载入了其他域：'+unexpected.join('\n'));
 if(!business.some(line=>line.endsWith('/Module.vue')))throw Error(domain+'未检查实际Vue入口');
 results[domain]={own_files:business.length,other_domains:unexpected,files:business};
}
const destination=path.resolve(root,'../data_active_real/reports/ui_ownership_20261121/dependency_isolation.json');
fs.mkdirSync(path.dirname(destination),{recursive:true});fs.writeFileSync(destination,JSON.stringify(results,null,2));
console.log(JSON.stringify(Object.fromEntries(Object.entries(results).map(([name,value])=>[name,{own_files:value.own_files,other_domains:value.other_domains}]))));
