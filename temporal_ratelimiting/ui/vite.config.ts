import tailwindcss from '@tailwindcss/vite';
import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({plugins:[react(),tailwindcss()],server:{port:5173,proxy:{'/api':'http://127.0.0.1:4290','/artifacts':'http://127.0.0.1:4290','/legacy':'http://127.0.0.1:4290'}}});
