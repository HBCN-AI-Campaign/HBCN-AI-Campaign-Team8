import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './styles.css'
import { useAuthStore } from './stores/auth'

async function start() {
 if(import.meta.env.BASE_URL==='/loan/') {
   try {
     const response=await fetch('/api/session',{credentials:'same-origin'});
     if(!response.ok)throw new Error('session');
     const session=await response.json();
     useAuthStore.getState().setAuth('workbench-session',session.loan.role,session.loan.display_name,session.loan.user_id);
   } catch {useAuthStore.getState().logout();window.location.replace('/');return;}
 }
 createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
}
void start()
