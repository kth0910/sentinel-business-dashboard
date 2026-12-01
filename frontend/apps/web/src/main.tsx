import './lib/randomUUID.ts'; // 다른 모듈보다 먼저(http 접속에서 crypto.randomUUID 채우기)
import { createRoot } from 'react-dom/client';
import './lib/linkGuard.ts';
import './styles/base.css';
import { App } from './App.tsx';

createRoot(document.getElementById('lit-app')!).render(<App />);
