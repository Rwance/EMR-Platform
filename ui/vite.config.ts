/** 为实际交付的前端生成版本标识；开发代理与正式8768后台保持一致。 */
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';
import {createHash} from 'node:crypto';
import {readFileSync, readdirSync} from 'node:fs';
import {join} from 'node:path';

function fingerprint(directory: string, registry:string): string {
    return readdirSync(directory, {withFileTypes:true}).sort((first,second)=>first.name.localeCompare(second.name)).filter(entry=>{
        if(directory.endsWith(join('app','registries')))return entry.name===registry+'.ts';
        return entry.isDirectory()||/\.(vue|ts|css|json|svg|png|jpg|webp)$/.test(entry.name);
    }).map(entry => {
        const path = join(directory, entry.name);
        return entry.name+':'+(entry.isDirectory()?fingerprint(path,registry):createHash('sha256').update(readFileSync(path)).digest('hex'));
    }).join('\n');
}
export default defineConfig(({mode})=>{
 const standalone=['reconstruction','recognition','prediction'].includes(mode);
 const registry=standalone?mode:'platform';
 const sourceDirectories=['app','shared',...(standalone?['modules/'+mode]:['modules'])];
 const sourceFingerprint=sourceDirectories.map(directory=>fingerprint(join(__dirname,'src',directory),registry)).join('\n');
 const bootstrap=['App.vue','main.ts','build.d.ts'].map(name=>readFileSync(join(__dirname,'src',name))).join('\n');
 const buildId=createHash('sha256').update(registry+sourceFingerprint+bootstrap+fingerprint(join(__dirname,'public'),registry)+readFileSync(join(__dirname,'vite.config.ts'))).digest('hex').slice(0,12);
 return {
    resolve:{alias:{'@platform-modules':join(__dirname,'src/app/registries',standalone?mode+'.ts':'platform.ts')}},
    build:{outDir:standalone?'dist-modules/'+mode:'dist',manifest:true},
    define: {__UI_BUILD_ID__:JSON.stringify(buildId)},
    plugins:[vue(), {
        name:'frontend-build-manifest',
        generateBundle() {
            this.emitFile({type:'asset',fileName:'ui-build.json',source:JSON.stringify({build_id:buildId,created_at:new Date().toISOString()})});
        },
    }],
    server:{proxy:{'/api':'http://127.0.0.1:8768'}},
 };
});
