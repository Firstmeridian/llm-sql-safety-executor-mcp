import {defineConfig} from 'vite';
import {viteSingleFile} from 'vite-plugin-singlefile';
export default defineConfig({plugins:[viteSingleFile()],build:{target:'es2022',outDir:'../src/sql_safety_executor/mcp/apps/assets',emptyOutDir:false,assetsInlineLimit:Infinity,cssCodeSplit:false,sourcemap:false,rollupOptions:{treeshake:{manualPureFunctions:['console.debug','console.log','console.info','console.warn','console.error']},output:{entryFileNames:'viewer.js'}}}});
