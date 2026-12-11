import { create } from 'zustand';

export interface AuthUser {
  id: number;
  email: string;
  role: string;
  display_name: string | null;
  phone?: string | null;
  is_active: boolean;
  is_system: boolean;
  totp_enabled: boolean;
  must_change_password: boolean;
  is_otp: boolean;
  permissions: string[];
  roles: { id: number; name: string }[];
}

interface AuthState {
  user: AuthUser | null;
  setSession: (user: AuthUser) => void;
  clearSession: () => void;
  isAuthenticated: () => boolean;
  hasPermission: (perm: string) => boolean;
}

function readUser(): AuthUser | null {
  try {
    const raw = localStorage.getItem('user');
    return raw ? (JSON.parse(raw) as AuthUser) : null;
  } catch {
    return null;
  }
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: readUser(),

  setSession: (user) => {
    localStorage.setItem('user', JSON.stringify(user));
    set({ user });
  },

  clearSession: () => {
    localStorage.removeItem('user');
    set({ user: null });
  },

  isAuthenticated: () => get().user?.is_active ?? false,

  hasPermission: (perm) => get().user?.permissions?.includes(perm) ?? false,
}));
