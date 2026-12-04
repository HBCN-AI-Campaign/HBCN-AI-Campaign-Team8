import {defineConfig} from 'vite';
export default defineConfig({server: {host:'127.0.0.1',port:5192,strictPort:true,proxy: {'/api/shared-rules': {target:'http://127.0.0.1:5190',changeOrigin:false}, '/api': {target: 'http://127.0.0.1:8022', changeOrigin: false}}}, build: {sourcemap: false}});
