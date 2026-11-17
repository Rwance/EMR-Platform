/** 为实际交付的前端生成版本标识；开发代理与正式8768后台保持一致。 */
import {defineConfig} from 'vite';
import vue from '@vitejs/plugin-vue';
import {createHash} from 'node:crypto';
import {readFileSync, readdirSync} from 'node:fs';
import {join} from 'node:path';

function fingerprint(directory: string): string {
    return readdirSync(directory, {withFileTypes:true}).sort((first,second)=>first.name.localeCompare(second.name)).map(entry => {
        const path = join(directory, entry.name);
        return entry.isDirectory() ? fingerprint(path) : entry.name + ':' + createHash('sha256').update(readFileSync(path)).digest('hex');
    }).join('\n');
}
const buildId = createHash('sha256').update(fingerprint(join(__dirname,'src')) + fingerprint(join(__dirname,'public')) + readFileSync(join(__dirname,'vite.config.ts'))).digest('hex').slice(0,12);
export default defineConfig({
    define: {__UI_BUILD_ID__:JSON.stringify(buildId)},
    plugins:[vue(), {
        name:'frontend-build-manifest',
        generateBundle() {
            this.emitFile({type:'asset',fileName:'ui-build.json',source:JSON.stringify({build_id:buildId,created_at:new Date().toISOString()})});
        },
    }],
    server:{proxy:{'/api':'http://127.0.0.1:8768'}},
});
