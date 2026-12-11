import axios from 'axios';
import { useAuthStore } from './authStore';

// The frontend dev server and Nginx proxy /api to FastAPI.
const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? '/api',
  withCredentials: true,
});

// Response interceptor: on 401, clear the session and bounce to login.
// (Skips the auth endpoints so a failed login/2FA shows its own error.)
api.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error?.response?.status;
    const url: string = error?.config?.url ?? '';
    const isAuthCall = url.includes('/auth/login') || url.includes('/auth/verify-2fa');
    const user = useAuthStore.getState().user;
    if (status === 401 && !isAuthCall && user) {
      useAuthStore.getState().clearSession();
      if (window.location.pathname !== '/login') {
        window.location.assign(user.role === 'tenant' ? '/tenant-login' : '/login');
      }
    }
    return Promise.reject(error);
  },
);

export default api;
